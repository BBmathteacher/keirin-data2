"""Read one stored day (approved, internal, source detail, results) for the screen audit (kp-analytics/screen_audit.mjs).

The documents are written to a local file on the runner only, in the shape the site's Firestore SDK
returns (timestamps as ISO text), and removed by the workflow afterwards. Nothing is printed but counts.

  python -m daily_ops.screen_dump --day 2026-12-09 --out screen-day.json
"""
import argparse
import json
from pathlib import Path

from daily_ops.bank_store import Store
from daily_ops.v30_check import document


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--day", required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args(argv)
    try:
        store = Store()
        data = {"day": args.day, **{name: document(store, f"{path}/{args.day}") for name, path in (
            ("public", "kr_analytics_daily_v1"), ("internal", "kr_admin_v1/internal_daily/days"),
            ("source_detail", "kr_admin_v1/source_detail/days"), ("results", "kr_analytics_results_v1"))}}
    except Exception as error:  # noqa: BLE001  kind only
        print(json.dumps({"error": type(error).__name__}))
        return 1
    args.out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({name: len((data[name] or {}).get("races", [])) for name in ("public", "internal", "source_detail",
                                                                                 "results")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
