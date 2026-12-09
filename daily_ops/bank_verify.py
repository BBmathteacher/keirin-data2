"""Read-only integrity check of the stored daily bank counts (administrator-only Firestore).

Checks, printing counts only:
  - every stored document id is a valid day and appears once (no duplicate or stray documents);
  - every stored payload matches its SHA-256 (Store.read) and its own day, in kr_bank_counts_v1 format;
  - which days of the range are missing or incomplete;
  - per-venue figures are consistent (winners = escape + makuri + sashi + other, races <= winners);
  - days covered by the stored ledger equal the ledger counts exactly (daily_ops.bank_seed), and their
    October-November totals equal the ledger per venue.

  python -m daily_ops.bank_verify --start 2026-10-01 --end 2026-12-08
"""
import argparse
from datetime import date
import json
import re

from daily_ops.bank_counts import FIELDS, FORMAT
from daily_ops import bank_seed
from daily_ops.bank_store import COUNTS, Store
from scoring.v30.bank_monthly import days as day_range


def verify(store, start, end, data=None):
    wanted = day_range(date.fromisoformat(start), date.fromisoformat(end))
    names = store.names(COUNTS)
    report = {"range": [start, end], "days": len(wanted), "stored_documents": len(names),
              "duplicate_ids": len(names) - len(set(names)),
              "invalid_ids": sum(1 for n in names if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", n)),
              "missing": [], "incomplete": [], "format_errors": [], "inconsistent_days": [],
              "ledger_mismatch_days": [], "races": 0, "winners": 0, "by_month": {}}
    data = data or bank_seed.ledger()
    ledger_start, ledger_end = bank_seed.covered(data)
    for day in wanted:
        if day not in names:
            report["missing"].append(day)
            continue
        document = store.read(f"{COUNTS}/{day}")["payload"]
        if document.get("format") != FORMAT or document.get("day") != day:
            report["format_errors"].append(day)
            continue
        if not document["complete"]:
            report["incomplete"].append(day)
        for row in document["venues"].values():
            if (set(row) != set(FIELDS) or row["winners"] != sum(row[m] for m in ("escape", "makuri", "sashi", "other"))
                    or row["races"] > row["winners"] or row["races"] < 1):
                report["inconsistent_days"].append(day)
                break
        if max(ledger_start, bank_seed.FIRST) <= date.fromisoformat(day) <= ledger_end:
            if document["venues"] != bank_seed.count(data, day)["venues"]:
                report["ledger_mismatch_days"].append(day)
        races = sum(v["races"] for v in document["venues"].values())
        winners = sum(v["winners"] for v in document["venues"].values())
        month = report["by_month"].setdefault(day[:7], {"days": 0, "races": 0, "winners": 0})
        month["days"], month["races"], month["winners"] = month["days"] + 1, month["races"] + races, month["winners"] + winners
        report["races"], report["winners"] = report["races"] + races, report["winners"] + winners
    report["ok"] = not any(report[k] for k in ("duplicate_ids", "invalid_ids", "missing", "incomplete", "format_errors",
                                                "inconsistent_days", "ledger_mismatch_days"))
    return report


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--start", required=True)
    cli.add_argument("--end", required=True)
    args = cli.parse_args(argv)
    try:
        report = verify(Store(), args.start, args.end)
    except Exception as error:  # noqa: BLE001  kind only, never payload or key material
        print(json.dumps({"error": type(error).__name__}))
        return 1
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
