"""Cache public netkeirin racecards for a permitted private research run."""

import argparse
import csv
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
from time import monotonic, sleep

import requests

from collection.historical_cards import card_id


def fetch(ledger, cache, day=None, *, interval=1):
    cache.mkdir(parents=True, exist_ok=True)
    with ledger.open(encoding="utf-8-sig") as stream:
        races = sorted(csv.DictReader(stream), key=lambda row: (
            not bool(row["requested_model_scope"]), row["race_date"], row["venue_code"], int(row["race_number"])))
    with requests.Session() as client:
        for race in races:
            if race["cancelled"] == "True" or (day and race["race_date"] != day):
                continue
            ident = card_id(race)
            path = cache / f"{ident}.gz"
            if path.is_file():
                continue
            url = f"https://keirin.netkeiba.com/race/entry/?race_id={ident}"
            started = monotonic()
            try:
                with client.get(url, timeout=12, allow_redirects=False) as response:
                    print(ident, response.status_code, flush=True)
                    if response.status_code in (403, 429):
                        return 3
                    if response.status_code != 200:
                        continue
                    record = dict(url=url, at=datetime.now(timezone.utc).isoformat(),
                                  html=response.content.decode("utf-8"))
                temporary = path.with_suffix(".tmp")
                with gzip.open(temporary, "wt", encoding="utf-8") as stream:
                    json.dump(record, stream, ensure_ascii=False)
                temporary.replace(path)
            except (requests.RequestException, UnicodeError) as exc:
                print(ident, type(exc).__name__, flush=True)
            finally:
                sleep(max(0, interval - (monotonic() - started)))
    return 0


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("ledger", type=Path)
    cli.add_argument("cache", type=Path)
    cli.add_argument("--day")
    cli.add_argument("--interval", type=float, default=1)
    args = cli.parse_args()
    if not 0.5 <= args.interval <= 60:
        cli.error("--interval must be between 0.5 and 60 seconds")
    return fetch(args.ledger, args.cache, args.day, interval=args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
