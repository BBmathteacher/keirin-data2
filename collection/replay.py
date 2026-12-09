"""Compare the archived legacy path with structured parsing, without network I/O."""
import argparse
from collections import Counter
import csv
from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

from collection import netkeirin
from collection.kdreams import FIELDS, identity, normalize, parse as kdreams_parse
from provenance import inspect
from research_archive import result_tables
from run_pipeline import extract_race, has_results

PARSER_VERSION = "kdreams-html/1.1.0"
TYPES = ("pre_race_snapshot", "observed_racecard", "official_result", "payout")
META = ("schema_version", "record_type", "race_date", "venue_code", "race_number",
        "source_url", "captured_at", "capture_id", "source_sha256", "parser_version")
SCHEMAS = {
    kind: (*META, "car_number", "scheduled_start_at", "eligibility", "withdrawn",
           *(name for field in FIELDS for name in (field, field + "_status")))
    for kind in TYPES[:2]
}
SCHEMAS["official_result"] = (*META, "car_number", "place", "place_status", "published_place", "winning_technique")
SCHEMAS["payout"] = (*META, "ticket_type", "detail_id", "combination", "combination_kind",
                     "yen", "status", "popularity", "published_text")
COMPARE_FIELDS = ("race_id", "record_type", "car_number", "field", "legacy", "structured", "reason")
NUMBER_FIELDS = frozenset(FIELDS) - {"name", "prefecture", "grade", "line"}
DECIMAL_FIELDS = {"score", "win", "top2", "top3"}


class NoLegacy(Exception):
    """The legacy comparison exists for K Dreams archives only."""


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def write_json(path, value):
    with path.open("x", encoding="utf-8") as handle:
        handle.write(encoded(value) + "\n")


def raw_tables(page):
    return [[[cell.get_text(" ", strip=True) for cell in row.find_all(["td", "th"])]
             for row in table.find_all("tr")] for table in page.find_all("table")]


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def verify_source(url, key):
    parsed = urlsplit(url)
    if parsed.scheme == "https" and parsed.netloc == netkeirin.HOST:
        ids = parse_qs(parsed.query).get("race_id", [])
        kind = re.fullmatch(r"/race/(entry|result)/", parsed.path)
        if not kind or len(ids) != 1 or netkeirin.race_key(ids[0]) != key:
            raise ValueError("source URL and manifest race keys differ")
        return kind[1] == "result"
    match = re.fullmatch(r"/[^/]+/racedetail/([0-9]+)/", parsed.path)
    if parsed.scheme != "https" or parsed.netloc != "keirin.kdreams.jp" or not match:
        raise ValueError("unrecognized source URL")
    if tuple(identity(match[1]).values()) != key:
        raise ValueError("source URL and manifest race keys differ")
    return any(value.lower() == "result" for value in parse_qs(parsed.query).get("pageType", ()))


def field_value(field, value):
    if value in ("", None):
        return None
    if field in DECIMAL_FIELDS:
        return float(value)
    return int(value) if field in NUMBER_FIELDS else value


