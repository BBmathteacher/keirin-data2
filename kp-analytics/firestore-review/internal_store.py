"""Admin-only internal daily document: every race of the day, including rank-outside and unscored.

Approved 2026-12-07: viewers see SS/S/A/B only, administrators can also check rank-outside and
unscored races, and internal data keeps all races. Rows come from the daily review draft
(engine scores with the policy rank, not yet approved). Never part of the public projection.
Path: kr_admin_v1/internal_daily/days/{JST date}. Emulator only, like publish_official.py.
"""
import argparse
import json
from pathlib import Path

from publish_official import Emulator, instant, stamp, unwire, utc_now
from validate_publication import TOKYO

STATUS = "internal_all_races_v1"
SCORING_STATES = {"internal_scored", "unscored", "excluded", "missing_data"}


def rows_from_draft(draft):
    """One row per race. Scored races keep the engine score and proposed rank; others keep the reason."""
    rows = []
    for race in draft["races"]:
        rows.append(base(race) | {"scoring": {
            "status": "internal_scored", "score": int(race["score"]), "rank": race["rank_proposed"],
            "score_100": race["score_100_display"], "scored_at": race["cutoff"], "rank_policy": race["rank_policy"]},
            # Engine breakdown of the adopted model (rank-outside included), from the scored candidate.
            "analysis": race.get("internal_analysis")})
    for race in draft.get("unscored", []):
        # Unscored: the engine's reason and the items it recorded as missing. No breakdown is made up.
        rows.append(base(race) | {"scoring": {"status": race["status"], "reason": race["reason"],
                                              "missing": list(race.get("missing_items") or [])}})
    return sorted(rows, key=lambda r: (r["venue_code"], r["race_number"]))


def base(race):
    return {"venue_code": race["venue_code"], "race_number": int(race["race_number"]),
            "venue_name": race.get("venue_name"), "grade": race.get("grade"), "period": race.get("period"),
            "scheduled_start_at": race["scheduled_start_at"], "model_id": race.get("model_id"),
            "capture_id": race["capture_id"], "captured_at": race.get("captured_at")}


def validate(document):
    if set(document) - {"schema_version", "race_date", "publication_status", "races", "race_keys", "updated_at"} or (
            document["schema_version"], document["publication_status"]) != ("1", STATUS):
        raise ValueError("invalid internal envelope")
    keys = set()
    for row in document["races"]:
        key = (row["venue_code"], row["race_number"])
        if key in keys or row["scoring"]["status"] not in SCORING_STATES:
            raise ValueError("duplicate or invalid internal race")
        keys.add(key)


class InternalEmulator(Emulator):
    collection = "kr_admin_v1/internal_daily/days"
    status = STATUS

    @staticmethod
    def check(document):
        validate(document)

    def append(self, day, row):
        """Add a race once. A later capture never overwrites an earlier stored row."""
        for _ in range(4):
            code, prior = self.get(day)
            if code not in (200, 404):
                return "read_failed"
            existing = unwire({"mapValue": {"fields": prior["fields"]}}) if code == 200 else None
            races = existing["races"] if existing else []
            previous = next((r for r in races if (r["venue_code"], r["race_number"]) ==
                             (row["venue_code"], row["race_number"])), None)
            if previous is not None:
                previous["scheduled_start_at"] = stamp(instant(previous["scheduled_start_at"]))
                return "already_stored" if previous == row else "kept_earlier_capture"
            document = {"schema_version": "1", "race_date": day, "publication_status": self.status,
                        "races": races + [row], "race_keys": [
                            {"venue_code": r["venue_code"], "race_number": r["race_number"]} for r in races + [row]]}
            self.check(document)
            code, response = self.commit(day, document, prior if existing else None)
            if code == 200:
                return "stored"
            if response.get("error", {}).get("status") in ("ABORTED", "FAILED_PRECONDITION", "ALREADY_EXISTS") or code == 503:
                continue
            return "commit_rejected"
        return "retry_exhausted"


def store(draft, emulator):
    day_rows = {}
    for row in rows_from_draft(draft):
        day = instant(row["scheduled_start_at"]).astimezone(TOKYO).date().isoformat()
        row["scheduled_start_at"] = stamp(instant(row["scheduled_start_at"]))
        day_rows.setdefault(day, []).append(row)
    report = []
    for day, rows in sorted(day_rows.items()):
        for row in rows:
            reason = emulator.append(day, row) if emulator else "would_store"
            report.append({"race_key": [day, row["venue_code"], row["race_number"]],
                           "status": row["scoring"]["status"], "reason": reason})
    return {"finished_at": stamp(utc_now()), "mode": "emulator" if emulator else "dry_run", "rows": report}



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--draft", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--write-emulator", action="store_true")
    parser.add_argument("--write-production", action="store_true", help="kr-publisher, administrator-only data")
    args = parser.parse_args()
    if args.write_production:
        from production_store import production
        target = production(InternalEmulator)()
    else:
        target = InternalEmulator() if args.write_emulator else None
    result = store(json.loads(args.draft.read_bytes()), target)
    if args.write_production:
        result["mode"] = "production"
    with args.report.open("x", encoding="utf-8") as out:
        json.dump(result, out, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
