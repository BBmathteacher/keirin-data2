"""Import locally exported CSV rows into the existing replay layout."""
from collections import defaultdict
import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path

from backtest.engine import KEY, encode, is_digest, key
from backtest.parallel import KINDS, time_or_none
from collection.replay import DECIMAL_FIELDS, FIELDS, NUMBER_FIELDS, SCHEMAS, verify_source

MISSING = {"not_published", "failed", "not_applicable", "unknown"}


def typed(field, value):
    if field not in NUMBER_FIELDS:
        return value
    if field not in DECIMAL_FIELDS:
        return int(value)
    number = Decimal(value)
    if not number.is_finite():
        raise ValueError("invalid number")
    value = float(number)
    if value == float("inf") or value == float("-inf"):
        raise ValueError("number out of range")
    return value


def feature(row, field):
    value = (row.get(field) or "").strip()
    status = (row.get(field + "_status") or "").strip() or "unknown"
    if status == "ok" and value:
        return {"value": typed(field, value), "status": status}
    if status in MISSING and not value:
        return {"value": None, "status": status}
    if status == "derived":
        # Flattened exports do not carry the derivation's method/input metadata.
        return {"value": None, "status": "unknown"}
    if status == "unknown" and value:
        raise ValueError("feature value has no state")
    raise ValueError("inconsistent feature value and state")


def convert(row, address):
    kind = row["record_type"]
    if kind not in KINDS or row["schema_version"] != "1":
        raise ValueError("unsupported CSV record type or version")
    if not all(is_digest(row[name]) for name in ("capture_id", "source_sha256")):
        raise ValueError("missing original capture ID or source digest")
    if not row["parser_version"].strip():
        raise ValueError("missing parser version")
    result_url = verify_source(row["source_url"], (*address[:2], f"{address[2]:02d}"))
    captured = time_or_none(row["captured_at"])
    item = {name: row[name] for name in ("schema_version", "record_type", "source_url",
                                        "capture_id", "source_sha256", "parser_version")}
    item.update(dict(zip(KEY, address)), captured_at=captured.isoformat() if captured else None)
    if kind == "official_result":
        status = row["place_status"]
        place = int(row["place"]) if row["place"].strip() else None
        if (status == "placed" and (place is None or not 1 <= place <= 9)
                or status != "placed" and place is not None):
            raise ValueError("inconsistent official placement")
        return item | {"place": place, "place_status": status, "published_place": row["published_place"]}
    start = time_or_none(row["scheduled_start_at"])
    withdrawn = row["withdrawn"].strip().lower()
    if withdrawn not in ("true", "false"):
        raise ValueError("withdrawn must be True or False")
    eligibility = row["eligibility"]
    eligible = (kind == "pre_race_snapshot" and eligibility == "verified_pre_race" and
                captured is not None and start is not None and captured < start and not result_url)
    if not eligible:
        if captured is None or start is None:
            eligibility = "capture_or_start_time_unverified"
        elif captured >= start or result_url:
            eligibility = "observed_after_start" if not result_url else "result_page"
        elif eligibility == "verified_pre_race":
            eligibility = "unverified_csv"
    return item | {
        "record_type": "pre_race_snapshot" if eligible else "observed_racecard",
        "scheduled_start_at": start.isoformat() if start else None,
        "eligibility": eligibility, "withdrawn": withdrawn == "true",
        "features": {field: feature(row, field) for field in FIELDS},
    }


def import_csv(source, output):
    grouped = defaultdict(lambda: defaultdict(list))
    errors, total = [], 0
    required = set(KEY) | {"record_type", "schema_version"}
    with source.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames) or required - set(reader.fieldnames):
            raise ValueError("CSV requires normalized v1 key and record type headers")
        for line, row in enumerate(reader, 2):
            total += 1
            address = None
            try:
                if None in row or any(value is None for value in row.values()):
                    raise ValueError("CSV row width differs from header")
                address = key(row | {"race_number": int(row["race_number"]), "car_number": int(row["car_number"])})
                if set(SCHEMAS.get(row["record_type"], ())) - set(row):
                    raise ValueError("CSV is missing normalized record columns")
                item = convert(row, address)
                grouped[address[:3]][item["record_type"]].append(item)
            except (ValueError, KeyError, TypeError, InvalidOperation, OverflowError) as exc:
                errors.append({"race_key": address[:3] if address else None, "line": line,
                               "issues": {"library_csv": str(exc)}})
    output.mkdir(parents=True, exist_ok=False)
    for (date, venue, race), kinds in grouped.items():
        folder = output / date / venue / f"{race:02d}"
        folder.mkdir(parents=True)
        for kind, rows in kinds.items():
            (folder / f"{kind}.json").write_bytes(encode(rows))
    (output / "races.jsonl").write_bytes(b"".join(encode(error) for error in errors))
    return {"input_rows": total, "saved_races": len(grouped), "invalid_rows": len(errors)}