def structured(entry, key, html, page, tables):
    source = entry["source"]
    result_url = verify_source(source, key)
    captured = timestamp(entry.get("fetched_at"))
    netkeirin_source = urlsplit(source).netloc == netkeirin.HOST
    parse = netkeirin.parse if netkeirin_source else kdreams_parse
    metadata, cards, finishes, payouts, verified, issues = parse(page, key, source, captured)
    declared_start = entry.get("start_at")
    if declared_start and (timestamp(declared_start) is None or
                           timestamp(declared_start) != timestamp(metadata["start_at"])):
        issues["scheduled_start"] = "manifest and original HTML disagree"
    result_evidence = (result_url or entry.get("record_type") in ("result", "official_result")
                       or has_results(tables))
    starts = timestamp(metadata["start_at"])
    if not captured:
        eligibility = "capture_time_unverified"
    elif result_evidence or page.select_one(".result_table, .refund_table, #All_Result_Table, .Payout_Detail_Table"):
        eligibility = "result_page"
    elif starts and captured >= starts:
        eligibility = "observed_after_start"
    elif not verified or "scheduled_start" in issues:
        eligibility = "start_time_unverified"
    elif "racecard_rows" in issues:
        eligibility = "racecard_integrity_failed"
    else:
        eligibility = "verified_pre_race"
    digest = sha256(html).hexdigest()
    capture_time = metadata["captured_at"]
    capture_id = sha256(encoded([key, source, capture_time, entry.get("fetched_at")
                                 if capture_time is None else None, digest]).encode()).hexdigest()
    common = dict(schema_version="1", race_date=key[0], venue_code=key[1], race_number=int(key[2]),
                  source_url=source, captured_at=capture_time, capture_id=capture_id,
                  source_sha256=digest, parser_version=netkeirin.PARSER_VERSION if netkeirin_source else PARSER_VERSION)
    records = {kind: [] for kind in TYPES}
    kind = TYPES[0] if eligibility == "verified_pre_race" else TYPES[1]
    for row in cards:
        features = {field: {"value": field_value(field, row[field]), "status": row[field + "_status"]}
                    for field in FIELDS}
        if features["score_rank"]["status"] == "derived":
            features["score_rank"].update(method="competition_rank_descending",
                                          input_capture_id=capture_id, parser_version=common["parser_version"])
        records[kind].append(dict(common, record_type=kind, car_number=int(row["car"]),
                                  scheduled_start_at=metadata["start_at"] or None,
                                  eligibility=eligibility, withdrawn=row["withdrawn"], features=features))
    # A numeric placement in the site's results table is evidence of a published result.
    if any(row["place"].isdecimal() for row in finishes) or result_evidence or page.select_one(".refund_table, .Payout_Detail_Table"):
        statuses = {"失": "disqualified", "失格": "disqualified", "欠": "withdrawn",
                    "欠車": "withdrawn", "落": "did_not_finish", "落車": "did_not_finish",
                    "棄": "did_not_finish", "棄権": "did_not_finish", "中止": "cancelled"}
        for row in finishes:
            text = row["place"]
            place = int(text) if text.isdecimal() else None
            status = "placed" if place is not None else statuses.get(text, "other_published_status")
            records["official_result"].append(dict(common, record_type="official_result",
                car_number=int(row["car"]), place=place, place_status=status, published_place=text,
                winning_technique=row.get("technique")))
    for index, row in enumerate(payouts, 1):
        combination = row.get("combination")
        yen, popularity = row.get("yen"), row.get("popularity")
        records["payout"].append(dict(common, record_type="payout", detail_id=index,
            ticket_type=row["ticket"], combination=combination if combination and re.search(r"[0-9]", combination) else None,
            combination_kind="frame" if row["ticket"].startswith("2枠") else "car",
            yen=int(yen) if yen else None, popularity=int(popularity) if popularity else None,
            status=row["status"], published_text=" ".join(filter(None, (combination, row.get("published_text")))) or None))
    return records, issues


def normalized(value, field):
    if value in (None, "", "-", "―", "未掲載"):
        return None
    text = " ".join(normalize(str(value)).split())
    if field in NUMBER_FIELDS:
        try:
            return Decimal(text).normalize()
        except InvalidOperation:
            pass
    return text


