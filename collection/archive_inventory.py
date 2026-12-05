"""Audit meeting listings from existing K Dreams Connection test ZIPs."""

import argparse
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
from time import perf_counter
from urllib.parse import urljoin, urlsplit
from zipfile import BadZipFile, ZipFile

from bs4 import BeautifulSoup

from collection.kdreams import identity

SOURCE = "https://keirin.kdreams.jp/kaisai/"
CARD_PATH = re.compile(r"/[^/]+/racecard/([0-9]{12})00/")


def meeting_links(html, start, end):
    page = BeautifulSoup(html, "html.parser", from_encoding="utf-8")
    meetings = set()
    for anchor in page.find_all("a", href=True):
        url = urlsplit(urljoin(SOURCE, anchor["href"]))
        match = CARD_PATH.fullmatch(url.path)
        if url.scheme != "https" or url.netloc != "keirin.kdreams.jp" or not match:
            continue
        try:
            key = identity(match[1] + "01")
        except ValueError:
            continue
        day = date.fromisoformat(key["date"])
        if start <= day <= end:
            meetings.add((day.isoformat(), key["venue_code"], f"https://{url.netloc}{url.path}"))
    return meetings


def inventory(paths, start, end):
    if start > end:
        raise ValueError("start must be on or before end")
    began = perf_counter()
    archives, meetings, listings = [], set(), {}
    for path in paths:
        item = {"archive": path.name}
        try:
            item["zip_bytes"] = path.stat().st_size
            with ZipFile(path) as archive:
                names = archive.namelist()
                item["detail_html_members"] = sum(
                    bool(re.fullmatch(r"(?:raw/)?detail_raw/[0-9]+\.html", name)) for name in names
                )
                if names.count("response.html") != 1:
                    raise ValueError("expected exactly one response.html listing")
                html = archive.read("response.html")
            digest = sha256(html).hexdigest()
            item["listing_sha256"] = digest
            item["listing_bytes"] = len(html)
            if digest not in listings:
                listings[digest] = meeting_links(html, start, end)
            seen = listings[digest]
            item["meeting_day_links"] = len(seen)
            meetings.update(seen)
        except (BadZipFile, OSError, ValueError) as exc:
            item["error"] = str(exc)
        archives.append(item)

    observed_days = {day for day, _, _ in meetings}
    dates = (start + timedelta(days=offset) for offset in range((end - start).days + 1))
    return {
        "listing_source_url": SOURCE,
        "archives": archives,
        "input_zip_bytes": sum(item.get("zip_bytes", 0) for item in archives),
        "listings_with_distinct_sha256": len(listings),
        "meeting_day_links_observed": [
            {"race_date": day, "venue_code": venue, "racecard_url": url}
            for day, venue, url in sorted(meetings)
        ],
        "meeting_days_observed": len({(day, venue) for day, venue, _ in meetings}),
        "days_without_listing_links_in_inputs": [
            day.isoformat() for day in dates if day.isoformat() not in observed_days
        ],
        "national_target_races": None,
        "elapsed_seconds": round(perf_counter() - began, 6),
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--start", type=date.fromisoformat, required=True)
    cli.add_argument("--end", type=date.fromisoformat, required=True)
    cli.add_argument("archives", nargs="+", type=Path)
    args = cli.parse_args()
    if args.start > args.end:
        cli.error("--start must be on or before --end")
    report = inventory(args.archives, args.start, args.end)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(any("error" in item for item in report["archives"]))


if __name__ == "__main__":
    raise SystemExit(main())
