"""Collect netkeirin race cards (pre-race) or result pages for one JST day.

Writes the archive layout the replay reads: detail_raw/manifest.json, detail_raw/<internal id>.html and
collection_status.json. Nothing is printed except counts, so no source data reaches the run log.

Load on the source (利用規約 第16条(12)): one request at a time, at least REQUEST_INTERVAL seconds
apart, a bounded retry with backoff on network errors and 5xx/429 only, and no page fetched twice in a run.

  python -m collection.netkeirin_collect --date 2026-12-08 --slot day --mode entry --out raw
"""
import argparse
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import time

import requests
from bs4 import BeautifulSoup

from collection import netkeirin
from daily_ops.periods import SLOTS, classify, in_slot

REQUEST_INTERVAL = float(os.environ.get("KR_REQUEST_INTERVAL", "3"))
RETRIES = 3
HEADERS = {"User-Agent": "KR-Analytics personal research (low-rate)"}
ICON_PERIODS = {"Morning": "day", "Nighter": "night", "MidNight": "midnight"}


class Fetcher:
    def __init__(self, session=None, sleep=time.sleep, interval=REQUEST_INTERVAL):
        self.session = session or requests.Session()
        self.sleep, self.interval = sleep, interval
        self.last = None
        self.seen = set()
        self.requests = 0

    def get(self, url, params=None):
        key = (url, tuple(sorted((params or {}).items())))
        if key in self.seen:
            raise ValueError("duplicate request in one run")
        self.seen.add(key)
        for attempt in range(RETRIES):
            if self.last is not None:
                self.sleep(max(0.0, self.interval - (time.monotonic() - self.last)))
            self.last = time.monotonic()
            self.requests += 1
            try:
                response = self.session.get(url, params=params, headers=HEADERS, timeout=30)
            except requests.RequestException:
                response = None
            if response is not None and response.status_code < 500 and response.status_code != 429:
                response.raise_for_status()
                return response
            if attempt + 1 < RETRIES:
                self.sleep(5 * 3 ** attempt)  # 5 s, 15 s
        raise requests.RequestException("retries exhausted")


def venues(page):
    """{venue_code: explicit period or None} from the meeting tabs of the day."""
    found = {}
    for tab in page.select("[id^=btn_jyoname_]"):
        code = tab["id"].removeprefix("btn_jyoname_")
        if re.fullmatch(r"[0-9]{2}", code):
            icons = {c for node in tab.select(".Icon_RaceMark") for c in node.get("class", [])}
            labels = {ICON_PERIODS[c] for c in icons if c in ICON_PERIODS}
            found[code] = labels.pop() if len(labels) == 1 else None
    return found


def races(page, day, venue):
    """[(netkeirin race id, "HH:MM" or "")] of one venue."""
    listed = []
    for item in page.select("[id^=racing_color_]"):
        race_id = item["id"].removeprefix("racing_color_")
        try:
            key = netkeirin.race_key(race_id)
        except ValueError:
            continue
        if key[0] != day or key[1] != venue:
            continue
        start = re.search(r"発走\s*([0-9]{1,2}:[0-9]{2})", " ".join(item.get_text(" ").split()))
        listed.append((race_id, start[1] if start else ""))
    return sorted(set(listed))


