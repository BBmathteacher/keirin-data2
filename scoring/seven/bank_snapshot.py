"""Publish and independently audit the December bank rankings and source coverage."""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path

from scoring.a12.banks import build_version as methods_version
from scoring.s_official.engine import RULES as S_RULES
from scoring.seven.bank_review import BANK_PATHS, MONTH
from scoring.seven.replay import read, table
from scoring.v22.official.banks import JST, build_version, period_for, publish

METHODS = ("escape", "makuri", "sashi")
GROUPS = ("challenge", "a12", "s")


def run(evidence, source, previous, output):
    start, end = period_for(MONTH)
    if (evidence["start"], evidence["end"]) != (start, end):
        raise ValueError("unexpected collection window")
    source_rows = read(source)
    source_index = {(row["bank_code"], row["group"]): row for row in source_rows}
    by_id = {row["race_id"]: row for row in evidence["races"]}
    if len(by_id) != len(evidence["races"]):
        raise ValueError("duplicate race")
    start_date, end_date = date.fromisoformat(start), date.fromisoformat(end)
    days = [(start_date + timedelta(days=offset)).isoformat()
            for offset in range((end_date - start_date).days + 1)]
    calendars = []
    scheduled = set()
    race_days = Counter(row["date"] for row in by_id.values())
    for day, program, result in zip(days, evidence["calendars"], evidence["result_calendars"], strict=True):
        if program["date"] != day or result["date"] != day or program["meetings"] != result["meetings"]:
            raise ValueError(f"calendar indexing differs: {day}")
        scheduled.update((day, meeting) for meeting in program["meetings"])
        calendars.append(dict(date=day, meetings=len(program["meetings"]), listed_races=race_days[day],
                              program_source=program["url"], program_fetched_at=program["fetched_at"],
                              result_source=result["url"], result_fetched_at=result["fetched_at"]))
    meetings = {(row["date"], row["race_id"][:-2]) for row in by_id.values()}
    if scheduled != meetings:
        raise ValueError("race ledger and meeting calendars disagree")
    november = {row["race_id"]: row for row in previous["races"]}
    fields = ("group", "status", "methods", "winner_cars", "listing_fetched_at", "result_fetched_at")
    new_november = {race_id for race_id, race in by_id.items() if race["date"].startswith("2026-11")}
    november_changes = [{"race_id": race_id, "reason": "new" if race_id not in november else
                         "absent" if race_id not in by_id else "evidence_changed"}
                        for race_id in sorted(new_november | november.keys())
                        if race_id not in november or race_id not in by_id or
                        any(november[race_id].get(field) != by_id[race_id].get(field) for field in fields)]
    observed = Counter()
    missing = Counter()
    wins = Counter()
    coverage = Counter()
    for race in by_id.values():
        group, status, code = (race[k] for k in ("group", "status", "bank_code"))
        coverage[(race["date"][:7], group or "unknown", status)] += 1
        if status == "ok":
            for cohort in (group, "men"):
                observed[code, cohort] += 1
                wins.update((code, cohort, method) for method in race["methods"])
        elif status in ("missing", "unknown_group"):
            missing[code, "men"] += 1
            for cohort in GROUPS if group is None else (group,):
                missing[code, cohort] += 1
    for key, row in source_index.items():
        if (row["observed_race_count"], row["missing_race_count"]) != (observed[key], missing[key]):
            raise ValueError(f"independent race count differs: {key}")
        if row["statistics_status"] == "complete":
            totals = [wins[(*key, method)] for method in (*METHODS, "other")]
            if totals != [row[f"{method}_wins"] for method in (*METHODS, "other")] or sum(totals) != row["winner_count"]:
                raise ValueError(f"independent winner count differs: {key}")

    published_at = datetime.now(JST).isoformat(timespec="seconds")
    snapshots = (build_version(source, MONTH, published_at=published_at),
                 methods_version(source, MONTH, published_at=published_at),
                 methods_version(source, MONTH, group="s", rules=S_RULES, published_at=published_at))
    rankings = []
    for group, snapshot in zip(GROUPS, snapshots, strict=True):
        methods = {"escape": snapshot["venues"]} if group == "challenge" else snapshot["methods"]
        for method, banks in methods.items():
            ratios = {code: Fraction(wins[code, group, method], row["winner_count"])
                      for (code, cohort), row in source_index.items()
                      if cohort == group and row["statistics_status"] == "complete"}
            descending = sorted(ratios.values(), reverse=True)
            ascending = descending[::-1]
            if set(ratios) != set(banks):
                raise ValueError("ranking coverage differs")
            for code, ratio in sorted(ratios.items(), key=lambda item: (-item[1], item[0])):
                rank = descending.index(ratio) + 1
                bottom = ascending.index(ratio) + 1
                top = (20 if group == "challenge" else 15) if rank <= 4 else 10 if rank <= 9 else 5 if rank <= 12 else 0
                overlap = bool(top and bottom <= 7)
                points = 0 if overlap else -10 if bottom <= 7 else top
                row = banks[code]
                if (row["rank"], row["bottom_rank"], row["points"], row["overlap"]) != (rank, bottom, points, overlap):
                    raise ValueError("independent points differ")
                rankings.append(dict(group=group, method=method, bank_code=code,
                                     bank_name=source_index[code, group]["bank_name"], share_exact=str(ratio),
                                     wins=row["wins"], winner_count=row["winner_count"],
                                     share_pct=source_index[code, group][f"{method}_pct"],
                                     rank=rank, bottom_rank=bottom, points=points, overlap=overlap,
                                     period_start=start, period_end=end, available_at=snapshot["available_at"]))
    output.mkdir(parents=True, exist_ok=True)
    table(output, "calendar_coverage", calendars)
    table(output, "bank_characteristics", source_rows)
    table(output, "rankings", rankings)
    table(output, "coverage", [dict(month=month, group=group, status=status, races=count)
                               for (month, group, status), count in sorted(coverage.items())])
    table(output, "november_differences", november_changes, fields=("race_id", "reason"))
    race_payload = (json.dumps(evidence, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    (output / "race_evidence.json.gz").write_bytes(gzip.compress(race_payload, mtime=0))
    (output / "bank_characteristics.json").write_bytes(source.read_bytes())
    (output / "audit.json").write_text(json.dumps(dict(
        period_start=start, period_end=end, published_at=published_at, calendar_days=len(evidence["calendars"]),
        race_evidence_sha256=sha256(race_payload).hexdigest(),
        races=len(by_id), prior_november=len(november), audited_november=len(new_november),
        november_differences=len(november_changes), independent_rollup_rows=len(source_index),
        independent_ranking_rows=len(rankings), ranking_sizes=dict(Counter(
            f"{row['group']}_{row['method']}" for row in rankings))), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    for directory, snapshot in zip(BANK_PATHS, snapshots, strict=True):
        publish(directory, MONTH, snapshot)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("evidence", "source", "previous", "out"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    params = cli.parse_args()
    run(read(params.evidence), params.source, read(params.previous), params.out)