def legacy_payouts(table):
    """Normalize the legacy two-row flattened refund table for comparison."""
    if len(table) != 2:
        return None
    top, bottom = (["".join(normalize(cell).split()) for cell in row] for row in table)
    if (len(top) != 11 or len(bottom) != 6 or
            top[::3][:4] != ["2枠連", "2車連", "3連勝", "ワイド"] or
            [top[i] for i in (1, 4, 7)] != ["複"] * 3 or bottom[::2] != ["単"] * 3):
        return None
    cells = dict(zip(("2枠複", "2車複", "3連複", "ワイド", "2枠単", "2車単", "3連単"),
                     [top[i] for i in (2, 5, 8, 10)] + bottom[1::2]))
    amounts = Counter()
    pattern = r"([0-9](?:[-=][0-9])+)([0-9][0-9,]*)円(?:\(([0-9]+)\))?"
    for ticket, content in cells.items():
        if content in ("未発売", "発売なし"):
            amounts[ticket, None, None, None, "not_applicable"] += 1
        elif not content:
            amounts[ticket, None, None, None, "not_published"] += 1
        else:
            matches = list(re.finditer(pattern, content))
            if "".join(match[0] for match in matches) != content:
                return None
            for match in matches:
                amounts[ticket, match[1], int(match[2].replace(",", "")),
                        int(match[3]) if match[3] else None, "ok"] += 1
    return amounts


def payout_comparable(records):
    return Counter((row["ticket_type"], row["combination"], row["yen"], row["popularity"], row["status"])
                   for row in records)


def compare(race_id, old, old_results, records, metrics):
    differences = []

    def add(kind, car, field, left, right, reason):
        differences.append(dict(race_id=race_id, record_type=kind, car_number=car, field=field,
                                legacy=left, structured=right, reason=reason))

    previous = {int(row["car"]): row for row in old}
    current = {row["car_number"]: row for kind in TYPES[:2] for row in records[kind]}
    for car in sorted(previous.keys() | current.keys()):
        left, right = previous.get(car), current.get(car)
        if left is None or right is None:
            metrics["riders_unmatched"] += 1
            add("racecard", car, "presence", left is not None, right is not None, "participant_set_differs")
            continue
        metrics["riders_matched"] += 1
        legacy_eligible = inspect(left)["snapshot_status"] == "verified_pre_race"
        new_eligible = right["record_type"] == TYPES[0]
        if legacy_eligible != new_eligible:
            add("racecard", car, "eligibility", legacy_eligible, new_eligible,
                right["eligibility"] if not new_eligible else "legacy_ineligible")
        for field, item in right["features"].items():
            old_value = left.get(field)
            if field == "line":
                previous_positions = [f"{group}:{slot}" for group, cars in enumerate(left["line_prediction"], 1)
                                      for slot, number in enumerate(cars, 1) if number == str(car)]
                old_value = previous_positions[0] if len(previous_positions) == 1 else None
            if item["status"] == "derived":
                continue
            old_normalized = normalized(old_value, field)
            new_normalized = normalized(item["value"], field)
            if item["status"] == "failed":
                reason = "structured_field_failed"
            elif old_normalized == new_normalized:
                if new_normalized is not None:
                    metrics["fields_matched"] += 1
                else:
                    metrics["fields_both_missing"] += 1
                continue
            elif field == "line":
                reason = "line_position_differs"
            elif old_normalized is None:
                reason = "legacy_value_missing"
            else:
                reason = "published_value_differs"
            metrics["fields_different"] += 1
            add("racecard", car, field, old_value, item, reason)
    legacy_finish = {int(row["car"]): row["place"] for row in old_results["finish"]
                     if re.fullmatch(r"[1-9]", normalize(row["car"] or ""))}
    current_finish = {row["car_number"]: row["published_place"] for row in records["official_result"]}
    for car in sorted(legacy_finish.keys() | current_finish.keys()):
        left, right = legacy_finish.get(car), current_finish.get(car)
        if normalize(left or "") == normalize(right or ""):
            metrics["results_matched"] += 1
        else:
            metrics["results_different"] += 1
            add("official_result", car, "place", left, right, "result_differs")
    legacy_refunds = old_results["payout_table"]
    if records["payout"] or legacy_refunds:
        previous_amounts = legacy_payouts(legacy_refunds)
        if previous_amounts is None:
            metrics["payout_races_uncomparable"] += 1
            add("payout", None, "representation", len(legacy_refunds), len(records["payout"]),
                "legacy_payout_table_unstructured" if legacy_refunds else "legacy_payout_table_missing")
        else:
            current_amounts = payout_comparable(records["payout"])
            intersection = sum((previous_amounts & current_amounts).values())
            metrics["payout_details_matched"] += intersection
            metrics["payout_details_different"] += sum((previous_amounts | current_amounts).values()) - intersection
            if previous_amounts != current_amounts:
                add("payout", None, "details", list((previous_amounts - current_amounts).items()),
                    list((current_amounts - previous_amounts).items()), "payout_details_differ")
    return differences


