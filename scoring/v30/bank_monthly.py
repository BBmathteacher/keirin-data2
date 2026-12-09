"""Monthly Ver.3.0 bank version from the daily counts in the administrator-only Firestore.

The version for month M observes the three calendar months before M (for 2027-01: 2026-10-01 to
2026-12-31), like the 2026-12 version (2026-09-01 to 2026-11-30). A version is built only when every
day of the period has a complete count document; otherwise nothing is written and the latest existing
version stays in use. Rankings follow scoring/v30/banks.py (exact ratios, competition ranks, missing
venues unranked). The version is stored once (kr_admin_v1/bank_versions/v30/{M}) and never replaced.
It becomes usable for races whose pre-race cutoff is at or after its available_at.

  python -m scoring.v30.bank_monthly --month 2027-01 [--write-production]
Prints counts only.
"""
import argparse
from datetime import date, datetime, timedelta, timezone
import json
from zoneinfo import ZoneInfo

from scoring.v30.banks import METHODS, RULES, rank_methods, venue_names

TOKYO = ZoneInfo("Asia/Tokyo")


def period(month):
    year, number = map(int, month.split("-"))
    first = date(year, number, 1)
    start_month = (number - 4) % 12 + 1
    start = date(year - (1 if number <= 3 else 0), start_month, 1)
    return start, first - timedelta(days=1)


def days(start, end):
    return [(start + timedelta(n)).isoformat() for n in range((end - start).days + 1)]


def build_version(month, documents, available_at):
    """(version or None, summary). documents: {day: count document or None}."""
    start, end = period(month)
    wanted = days(start, end)
    missing = [d for d in wanted if documents.get(d) is None]
    incomplete = [d for d in wanted if documents.get(d) is not None and not documents[d]["complete"]]
    summary = {"month": month, "period_start": start.isoformat(), "period_end": end.isoformat(),
               "days": len(wanted), "missing_days": len(missing), "incomplete_days": len(incomplete)}
    if missing or incomplete:
        return None, summary | {"status": "insufficient_coverage"}
    totals = {}
    for day in wanted:
        for code, row in documents[day]["venues"].items():
            total = totals.setdefault(code, {"races": 0, "winners": 0, **dict.fromkeys(METHODS, 0), "other": 0})
            for key in total:
                total[key] += row[key]
    last = RULES["bank"]["ranges"][-1][0]
    ranked = {m: sum(1 for t in totals.values() if t["winners"]) for m in METHODS}
    if any(count > last for count in ranked.values()):
        # The point table ends at rank 39 (the 39 venues of the specification). More ranked venues need an
        # administrator decision, so no version is built and the latest existing version stays in use.
        return None, summary | {"status": "rank_table_exceeded", "ranked_venues": ranked}
    methods = rank_methods(totals, venue_names())
    version = {"version": f"{month}-men", "month": month, "group": RULES["bank"]["group"],
               "period_start": start.isoformat(), "period_end": end.isoformat(), "available_at": available_at,
               "source": "netkeirin result pages, daily counts kr_admin_v1/bank_counts/days",
               "ranges": RULES["bank"]["ranges"], "methods": methods,
               "totals": {"venues": len(totals), "races": sum(t["races"] for t in totals.values()),
                          "winners": sum(t["winners"] for t in totals.values())}}
    return version, summary | {"status": "built", "ranked_venues": {m: len(t) for m, t in methods.items()},
                               "races": version["totals"]["races"]}


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--month", help="Version month YYYY-MM (default: the current JST month)")
    cli.add_argument("--write-production", action="store_true")
    args = cli.parse_args(argv)
    now = datetime.now(timezone.utc)
    month = args.month or now.astimezone(TOKYO).strftime("%Y-%m")
    from daily_ops.bank_store import Store, get_counts, put_version
    store = Store()
    start, end = period(month)
    version, summary = build_version(month, get_counts(store, days(start, end)), now.astimezone(TOKYO).isoformat())
    if version is not None:
        summary["stored"] = put_version(store, version) if args.write_production else "dry_run"
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if summary["status"] == "built" else 2


if __name__ == "__main__":
    raise SystemExit(main())
