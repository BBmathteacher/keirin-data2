"""Build the official results export (kr_approved_results_export_v1) from normalized result pages.

One record per race with a published result: placings and payouts of the same capture. A ticket type is
"complete" only when every listed payout of that type is a paid combination, so a missing or unreadable
payout never turns a ticket into a loss. Races without a published result are left for a later run.
"""
import argparse
import json
from pathlib import Path

ALLOWED = ("ok", "refund", "not_applicable")
FORMAT = "kr_approved_results_export_v1"


def read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def build(normalized):
    races = []
    for folder in sorted(p.parent for p in Path(normalized).rglob("official_result.json")):
        places = read(folder / "official_result.json")
        payouts = read(folder / "payout.json")
        if not places:
            continue
        first = places[0]
        statuses = {row["place_status"] for row in places}
        final = any(row["place"] == 1 for row in places)
        if not final and statuses != {"cancelled"}:
            continue  # not settled yet
        usable = [row for row in payouts if row["status"] in ALLOWED]
        kinds = {row["ticket_type"] for row in usable}
        complete = sorted(kind for kind in kinds if all(
            row["status"] == "ok" and row["combination"] for row in payouts if row["ticket_type"] == kind))
        races.append({
            "race_date": first["race_date"], "venue_code": first["venue_code"], "race_number": first["race_number"],
            "captured_at": first["captured_at"], "capture_id": first["capture_id"],
            "source_sha256": first["source_sha256"], "status": "final" if final else "cancelled",
            "official_result": places, "payout": usable if final else [],
            "complete_ticket_types": complete if final else []})
    return {"format": FORMAT, "races": races}


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--normalized", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args(argv)
    export = build(args.normalized)
    args.out.write_text(json.dumps(export, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"races": len(export["races"])}))


if __name__ == "__main__":
    main()