def collect(day, slot, mode, out, fetcher=None, clock=lambda: datetime.now(timezone.utc), only=None,
            skip=(), include_started=False):
    """include_started (research only): also fetch cards of races that have started. Such a card is not
    pre-race evidence; the replay classifies it as observed_racecard and the manifest marks it."""
    fetcher = fetcher or Fetcher()
    started = clock()
    detail = out / "detail_raw"
    detail.mkdir(parents=True, exist_ok=False)
    compact_day = day.replace("-", "")
    params = {"pid": "api_race_list", "input": "UTF-8", "output": "html", "kaisai_date": compact_day}
    first = BeautifulSoup(fetcher.get(netkeirin.LIST, params | {"jyocd": ""}).content, "html.parser")
    meetings = venues(first)
    status = {"source": "netkeirin", "target_date": day, "slot": slot or "all", "mode": mode,
              "venues": len(meetings), "venue_periods": {}, "venues_outside_slot": 0,
              "races": 0, "detail_saved": 0, "detail_failed": 0, "skipped_started": 0, "list_failed": 0,
              "captured_after_start": 0, "venues_skipped": 0,
              "started_at": started.isoformat()}
    manifest = []
    for code, explicit in sorted(meetings.items()):
        if only and code not in only:
            continue
        if code in skip:
            status["venues_skipped"] += 1  # already stored: never fetched again
            continue
        try:
            page = BeautifulSoup(fetcher.get(netkeirin.LIST, params | {"jyocd": code}).content, "html.parser")
        except (requests.RequestException, ValueError):
            status["list_failed"] += 1
            continue
        listed = races(page, day, code)
        period = explicit or (classify(listed[0][1]) if listed else None)
        status["venue_periods"][code] = period
        if mode == "entry" and not in_slot(period, slot):
            status["venues_outside_slot"] += 1
            continue
        for race_id, start in listed:
            status["races"] += 1
            key = netkeirin.race_key(race_id)
            start_at = (datetime.fromisoformat(f"{day}T{start.zfill(5)}:00+09:00") if start else None)
            after_start = mode == "entry" and start_at is not None and clock() >= start_at
            if after_start and not include_started:
                status["skipped_started"] += 1  # a card fetched after the start is not pre-race evidence
                continue
            url = (netkeirin.ENTRY if mode == "entry" else netkeirin.RESULT).format(race_id)
            internal = netkeirin.internal_id(key)
            entry = {"race_id": internal, "source": url, "period": period,
                     "record_type": "racecard" if mode == "entry" else "official_result"}
            if start_at is not None:
                entry["start_at"] = start_at.isoformat()
            if after_start:
                entry["captured_after_start"] = True
                status["captured_after_start"] += 1
            try:
                response = fetcher.get(url)
                fetched = clock()
                (detail / (internal + ".html")).write_bytes(response.content)
                entry.update(fetched_at=fetched.isoformat(), status="raw_only_unverified", tables=1)
                status["detail_saved"] += 1
            except (requests.RequestException, ValueError, OSError) as error:
                entry.update(status="error", error=type(error).__name__)
                status["detail_failed"] += 1
            manifest.append(entry)
            temporary = detail / "manifest.json.tmp"
            temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(detail / "manifest.json")
    if not manifest:
        (detail / "manifest.json").write_text("[]", encoding="utf-8")
    status["requests"] = fetcher.requests
    status["finished_at"] = clock().isoformat()
    status["result"] = ("failed" if meetings and status["detail_saved"] == 0 and status["races"] else
                        "partial" if status["detail_failed"] or status["list_failed"] else "ok")
    (out / "collection_status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    return status


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--date", required=True)
    cli.add_argument("--slot", default="", choices=sorted(SLOTS))
    cli.add_argument("--mode", default="entry", choices=("entry", "result"))
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--venue", action="append", help="Limit to these venue codes (small verification runs)")
    cli.add_argument("--skip-venue", action="append", help="Venue codes already stored (not fetched again)")
    cli.add_argument("--include-started", action="store_true",
                     help="Research only: also fetch cards of started races (stored as observed, never pre-race)")
    args = cli.parse_args(argv)
    date.fromisoformat(args.date)
    status = collect(args.date, args.slot, args.mode, args.out, only=set(args.venue or []),
                     skip=set(args.skip_venue or []), include_started=args.include_started)
    # Counts only: never race names, riders or page content.
    print(json.dumps({k: status[k] for k in ("venues", "venues_outside_slot", "races", "detail_saved",
                                             "detail_failed", "skipped_started", "captured_after_start",
                                             "venues_skipped", "list_failed", "requests",
                                             "result")}))
    return 1 if status["result"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
