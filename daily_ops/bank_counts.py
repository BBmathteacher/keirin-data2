"""Per-venue winner counts by finishing method for one JST day (input of the Ver.3.0 bank rankings).

Reads the result pages of a collector run (collection.netkeirin_collect --mode result) and counts, for
men's races only (ガールズ excluded, as in the 2026-12 evidence), every place-1 rider by the 決 column:
逃 escape, 捲 makuri, 差 sashi, any other label other. A dead heat counts each winner. Races without a
published winner (cancelled or not settled) and races whose winner method is not published are left
out of the counts and reported, never counted as 0. Output is counts only: no rider or race content.

  python -m daily_ops.bank_counts --raw-dir raw --date 2026-12-08 --out bank-counts.json
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from bs4 import BeautifulSoup

from collection import netkeirin

FORMAT = "kr_bank_counts_v1"
FIELDS = ("races", "winners", "escape", "makuri", "sashi", "other")


def count(raw_dir, day):
    raw_dir = Path(raw_dir)
    manifest = json.loads((raw_dir / "detail_raw" / "manifest.json").read_text(encoding="utf-8"))
    status_path = raw_dir / "collection_status.json"
    collection = json.loads(status_path.read_text(encoding="utf-8")) if status_path.exists() else {}
    venues, excluded = {}, Counter()
    compact_day = day.replace("-", "")
    for entry in manifest:
        if entry.get("record_type") != "official_result":
            continue
        if entry.get("status") != "raw_only_unverified":
            excluded["fetch_failed"] += 1
            continue
        internal = entry["race_id"]
        if internal[2:10] != compact_day:
            raise ValueError("result page of another day in the collector output")
        page = BeautifulSoup((raw_dir / "detail_raw" / (internal + ".html")).read_bytes(), "html.parser",
                             from_encoding="utf-8")
        girls = netkeirin.is_girls(page)
        if girls is None:
            excluded["class_unknown"] += 1
            continue
        if girls:
            excluded["girls"] += 1
            continue
        found = netkeirin.winners(page)
        if not found:
            excluded["no_winner"] += 1  # cancelled or not settled yet
            continue
        if any(method == "" for _, method in found):
            excluded["method_unpublished"] += 1
            continue
        row = venues.setdefault(internal[:2], dict.fromkeys(FIELDS, 0))
        row["races"] += 1
        for _, method in found:
            row["winners"] += 1
            row[method] += 1
    failures = {k: collection.get(k, 0) for k in ("detail_failed", "list_failed")}
    complete = (not any(failures.values()) and excluded["fetch_failed"] == 0 and excluded["class_unknown"] == 0
                and excluded["method_unpublished"] == 0 and collection.get("result") in ("ok", None))
    return {"format": FORMAT, "day": day, "venues": dict(sorted(venues.items())),
            "excluded": dict(sorted(excluded.items())), "collection": failures, "complete": complete}


def digest(document):
    return sha256(json.dumps(document, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--raw-dir", type=Path, required=True)
    cli.add_argument("--date", required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args(argv)
    document = count(args.raw_dir, args.date)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(document, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"venues": len(document["venues"]), "races": sum(v["races"] for v in document["venues"].values()),
                      "excluded": document["excluded"], "complete": document["complete"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