def write_records(output, records):
    for kind, rows in records.items():
        write_json(output / f"{kind}.json", rows)
        with (output / f"{kind}.csv").open("x", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=SCHEMAS[kind])
            writer.writeheader()
            for row in rows:
                flat = {k: v for k, v in row.items() if k != "features"}
                for field, feature in row.get("features", {}).items():
                    flat[field] = feature["value"]
                    flat[field + "_status"] = feature["status"]
                writer.writerow(flat)


def process(detail, entry, key, output):
    race_id = entry["race_id"]
    if entry.get("status") == "error":
        raise ValueError("archived acquisition failed")
    html = (detail / (race_id + ".html")).read_bytes()
    page = BeautifulSoup(html, "html.parser", from_encoding="utf-8")
    tables = raw_tables(page)
    records, issues = structured(entry, key, html, page, tables)
    parent = output.joinpath(*key[:-1])
    parent.mkdir(parents=True, exist_ok=True)
    # Stage all record sets before exposing a complete race directory.
    with TemporaryDirectory(dir=parent) as temporary:
        bundle = Path(temporary) / "race"
        bundle.mkdir()
        write_records(bundle, records)
        bundle.rename(parent / key[-1])

    comparison = Counter()
    archived_tables = detail / (race_id + ".json")
    try:
        if urlsplit(entry["source"]).netloc == netkeirin.HOST:
            raise NoLegacy
        legacy_tables = json.loads(archived_tables.read_text(encoding="utf-8")) if archived_tables.is_file() else tables
        previous = extract_race(detail, entry, legacy_tables)
        if len({row["car"] for row in previous}) != len(previous):
            raise ValueError("duplicate legacy racecard car")
        old_results = result_tables(legacy_tables)
        differences = compare(race_id, previous, old_results, records, comparison)
    except NoLegacy:
        differences = []  # the legacy comparison exists for K Dreams archives only
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        issues["legacy"] = str(exc)
        differences = []
    stats = {kind: len(rows) for kind, rows in records.items()}
    statuses = Counter(feature["status"] for kind in TYPES[:2] for row in records[kind]
                       for feature in row["features"].values())
    riders = [row for kind in TYPES[:2] for row in records[kind]]
    coverage = {
        "eligibility": Counter(row["eligibility"] for row in riders),
        "timing": Counter(timing(row) for row in riders),
        "grades": Counter(row["features"]["grade"]["value"] or "unknown" for row in riders),
        "payout_statuses": Counter(row["status"] for row in records["payout"]),
        "tickets": Counter(row["ticket_type"] for row in records["payout"]),
        "zeros": Counter(field for row in riders for field, item in row["features"].items()
                         if item["status"] == "ok" and item["value"] == 0),
        "derived": Counter(field for row in riders for field, item in row["features"].items()
                           if item["status"] == "derived"),
        "comparison": comparison,
        "feature_statuses": statuses,
        "difference_reasons": Counter(diff["reason"] for diff in differences),
    }
    return stats, statuses, issues, differences, coverage


