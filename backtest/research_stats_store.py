"""Save the research statistics of one month for BACK DATA (administrator-only Firestore document).

  kr_admin_v1/research_stats/months/{YYYY-MM}

Written with the existing publisher credentials through daily_ops.bank_store.Store (payload as JSON text
with its SHA-256, saved_at set by the server). Readable by the administrator only (firestore.rules); clients
never write. Research statistics are kept apart from the official collections kr_analytics_daily_v1 and
kr_analytics_results_v1, which this module never touches. Only counts are printed.

  python -m backtest.research_stats_store put --file 2026-12.json [--dry-run]
"""
import argparse
import json
import re
import sys
from pathlib import Path

from backtest.backdata_stats import FORMAT, LABEL, check
from daily_ops.bank_store import Store, packed

COLLECTION = "kr_admin_v1/research_stats/months"
LIMIT = 900_000  # bytes of payload text; Firestore allows about 1 MiB per document


def path_of(document):
    month = document.get("month", "")
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise ValueError("month must be YYYY-MM")
    return f"{COLLECTION}/{month}"


def validate(document):
    if document.get("schema_version") != FORMAT or document.get("label") != LABEL:
        raise ValueError("not a research statistics document")
    check(document)
    text, digest = packed(document)
    if len(text.encode()) > LIMIT:
        raise ValueError("statistics document too large")
    return path_of(document), digest


def put(store, document, dry_run=False):
    """saved / unchanged / replaced / dry_run. A stored month is replaced only by a document generated later
    (an older regeneration never overwrites a newer one)."""
    path, digest = validate(document)
    prior = store.read(path)
    if prior and packed(prior["payload"])[1] == digest:
        return "unchanged", path
    if prior and prior["payload"].get("generated_at", "") >= document["generated_at"]:
        raise ValueError("stored statistics are newer than or as new as this document")
    if dry_run:
        return "dry_run", path
    store.write(path, document, prior)
    stored = store.read(path)
    if stored is None or packed(stored["payload"])[1] != digest:
        raise RuntimeError("read-back after save does not match")
    return ("replaced" if prior else "saved"), path


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)
    put_cli = sub.add_parser("put")
    put_cli.add_argument("--file", type=Path, action="append", required=True)
    put_cli.add_argument("--dry-run", action="store_true")
    args = cli.parse_args(argv)
    store = Store()
    for file in args.file:
        document = json.loads(file.read_text(encoding="utf-8"))
        state, path = put(store, document, args.dry_run)
        print(json.dumps({"month": document["month"], "state": state, "rows": len(document["rows"]),
                          "sha256": packed(document)[1]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
