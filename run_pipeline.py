"""Collect or replay race snapshots and produce research-only artifacts."""
import argparse
from collections import Counter
from datetime import date
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unicodedata
from uuid import uuid4

from bs4 import BeautifulSoup

from analytics_pipeline_export import export
from audit_v06 import audit
from integration_v096 import evaluate_grade
from pipeline import run, write
from provenance import FEATURES, inspect, timestamp
from scoring_evidence import (attach_eligible_inputs, model_evidence, race_positions,
                              rider_evidence)


METADATA = ("record_type", "source_status", "source_url", "captured_at", "start_at",
            "meeting_grade")
RIDER_FIELDS = tuple(dict.fromkeys((*FEATURES, *METADATA, "withdrawn")))
ALIASES = {
    "車番": "car", "級班": "grade", "選手名": "name", "府県": "prefecture",
    "年齢": "age", "期別": "term", "競走得点": "score", "脚質": "style",
    "ギヤ倍数": "gear", "選手名府県/年齢/期別": "rider_identity",
    "逃": "escape", "捲": "makuri", "差": "sashi", "マ": "mark",
    "1着": "first", "2着": "second", "3着": "third", "着外": "other",
    "勝率": "win", "連対率": "top2", "2連対率": "top2", "3連対率": "top3",
}
COUNTS = ("B", "escape", "makuri", "sashi", "mark")
RATES = ("win", "top3")
AUDIT_FIELDS = ("race_id", "riders", "challenge", "line_rows", "rate_checked",
                "rate_mismatch", "rate_unavailable", "flags")
ANALYSIS_FIELDS = ("model_version", "models", "race_id", "car", "grade", "group",
                   "status", "source_status", "meeting_status", "missing", "total",
                   "escape_share", "makuri_share", "sashi_share", "mark_share")


def save_json(path, value):
    with path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def headers(cells):
    names = ["".join(unicodedata.normalize("NFKC", cell).split()) for cell in cells]
    return [ALIASES.get(name, name) for name in names]


def has_results(tables):
    for table in tables:
        if not table:
            continue
        names = headers(table[0])
        if {"着順", "car"}.issubset(names):
            place = names.index("着順")
            if any(len(row) == len(names) and row[place].strip().isdecimal()
                   for row in table[1:]):
                return True
    return False


def original_metadata(html, entry, tables):
    metadata = {key: entry.get(key, "") for key in METADATA}
    metadata.update(source_url=entry.get("source", ""), captured_at=entry.get("fetched_at", ""))
    is_result = metadata["record_type"] == "result" or has_results(tables)
    page = BeautifulSoup(html.read_bytes(), "html.parser")
    grade = page.select_one(".raceinfo_contents-title .icon_grade")
    if grade and not metadata["meeting_grade"]:
        metadata["meeting_grade"] = unicodedata.normalize("NFKC", grade.get_text(strip=True))
    title = page.select_one(".racecard_header h2.title")
    metadata["race_name"] = " ".join(
        text.strip() for text in title.find_all(string=True, recursive=False) if text.strip()
    ) if title else ""
    metadata["line_prediction"] = []
    groups = metadata["line_prediction"]
    line = page.select_one(".racecard_footer-contents .line_position")
    if line:
        group = []
        for marker in line.select(":scope > .icon_p"):
            if "space" in marker.get("class", []):
                if group:
                    groups.append(group)
                    group = []
            else:
                car = marker.find("span", class_=re.compile(r"^p00[1-9]$"))
                if car and re.fullmatch(r"[1-9]", car.get_text(strip=True)):
                    group.append(car.get_text(strip=True))
        if group:
            groups.append(group)
    if is_result:
        metadata["record_type"] = "result"
    race_date = page.select_one(".kaisai-detail_contents-header")
    start = page.select_one(".racecard_header .time dt.start + dd")
    if not (race_date and start and metadata["source_url"] and metadata["captured_at"]):
        return metadata
    day = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日\s*レース詳細",
                       race_date.get_text(" ", strip=True))
    clock = re.fullmatch(r"(\d{1,2}):(\d{2})", start.get_text(strip=True))
    if day and clock:
        year, month, day_number = map(int, day.groups())
        hour, minute = map(int, clock.groups())
        observed = f"{year:04d}-{month:02d}-{day_number:02d}T{hour:02d}:{minute:02d}:00+09:00"
        try:
            timestamp(observed)
            timestamp(metadata["captured_at"])
        except (ValueError, TypeError, AttributeError):
            return metadata
        if metadata["start_at"] and timestamp(metadata["start_at"]) != timestamp(observed):
            raise ValueError(f"Conflicting scheduled start: {entry['race_id']}")
        metadata["start_at"] = observed
        if not is_result:
            metadata.update(record_type="pre_race", source_status="verified_pre_race")
    return metadata