def timing(row):
    captured = timestamp(row["captured_at"])
    starts = timestamp(row["scheduled_start_at"])
    if captured is None:
        return "capture_time_unknown"
    if starts is None:
        return "start_time_unknown"
    return "before_start" if captured < starts else "at_or_after_start"


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def add_coverage(total, key, stats, coverage):
    for dimension, identifier in (("all", "all"), ("by_date", key[0]), ("by_venue", key[1]),
                                  ("by_date_and_venue", "/".join(key[:2]))):
        group = total.setdefault(dimension, {}).setdefault(identifier, {})
        group.setdefault("counts", Counter()).update({"races": 1, **stats})
        for label, counts in coverage.items():
            group.setdefault(label, Counter()).update(counts)


def calculate_rates(coverage):
    for groups in coverage.values():
        for group in groups.values():
            counts, comparison = group["counts"], group["comparison"]
            group["rates"] = {
                "eligible_riders": ratio(counts["pre_race_snapshot"],
                                         counts["pre_race_snapshot"] + counts["observed_racecard"]),
                "matched_riders": ratio(comparison["riders_matched"],
                                           comparison["riders_matched"] + comparison["riders_unmatched"]),
                "matched_fields": ratio(comparison["fields_matched"],
                                        comparison["fields_matched"] + comparison["fields_different"]),
                "matched_results": ratio(comparison["results_matched"],
                                         comparison["results_matched"] + comparison["results_different"]),
                "matched_payout_details": ratio(comparison["payout_details_matched"],
                    comparison["payout_details_matched"] + comparison["payout_details_different"]),
            }


def replay(source, output):
    if output.resolve().is_relative_to(source.resolve()):
        raise ValueError("output must be outside the archive")
    raw = source / "raw" if (source / "raw" / "detail_raw").is_dir() else source
    detail = raw / "detail_raw"
    manifest = json.loads((detail / "manifest.json").read_text(encoding="utf-8"))
    if not isinstance(manifest, list) or not manifest:
        raise ValueError("empty or invalid archive manifest")
    output.mkdir(parents=True, exist_ok=False)
    seen = set()
    aggregates = {}
    totals, statuses, reasons = Counter(), Counter(), Counter()
    with (output / "races.jsonl").open("x", encoding="utf-8") as journal, \
            (output / "differences.csv").open("x", encoding="utf-8-sig", newline="") as csv_file, \
            (output / "differences.jsonl").open("x", encoding="utf-8") as json_file:
        writer = csv.DictWriter(csv_file, fieldnames=COMPARE_FIELDS)
        writer.writeheader()
        for entry in manifest:
            race_id = entry.get("race_id") if isinstance(entry, dict) else None
            totals["target_entries"] += 1
            report = {"race_id": race_id}
            try:
                if not isinstance(race_id, str):
                    raise ValueError("invalid manifest race ID")
                key = tuple(identity(race_id).values())
                report["race_key"] = key
                if key in seen:
                    raise ValueError("duplicate manifest race key")
                seen.add(key)
                stats, fields, issues, differences, coverage = process(detail, entry, key, output)
                add_coverage(aggregates, key, stats, coverage)
                totals["saved_races"] += 1
                totals.update(stats)
                statuses.update(fields)
                reasons.update(diff["reason"] for diff in differences)
                for diff in differences:
                    writer.writerow({k: encoded(v) if isinstance(v, (dict, list)) else v for k, v in diff.items()})
                    json_file.write(encoded(diff) + "\n")
                report.update(records=stats, differences=len(differences), issues=issues, coverage=coverage)
                totals["races_with_issues"] += int(bool(issues))
            except (ValueError, KeyError, OSError, TypeError) as exc:
                report["error"] = str(exc)
                totals["failed_entries"] += 1
            journal.write(encoded(report) + "\n")
            journal.flush()
            csv_file.flush()
            json_file.flush()
    calculate_rates(aggregates)
    write_json(output / "coverage.json", aggregates)
    write_json(output / "summary.json", dict(parser_version=PARSER_VERSION, totals=totals,
                feature_statuses=statuses, difference_reasons=reasons))
    return int(bool(totals["failed_entries"] or totals["races_with_issues"]))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--raw-dir", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    return replay(args.raw_dir, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
