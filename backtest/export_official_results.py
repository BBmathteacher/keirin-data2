"""Read-only export of stored official results for the private research store (no new account, no re-fetch).

Reads kr_analytics_results_v1/{day} with the existing kr-publisher read path (GET only) and writes one
JSON file in the research results format to a local path, for the workflow to encrypt with the research
store's one-time public key before anything leaves the runner. Prints counts only.

  python -m backtest.export_official_results --day 2026-12-10 --out official.json
"""
import argparse
import json
from pathlib import Path

from backtest.stored_v30 import get

FORMAT = "kr_research_results_v1"


def export(store, days):
    documents = {}
    for day in days:
        stored = get(store, f"kr_analytics_results_v1/{day}")
        rows = [{"race_date": day, **row} for row in (stored or {}).get("races", [])]
        documents[day] = {"format": FORMAT, "day": day, "source": "official_operation_results",
                          "collection": "kr_analytics_results_v1", "races": rows, "failed": {}}
    return documents


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--day", action="append", required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args(argv)
    from daily_ops.bank_store import Store
    try:
        documents = export(Store(), args.day)
    except Exception as error:  # noqa: BLE001  kind only
        print(json.dumps({"error": type(error).__name__}))
        return 1
    args.out.write_text(json.dumps(documents, ensure_ascii=False, default=str), encoding="utf-8")
    print(json.dumps({day: len(d["races"]) for day, d in documents.items()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