def extract(raw):
    detail = raw / "detail_raw"
    manifest = json.loads((detail / "manifest.json").read_text(encoding="utf-8"))
    if not isinstance(manifest, list) or not manifest:
        raise ValueError("Empty or invalid detail manifest")

    rows = []
    seen_races = set()
    for entry in manifest:
        if not isinstance(entry, dict):
            raise ValueError("Invalid detail manifest entry")
        race_id = entry.get("race_id")
        if not isinstance(race_id, str) or not re.fullmatch(r"[0-9]+", race_id):
            raise ValueError(f"Invalid race ID: {race_id!r}")
        if race_id in seen_races or entry.get("status") == "error":
            raise ValueError(f"Duplicate or failed collection: {race_id}")
        seen_races.add(race_id)

        html = detail / f"{race_id}.html"
        if not html.is_file() or not html.stat().st_size:
            raise ValueError(f"Missing original HTML: {race_id}")
        tables = json.loads(html.with_suffix(".json").read_text(encoding="utf-8"))
        metadata = original_metadata(html, entry, tables)
        candidates = []
        for table in tables:
            if not table:
                continue
            names = headers(table[0])
            if not {"car", "grade"}.issubset(names):
                continue
            if names[-1] == "直近4ヶ月の成績" and len(table) > 1:
                candidates.append((names[:-1] + headers(table[1]), table[2:], True))
            elif {"escape", "makuri", "sashi", "mark"}.intersection(names):
                candidates.append((names, table[1:], False))
        if len(candidates) != 1:
            raise ValueError(f"Expected one rider table for {race_id}; found {len(candidates)}")

        names, records, grouped = candidates[0]
        columns = [name for name in names if name in FEATURES]
        if len(columns) != len(set(columns)) or not records:
            raise ValueError(f"Ambiguous or empty rider table: {race_id}")
        row_count = len(rows)
        for cells in records:
            if grouped and len(cells) == 1 and cells[0].startswith("【誘導員】"):
                continue
            # The flattened extraction omits the shared bracket cell on rowspan rows.
            if grouped and len(cells) == len(names) - 1 and "枠番" in names:
                frame = names.index("枠番")
                cells = cells[:frame] + [""] + cells[frame:]
            if len(cells) != len(names):
                raise ValueError(f"Unexpected rider row width: {race_id}")
            row = {key: value.strip() for key, value in zip(names, cells)
                   if key in FEATURES or key == "rider_identity"}
            row["source_table"] = "直近4ヶ月の成績" if grouped else "出走者表"
            row["withdrawn"] = any(
                re.search(r"[（(]\s*欠車\s*[）)]", cell) or cell.strip() == "欠車"
                for cell in cells
            )
            identity = row.pop("rider_identity", "")
            if identity:
                match = re.fullmatch(r"(.+)[ \t]+([^ \t/]+)/(\d+)/(\d+)(?:\s+（欠車）)?",
                                     identity)
                if match:
                    row.update(zip(("name", "prefecture", "age", "term"), match.groups()))
            if not re.fullmatch(r"[1-9]", row["car"]) or not row["grade"]:
                raise ValueError(f"Missing or invalid rider identity: {race_id}")
            for key in ("win", "top2", "top3"):
                if key in row:
                    row[key] = row[key].removesuffix("%").strip()
            row.update(metadata, race_id=race_id)
            rows.append(row)
        if len(rows) == row_count:
            raise ValueError(f"No rider rows: {race_id}")
    return rows


