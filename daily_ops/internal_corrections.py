"""Correction candidates for internal rows stored before 2026-12-10 without display facts.

Only facts with an exact basis are filled; everything else stays missing:
  venue_name  from the venue code table (the same table the daily run uses: JKA venue code -> name)
  period      from an approved race of the same venue and day, whose period was taken from the collector's
              meeting tab; the collector assigns the period per venue (all races of a venue share it)
  grade, captured_at   not restorable (they come from the pre-race capture, which was not kept): unchanged

  candidates  read-only: counts per field (fillable / kept missing), race numbers only
  apply       production write, after the administrator's approval: copies the stored document unchanged to
              kr_admin_v1/internal_revisions/days/{day}--{sha12}, then replaces it conditionally on its version

  python -m daily_ops.internal_corrections candidates --day 2026-12-09
  python -m daily_ops.internal_corrections apply --day 2026-12-09
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

REVIEW = Path(__file__).resolve().parents[1] / "kp-analytics" / "firestore-review"
REVISIONS = "kr_admin_v1/internal_revisions/days"
RESTORABLE = ("venue_name", "period")
NOT_RESTORABLE = ("grade", "captured_at")


def evidence(public_document, names):
    """{venue_code: period} from approved races (one period per venue, else none) and the name table."""
    periods = {}
    for race in (public_document or {}).get("races", []):
        periods.setdefault(race.get("venue_code"), set()).add(race.get("period"))
    return {code: next(iter(found)) for code, found in periods.items()
            if len(found) == 1 and next(iter(found)) in ("day", "night", "midnight")}, names


def filled(row, periods, names):
    out = dict(row)
    if not row.get("venue_name") and names.get(row["venue_code"]):
        out["venue_name"] = names[row["venue_code"]]
    if not row.get("period") and periods.get(row["venue_code"]):
        out["period"] = periods[row["venue_code"]]
    return out


def candidates(internal_document, public_document, names):
    periods, names = evidence(public_document, names)
    report = {"races": 0, "fill": Counter(), "kept_missing": Counter(), "races_changed": []}
    for row in (internal_document or {}).get("races", []):
        report["races"] += 1
        new = filled(row, periods, names)
        for field in RESTORABLE:
            if new.get(field) != row.get(field):
                report["fill"][field] += 1
            elif not row.get(field):
                report["kept_missing"][field] += 1
        for field in NOT_RESTORABLE:
            if not row.get(field):
                report["kept_missing"][field] += 1
        if new != row:
            report["races_changed"].append(f"{row['venue_code']}/{row['race_number']}")
    return report | {"fill": dict(report["fill"]), "kept_missing": dict(report["kept_missing"])}


def apply(internal_store, archive, public_document, names, day, now):
    sys.path.insert(0, str(REVIEW))
    from publish_official import unwire
    code, prior = internal_store.get(day)
    if code != 200:
        return "read_failed"
    stored = unwire({"mapValue": {"fields": prior["fields"]}})
    periods, names = evidence(public_document, names)
    races = [filled(row, periods, names) for row in stored["races"]]
    if races == stored["races"]:
        return "unchanged"
    digest = sha256(json.dumps(stored, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()
    path = f"{REVISIONS}/{day}--{digest[:12]}"
    if archive.read(path) is None:
        archive.write(path, {"day": day, "replaced_at": now, "reason": "display_facts_fill",
                             "previous": json.loads(json.dumps(stored, default=str))}, None)
    data = {k: stored[k] for k in ("schema_version", "race_date", "publication_status")} | {
        "races": races, "race_keys": stored.get("race_keys", [])}
    internal_store.check(data)
    code, _ = internal_store.commit(day, data, prior)
    return "saved" if code == 200 else "commit_rejected"


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("candidates", "apply"))
    cli.add_argument("--day", required=True)
    args = cli.parse_args(argv)
    try:
        from daily_ops.approve import venue_names
        from daily_ops.bank_store import Store
        from daily_ops.v30_check import document
        store = Store()
        public = document(store, f"kr_analytics_daily_v1/{args.day}")
        if args.action == "candidates":
            internal = document(store, f"kr_admin_v1/internal_daily/days/{args.day}")
            print(json.dumps(candidates(internal, public, venue_names()), ensure_ascii=False))
            return 0
        sys.path.insert(0, str(REVIEW))
        from internal_store import InternalEmulator
        from production_store import production
        outcome = apply(production(InternalEmulator)(), store, public, venue_names(), args.day,
                        datetime.now(timezone.utc).isoformat())
    except Exception as error:  # noqa: BLE001  kind only
        print(json.dumps({"error": type(error).__name__}))
        return 1
    print(json.dumps({"internal_corrections": outcome}))
    return 0 if outcome in ("saved", "unchanged") else 1


if __name__ == "__main__":
    raise SystemExit(main())
