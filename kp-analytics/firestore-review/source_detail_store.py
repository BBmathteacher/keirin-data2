"""Administrator-only source detail of a day: rider figures and line forecasts of every captured race.

Decision 2A (2026-12-10): the approved projection stays schema 3 (car numbers only); the rider figures
and line forecasts go to this administrator-only document, which the administrator screen reads.
Path: kr_admin_v1/source_detail/days/{JST date} (firestore.rules: administrator get only, no client
writes). Append-only like the internal document: a race is stored once, a later capture never replaces
it. Missing figures stay null with their reason; nothing is filled in.
"""
import argparse
import json
from pathlib import Path

from internal_store import InternalEmulator
from publish_official import instant, stamp, utc_now
from validate_publication import TOKYO

STATUS = "source_detail_v1"
FIELDS = {"venue_code", "race_number", "capture_id", "scheduled_start_at", "riders", "riders_status",
          "lines", "lines_status", "withdrawn"}
# ジカ競り (added 2026-12-12): rows stored before carry no contest fields and stay valid.
CONTEST = {"contest", "contest_basis"}


def validate(document):
    if set(document) - {"schema_version", "race_date", "publication_status", "races", "race_keys", "updated_at"} or (
            document["schema_version"], document["publication_status"]) != ("1", STATUS):
        raise ValueError("invalid source detail envelope")
    keys = set()
    for row in document["races"]:
        key = (row["venue_code"], row["race_number"])
        if key in keys or set(row) not in (FIELDS, FIELDS | CONTEST) or row.get("contest") not in (True, False, None):
            raise ValueError("duplicate or invalid source detail race")
        keys.add(key)
        for line in row["lines"] or []:
            if not isinstance(line, dict) or not all(type(car) is int and 1 <= car <= 9 for car in line["cars"]):
                raise ValueError("invalid line forecast")


class SourceDetailEmulator(InternalEmulator):
    collection = "kr_admin_v1/source_detail/days"
    status = STATUS

    @staticmethod
    def check(document):
        validate(document)


def store(detail, target):
    report = []
    for row in detail["races"]:
        row = dict(row, scheduled_start_at=stamp(instant(row["scheduled_start_at"])))
        day = instant(row["scheduled_start_at"]).astimezone(TOKYO).date().isoformat()
        reason = target.append(day, row) if target else "would_store"
        report.append({"race_key": [day, row["venue_code"], row["race_number"]], "riders": row["riders_status"],
                       "lines": row["lines_status"], "reason": reason})
    return {"finished_at": stamp(utc_now()), "mode": "emulator" if target else "dry_run", "rows": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--detail", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--write-emulator", action="store_true")
    parser.add_argument("--write-production", action="store_true", help="kr-publisher, administrator-only data")
    args = parser.parse_args()
    if args.write_production:
        from production_store import production
        target = production(SourceDetailEmulator)()
    else:
        target = SourceDetailEmulator() if args.write_emulator else None
    result = store(json.loads(args.detail.read_bytes()), target)
    if args.write_production:
        result["mode"] = "production"
    with args.report.open("x", encoding="utf-8") as out:
        json.dump(result, out, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