def model_input(row):
    values = {}
    for field in (*COUNTS, *RATES):
        value = row.get(field)
        if value in ("", None):
            continue
        number = int(value) if field in COUNTS else float(value)
        if not math.isfinite(number) or number < 0 or (field in RATES and number > 100):
            raise ValueError(f"Invalid model input: {field}")
        values[field] = number
    return values


def analyze(rows, output, errors):
    checks, research = [], []
    by_race = {}
    meetings = {}
    for row in rows:
        check = inspect(row)
        status = check["snapshot_status"]
        checks.append({key: row[key] for key in ("race_id", "car", *METADATA)} | check)
        row = dict(row, source_status=status)
        by_race.setdefault(row["race_id"], []).append(row)
        if status != "result_excluded":
            research.append(row)
            if row["meeting_grade"]:
                meetings[row["race_id"]] = row["meeting_grade"]

    write(output / "audit" / "snapshots.csv", checks,
          ("race_id", "car", *METADATA, "snapshot_status", "missing_fields",
           "eligible_for_review"))
    # Audit all converted records, including those excluded from research.
    races = audit([dict(row, source_status=check["snapshot_status"])
                   for row, check in zip(rows, checks)], [])
    write(output / "audit" / "races.csv", races, AUDIT_FIELDS)
    _, descriptive = run(
        [row for row in research if row["source_status"] in ("verified_pre_race", "unverified") and not row.get("withdrawn")],
        [], meetings,
    )
    write(output / "analysis" / "riders.csv", descriptive, ANALYSIS_FIELDS)

    blocked = {race["race_id"] for race in races
               if race["rate_mismatch"] or "duplicate_car" in race["flags"].split(";")}
    results, all_evidence = [], []
    positions = {race_id: race_positions(group) for race_id, group in by_race.items()}
    participants = {race_id: {row["car"]: bool(row.get("withdrawn")) for row in group}
                    for race_id, group in by_race.items()}
    for row in (row for group in by_race.values() for row in group
                if row["source_status"] == "result_excluded"):
        race_id = row["race_id"]
        item = rider_evidence(row, positions[race_id][row["car"]], participants[race_id])
        all_evidence.append(dict(item, race_id=race_id, car=row["car"], status="result_excluded"))
    for race in races:
        if race["race_id"] in blocked:
            errors.write(f"audit {race['race_id']}: {race['flags']}\n")
    for row in research:
        result = {key: row[key] for key in ("race_id", "car", "grade", "source_status")}
        result.update(models={}, final_score_allowed=False)
        race_id = row["race_id"]
        item = rider_evidence(row, positions[race_id][row["car"]], participants[race_id])
        if row.get("withdrawn"):
            result["status"] = "withdrawn"
        elif row["source_status"] != "verified_pre_race":
            result["status"] = "snapshot_not_verified"
        elif row["race_id"] in blocked:
            result["status"] = "audit_failed"
        elif row["grade"] != "A3" and row["meeting_grade"] != "F1":
            result["status"] = "meeting_not_confirmed_f1"
        else:
            try:
                checked_row = dict(row, **{field: None for field in RATES
                                           if item["rates"][field]["status"] != "matched"})
                values = attach_eligible_inputs(model_input(checked_row), item)
                evaluation = evaluate_grade(row["grade"], values,
                                            meeting=row["meeting_grade"] or None)
            except (ValueError, OverflowError) as exc:
                errors.write(f"analysis {row['race_id']}/{row['car']}: {exc}\n")
                result["status"] = "invalid_input"
            else:
                result["status"] = evaluation["status"]
                for name, model in evaluation["models"].items():
                    item["models"][name] = model_evidence(name, model, row, item)
                    if name == "challenge_escape":
                        result["models"][name] = {"status": model["status"],
                                                  "missing": model["missing"]}
                    else:
                        lead = model["lead"]
                        result["models"][name] = {
                            "status": model["status"],
                            "missing": lead["missing_inputs"],
                            "unresolved": model["unresolved"],
                            "confirmed_components": {
                                key: component["points"]
                                for key, component in lead["components"].items()
                                if component["points"] is not None
                            },
                        }
        results.append(result)
        all_evidence.append(dict(item, race_id=race_id, car=row["car"], status=result["status"]))

    race_details = {
        row["race_id"]: {key: row.get(key) for key in ("race_name", "start_at", "line_prediction")}
        for row in rows
    }
    save_json(output / "audit" / "race_details.json", race_details)
    save_json(output / "analysis" / "models.json", results)
    save_json(output / "analysis" / "evidence.json", all_evidence)
    save_json(output / "audit" / "summary.json", {
        "races": len(races),
        "converted_rows": len(rows),
        "snapshots": dict(Counter(check["snapshot_status"] for check in checks)),
        "model_statuses": dict(Counter(result["status"] for result in results)),
        "final_score_allowed": False,
    })


