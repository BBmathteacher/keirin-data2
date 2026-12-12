"""Correction candidates for stored official results: 決まり手 (winning technique) only.

Results saved before 2026-12-11 carry no 決まり手 (the collector did not read the 決 column yet). A
re-read of the same official result page can fill it, but only when everything else agrees exactly:
same race, same status, same finishing order and accident codes, same payouts and settlement coverage.
Any other difference is reported and never corrected here.

  candidates  read-only: the stored results document vs a fresh results export (daily_ops.results_export);
           prints counts and race numbers by class only (no riders, places or amounts)
  apply    production write, after the administrator's approval: fills the 決まり手 of the races that
           differ by it only. The stored document is first copied unchanged to
           kr_admin_v1/result_revisions/days/{day}--{sha12} (server only; clients cannot read it), then
           the results document is replaced conditionally on its stored version.

  python -m daily_ops.result_corrections candidates --day 2026-12-09 --export results-export.json [--venue 45]
  python -m daily_ops.result_corrections apply   --day 2026-12-09 --export results-export.json --venue 45
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

REVIEW = Path(__file__).resolve().parents[1] / "kp-analytics" / "firestore-review"
REVISIONS = "kr_admin_v1/result_revisions/days"
CHECKED = ("status", "places", "payouts", "complete_ticket_types")


def without_technique(row):
    return {**{k: row.get(k) for k in CHECKED},
            "places": sorted(({k: v for k, v in place.items() if k != "technique"} for place in row.get("places", [])),
                             key=lambda place: place["car_number"])}


def classify(stored, fresh):
    """identical / technique_only / other_difference / not_in_fresh."""
    if fresh is None:
        return "not_in_fresh"
    if without_technique(stored) != without_technique(fresh):
        return "other_difference"
    before = {p["car_number"]: p.get("technique") for p in stored["places"]}
    after = {p["car_number"]: p.get("technique") for p in fresh["places"]}
    if before == after:
        return "identical"
    # Only a missing label may be filled; a stored label is never changed.
    if all(before[car] is None or before[car] == after[car] for car in before):
        return "technique_only"
    return "other_difference"


def fresh_rows(export, day, venue=None):
    sys.path.insert(0, str(REVIEW))
    from publish_results import project
    rows = {}
    for record in export["races"]:
        found_day, row = project(record, datetime.now(timezone.utc))
        if found_day == day and (venue is None or row["venue_code"] == venue):
            rows[(row["venue_code"], row["race_number"])] = row
    return rows


def compare(stored_document, fresh, venue=None):
    races = [r for r in (stored_document or {}).get("races", []) if venue is None or r["venue_code"] == venue]
    classes = {(r["venue_code"], r["race_number"]): classify(r, fresh.get((r["venue_code"], r["race_number"])))
               for r in races}
    filled = Counter(p.get("technique") for key, kind in classes.items() if kind == "technique_only"
                     for p in fresh[key]["places"] if p.get("technique"))
    return {"stored_races": len(races), "fresh_races": len(fresh),
            "classes": dict(sorted(Counter(classes.values()).items())),
            "races_by_class": {kind: sorted(f"{v}/{n}" for (v, n), k in classes.items() if k == kind)
                               for kind in sorted(set(classes.values()))},
            "labels_to_fill": dict(sorted(filled.items())),
            "places_without_label_after": sum(1 for key, kind in classes.items() if kind == "technique_only"
                                              for p in fresh[key]["places"] if not p.get("technique"))}


def corrected(stored_document, fresh, venue=None):
    """The stored document with the 決まり手 of technique-only races filled; every other field unchanged."""
    races = []
    for row in stored_document["races"]:
        key = (row["venue_code"], row["race_number"])
        if (venue is None or row["venue_code"] == venue) and classify(row, fresh.get(key)) == "technique_only":
            labels = {p["car_number"]: p.get("technique") for p in fresh[key]["places"]}
            row = {**row, "places": [{**p, "technique": p.get("technique") or labels.get(p["car_number"])}
                                     for p in row["places"]]}
        races.append(row)
    return {**stored_document, "races": races}


def apply(results_store, archive, day, fresh, venue, now):
    """saved / unchanged / read_failed / commit_rejected. The archive copy is written before the change."""
    sys.path.insert(0, str(REVIEW))
    from publish_official import unwire
    code, prior = results_store.get(day)
    if code != 200:
        return "read_failed"
    stored = unwire({"mapValue": {"fields": prior["fields"]}})
    if any(kind == "other_difference" for kind in compare(stored, fresh, venue)["classes"]):
        return "refused_other_difference"
    document = corrected(stored, fresh, venue)
    # The results store keys races as {venue_code, race_number} maps (publish_official.key).
    keys = [{"venue_code": r["venue_code"], "race_number": r["race_number"]} for r in document["races"]]
    if document == stored and stored.get("race_keys") == keys:
        return "unchanged"
    digest = sha256(json.dumps(stored, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()
    path = f"{REVISIONS}/{day}--{digest[:12]}"
    if archive.read(path) is None:
        reason = "winning_technique_fill" if document["races"] != stored["races"] else "race_keys_format"
        archive.write(path, {"day": day, "replaced_at": now, "reason": reason,
                             "previous": json.loads(json.dumps(stored, default=str))}, None)
    data = {k: document[k] for k in ("schema_version", "race_date", "publication_status", "races")}
    data["race_keys"] = keys
    code, _ = results_store.commit(day, data, prior)
    return "saved" if code == 200 else "commit_rejected"


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("candidates", "apply"))
    cli.add_argument("--day", required=True)
    cli.add_argument("--export", type=Path, required=True)
    cli.add_argument("--venue")
    args = cli.parse_args(argv)
    try:
        fresh = fresh_rows(json.loads(args.export.read_text(encoding="utf-8")), args.day, args.venue)
        from daily_ops.bank_store import Store
        from daily_ops.v30_check import document
        store = Store()
        if args.action == "candidates":
            print(json.dumps(compare(document(store, f"kr_analytics_results_v1/{args.day}"), fresh, args.venue),
                             ensure_ascii=False))
            return 0
        sys.path.insert(0, str(REVIEW))
        from production_store import production
        from publish_results import ResultStore
        outcome = apply(production(ResultStore)(), store, args.day, fresh, args.venue,
                        datetime.now(timezone.utc).isoformat())
    except Exception as error:  # noqa: BLE001  kind only
        print(json.dumps({"error": type(error).__name__}))
        return 1
    print(json.dumps({"result_corrections": outcome}))
    return 0 if outcome in ("saved", "unchanged") else 1


if __name__ == "__main__":
    raise SystemExit(main())
