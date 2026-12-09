"""Daily winner counts from the stored race ledger of the 2026-12 bank evidence (no source access).

scoring/seven/evidence/2026-12/race_evidence.json.gz holds every race of 2026-09-01 to 2026-11-30 with
its winners' finishing methods (6,186 men's results, 588 ガールズ, 7 cancelled, 0 missing). It is the
saved data the 2026-12 version was built from, so those days are counted from it instead of fetching
result pages again. Output has the same format as daily_ops.bank_counts (counts only) and marks the
source. Only days from 2026-10-01 are produced: September belongs to the 2026-12 version alone.

  python -m daily_ops.bank_seed --start 2026-10-01 --end 2026-11-30 --out counts
"""
import argparse
from collections import Counter
from datetime import date, timedelta
import gzip
import json
from pathlib import Path

from daily_ops.bank_counts import FIELDS, FORMAT

ROOT = Path(__file__).resolve().parents[1]
LEDGER = "scoring/seven/evidence/2026-12/race_evidence.json.gz"
FIRST = date(2026, 10, 1)
METHODS = ("escape", "makuri", "sashi", "other")


def ledger(path=ROOT / LEDGER):
    with gzip.open(path) as handle:
        return json.load(handle)


def covered(data):
    return date.fromisoformat(data["start"]), date.fromisoformat(data["end"])


def count(data, day):
    start, end = covered(data)
    if not (max(start, FIRST) <= date.fromisoformat(day) <= end):
        raise ValueError("day outside the stored ledger")
    venues, excluded = {}, Counter()
    for race in data["races"]:
        if race["date"] != day:
            continue
        if race["status"] == "girls":
            excluded["girls"] += 1
        elif race["status"] == "cancelled":
            excluded["no_winner"] += 1
        elif race["status"] != "ok" or not race["methods"] or any(m not in METHODS for m in race["methods"]):
            raise ValueError("stored ledger race without a usable result")
        else:
            row = venues.setdefault(race["bank_code"], dict.fromkeys(FIELDS, 0))
            row["races"] += 1
            for method in race["methods"]:
                row["winners"] += 1
                row[method] += 1
    if not venues:
        raise ValueError("no men's results stored for the day")
    return {"format": FORMAT, "day": day, "venues": dict(sorted(venues.items())),
            "excluded": dict(sorted(excluded.items())), "collection": {"detail_failed": 0, "list_failed": 0},
            "complete": True, "source": f"stored ledger {LEDGER} (built {data['built_at']})"}


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--start", required=True)
    cli.add_argument("--end", required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args(argv)
    data = ledger()
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    args.out.mkdir(parents=True, exist_ok=True)
    races = 0
    for n in range((end - start).days + 1):
        day = (start + timedelta(n)).isoformat()
        document = count(data, day)
        races += sum(v["races"] for v in document["venues"].values())
        (args.out / f"{day}.json").write_text(json.dumps(document, ensure_ascii=False, sort_keys=True) + "\n",
                                              encoding="utf-8")
    print(json.dumps({"days": (end - start).days + 1, "races": races}))


if __name__ == "__main__":
    main()