def collect(output, target_date=None, archive=None, *, pass_fds=(), timeout=None, historical=False):
    raw = output / "raw"
    if archive:
        shutil.copytree(archive, raw, dirs_exist_ok=True)
    else:
        env = os.environ.copy()
        for key in ("FIREBASE_SERVICE_ACCOUNT_JSON", "FIREBASE_PROJECT_ID",
                    "ANALYTICS_ADMIN_TOKEN", "ANALYTICS_ADMIN_TOKEN_FILE",
                    "FIREBASE_SERVICE_ACCOUNT_JSON_FILE", "FIREBASE_PROJECT_ID_FILE"):
            env.pop(key, None)
        if historical:
            env["HISTORICAL_LIST"] = "1"
        if target_date:
            env["TARGET_DATE"] = target_date.isoformat()
        collector = Path(__file__).resolve().with_name("main.py")
        with (output / "errors" / "collector.log").open("w", encoding="utf-8") as log:
            subprocess.run([sys.executable, str(collector)], cwd=raw, env=env,
                           stdout=log, stderr=subprocess.STDOUT, check=True,
                           pass_fds=pass_fds, timeout=timeout)


def convert_and_analyze(raw, output, errors):
    rows = extract(raw)
    write(output / "converted" / "riders.csv",
          [{key: row.get(key) for key in RIDER_FIELDS} for row in rows], RIDER_FIELDS)
    analyze(rows, output, errors)
    return len(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="New directory for this run")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--raw-dir", type=Path, help="Replay a collector output directory")
    source.add_argument("--date", type=date.fromisoformat, help="Live target date in Japan")
    parser.add_argument("--run-id", help="Unique Firestore document ID (default: generated)")
    parser.add_argument("--publish-firestore", action="store_true",
                        help="Create a Firestore document and verify its full readback")
    args = parser.parse_args(argv)
    run_id = args.run_id or uuid4().hex
    output = args.out.resolve()
    raw = output / "raw"
    archive = args.raw_dir.resolve() if args.raw_dir else None
    if archive and output.is_relative_to(archive):
        parser.error("--out must be outside --raw-dir")
    try:
        output.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        parser.exit(1, f"{exc}\n")
    for directory in ("raw", "converted", "audit", "analysis", "errors"):
        (output / directory).mkdir()
    stage = "collection"
    with (output / "errors" / "pipeline.log").open("w", encoding="utf-8") as errors:
        try:
            collect(output, target_date=args.date, archive=archive)
            stage = "conversion/analysis"
            convert_and_analyze(raw, output, errors)
            stage = "firebase"
            result = export(output, run_id, publish=args.publish_firestore)
            save_json(output / "firebase" / "status.json", result)
        except (OSError, ValueError, TypeError, KeyError, AttributeError,
                RuntimeError, subprocess.CalledProcessError) as exc:
            errors.write(f"{stage}: {exc}\n")
            print(f"{stage}: {exc}; see {output / 'errors'}", file=sys.stderr)
            return 1
        finally:
            collection_errors = raw / "collection_errors.csv"
            if collection_errors.is_file():
                collection_errors.replace(output / "errors" / collection_errors.name)
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
