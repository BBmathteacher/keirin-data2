"""Cache Chariloto public meeting results or racecard indexes from a monthly inventory."""

import argparse
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
from time import monotonic, sleep

import requests

BASE = "https://www.chariloto.com"


def fetch_meetings(evidence, cache, first_day=None, *, kind="results"):
    cache.mkdir(parents=True, exist_ok=True)
    meetings = sorted({(row["date"], row["bank_code"]) for row in evidence["races"]
                       if first_day is None or row["date"] == first_day})
    with requests.Session() as session:
        for day, venue in meetings:
            path = cache / f"{day}_{venue}.json.gz"
            if path.exists():
                continue
            endpoint = f"results/{venue}/{day}" if kind == "results" else f"athletes/{day}/{venue}"
            url = f"{BASE}/keirin/{endpoint}"
            start = monotonic()
            try:
                with session.get(url, timeout=15, allow_redirects=False) as response:
                    record = dict(url=url, status=response.status_code,
                                  retrieved_at=datetime.now(timezone.utc).isoformat())
                    if response.status_code == 200:
                        record["html"] = response.content.decode("utf-8")
                    elif response.status_code in (403, 429):
                        print(json.dumps(record), flush=True)
                        return 1
                    elif response.status_code >= 500:
                        print(json.dumps(record), flush=True)
                        continue
                temporary = path.with_suffix(".tmp")
                with gzip.open(temporary, "wt", encoding="utf-8") as stream:
                    json.dump(record, stream, ensure_ascii=False)
                temporary.replace(path)
                print(day, venue, record["status"], flush=True)
            except (requests.RequestException, UnicodeError) as error:
                print(day, venue, type(error).__name__, flush=True)
            finally:
                sleep(max(0, 1 - (monotonic() - start)))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--day")
    parser.add_argument("--kind", choices=("results", "cards"), default="results")
    args = parser.parse_args()
    return fetch_meetings(json.loads(args.inventory.read_bytes()), args.cache, args.day, kind=args.kind)


if __name__ == "__main__":
    raise SystemExit(main())
