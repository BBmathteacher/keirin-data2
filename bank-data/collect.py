"""Collect bank dimensions and first-place results from public Kdreams pages."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import threading
import time
from unicodedata import normalize
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import requests

BASE = "https://keirin.kdreams.jp"
JST = ZoneInfo("Asia/Tokyo")
METHODS = {"逃": "escape", "捲": "makuri", "差": "sashi", "ク": "other"}
OFFICIAL_RECORD = "https://www.keirin.jp/pc/dfw/portal/guest/data/bankrecord/bankrecord.html"
CHIBA_TRACK = "https://www.city.chiba.jp/sogoseisaku/shichokoshitsu/kohokocho/dayori22/0701-12.html"
RETIRED_CODES = {"花月園": "33", "一宮": "41", "大津": "52", "甲子園": "58",
                 "西宮": "59", "観音寺": "72", "門司": "82"}
RETIRED_CODE_SOURCE = "https://newikis.com/ja/電話投票"
# Kdreams venue slugs matched to the official venue codes.
CODES = dict(zip(
    ("hakodate aomori iwakitaira yahiko maebashi toride utsunomiya omiya seibuen keiokaku "
     "tachikawa matsudo chiba kawasaki hiratsuka odawara ito shizuoka nagoya gifu ogaki "
     "toyohashi toyama matsusaka yokkaichi fukui nara mukomachi wakayama kishiwada tamano "
     "hiroshima hofu takamatsu komatsushima kochi matsuyama kokura kurume takeo sasebo beppu kumamoto").split(),
    "11 12 13 21 22 23 24 25 26 27 28 31 32 34 35 36 37 38 42 43 44 45 46 47 48 51 53 54 55 56 61 62 63 71 73 74 75 81 83 84 85 86 87".split(),
    strict=True,
))
RESULT_LINK = re.compile(rf'{BASE}/([a-z]+)/raceresult/(\d{{14}})/')
CANCELLED = re.compile(r"中止|不成立")
SESSION = threading.local()
LIMIT = threading.Lock()
NEXT_REQUEST = 0.0


def fetch(url, cache):
    global NEXT_REQUEST
    path = cache / (sha256(url.encode()).hexdigest() + ".json.gz")
    if path.exists():
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            return json.load(stream)
    if not hasattr(SESSION, "client"):
        SESSION.client = requests.Session()
    for attempt in range(3):
        with LIMIT:
            time.sleep(max(0, NEXT_REQUEST - time.monotonic()))
            NEXT_REQUEST = time.monotonic() + 0.28
        try:
            response = SESSION.client.get(url, timeout=20)
            response.raise_for_status()
            if response.url != url:
                raise ValueError(f"Unexpected redirect to {response.url}")
            record = response.content.decode("utf-8"), datetime.now(JST).isoformat(timespec="seconds")
            tmp = path.with_suffix(".tmp")
            with gzip.open(tmp, "wt", encoding="utf-8") as stream:
                json.dump(record, stream, ensure_ascii=False)
            tmp.replace(path)
            return record
        except requests.RequestException as exc:
            if exc.response is not None and exc.response.status_code in {403, 429}:
                raise
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def parse_html(html):
    return BeautifulSoup(html, "html.parser")


def calendar(day, cache, endpoint="kaisai"):
    url = f"{BASE}/{endpoint}/{day:%Y/%m/%d}/"
    html, fetched = fetch(url, cache)
    if f"{day.year}年{day.month}月{day.day}日" not in html and f"{day:%Y年%m月%d日}" not in html:
        raise ValueError(f"Unexpected calendar date: {url}")
    meetings = {}
    for slug, meeting_id in RESULT_LINK.findall(html):
        first_day = datetime.strptime(meeting_id[2:10], "%Y%m%d").date()
        if first_day + timedelta(days=int(meeting_id[10:12]) - 1) == day:
            meetings[meeting_id] = f"{BASE}/{slug}/raceresult/{meeting_id}/"
    if not meetings:
        raise ValueError(f"No meeting results found: {url}")
    return {"date": day.isoformat(), "url": url, "fetched_at": fetched, "meetings": meetings}


def race_group(label):
    label = normalize("NFKC", label)
    if "ガールズ" in label or label.startswith("L級"):
        return "girls"
    if "チャレンジ" in label:
        return "challenge"
    if label.startswith("A級"):
        return "a12"
    if label.startswith("S級"):
        return "s"
    return None


def meeting(task, cache):
    day, meeting_id, url = task
    html, fetched = fetch(url, cache)
    # Parse the meeting's own race list, excluding other meetings in the sidebar.
    page = parse_html(html)
    selected_day = page.select_one("#JS_UL_KAISAI_DATE_TAB li.active")
    if not selected_day or selected_day.get("kaisaidate") != day.replace("-", ""):
        raise ValueError(f"Unexpected result date: {url}")
    entries = page.select("ul.result_list > li")
    rows = []
    for entry in entries:
        link = entry.select_one(".header p.race > a[href]")
        match = re.search(r"/racedetail/(" + meeting_id + r"\d{2})/", link["href"]) if link else None
        if not match:
            continue
        label = link.select_one(".name").get_text(strip=True)
        winner = entry.select_one("table.order_table td span.num")
        rows.append({
            "race_id": match[1], "date": day, "bank_code": CODES[url.split("/")[3]],
            "class_label": label, "group": race_group(label),
            "listing_url": url, "listing_fetched_at": fetched,
            "result_url": link["href"].split("?")[0] + "?pageType=result",
            "cancelled": not winner and bool(CANCELLED.search(entry.get_text(" ", strip=True))),
            "listing_winner": winner.get_text(strip=True) if winner else None,
        })
    if not rows or [int(row["race_id"][-2:]) for row in rows] != list(range(1, len(rows) + 1)):
        raise ValueError(f"Missing or duplicate race entries: {url}")
    return rows


def group_from_roster(html):
    table = re.search(r'<table class="racecard_table">.*?</table>', html, re.S)
    if not table:
        return None, []
    classes = sorted({normalize("NFKC", rider.get_text(strip=True))
                      for rider in parse_html(table[0]).select("tr td.rider + td")})
    mapping = {"A1": "a12", "A2": "a12", "A3": "challenge", "S1": "s",
               "S2": "s", "SS": "s", "L1": "girls"}
    groups = {mapping.get(label) for label in classes}
    return (groups.pop() if len(groups) == 1 else None), classes


def race(row, cache):
    row = dict(row, methods=[], winner_cars=[], result_fetched_at=None)
    if row["group"] == "girls":
        return dict(row, status="girls")
    if row["cancelled"]:
        return dict(row, status="cancelled")
    try:
        html, fetched = fetch(row["result_url"], cache)
        row["result_fetched_at"] = fetched
        if row["group"] is None:
            row["group"], row["roster_classes"] = group_from_roster(html)
            if row["group"] == "girls":
                return dict(row, status="girls")
        table = re.search(r'<table class="result_table">.*?</table>', html, re.S)
        if not table:
            raise ValueError("Missing result table")
        table = parse_html(table[0])
        headings = [cell.get_text(strip=True) for cell in table.select("th")]
        finish, car, method = map(headings.index, ("着順", "車番", "決まり手"))
        winners = []
        for tr in table.select("tr"):
            cells = tr.find_all("td", recursive=False)
            if len(cells) > max(finish, car, method) and normalize(
                "NFKC", cells[finish].get_text(strip=True)
            ) in {"1", "1着"}:
                winners.append((cells[car].get_text(strip=True), cells[method].get_text(strip=True)))
        if not winners or any(value not in METHODS for _, value in winners):
            raise ValueError(f"Unrecognized first-place results: {winners!r}")
        cars = [number for number, _ in winners]
        if len(set(cars)) != len(cars):
            raise ValueError("Duplicate first-place car")
        if row["listing_winner"] not in cars:
            raise ValueError("First-place car differs from meeting results")
        return dict(row, status="ok" if row["group"] else "unknown_group",
                    winner_cars=cars, methods=[METHODS[value] for _, value in winners],
                    method_labels=[value for _, value in winners])
    except (ValueError, requests.RequestException) as exc:
        return dict(row, status="missing", error=str(exc))


def bank(task, cache):
    slug, code, name = task
    url = f"{BASE}/{slug}/"
    row = dict(bank_code=code, bank_name=name, bank_source_url=url, bank_fetched_at=None,
               circumference_m=None, effective_straight_m=None, cant_dms=None, cant_degrees=None)
    try:
        html, row["bank_fetched_at"] = fetch(url, cache)
        page = parse_html(html)
        length = page.select_one(".bank_image p.none")
        if length:
            match = re.search(r"([0-9.]+)\s*m", length.get_text(strip=True))
            if match:
                row["circumference_m"] = float(match[1])
        for tr in page.select("table.bank_table tr"):
            heading = tr.th.get_text(strip=True)
            value = tr.td.get_text(strip=True)
            if heading in {"見なし直線距離", "みなし直線距離"}:
                match = re.fullmatch(r"([0-9.]+)\s*m", value)
                if match:
                    row["effective_straight_m"] = float(match[1])
            if heading == "センター部路面傾斜":
                angle = re.findall(r"\d+", value)
                if len(angle) == 3:
                    d, m, s = map(int, angle)
                    row.update(cant_dms=value, cant_degrees=round(d + m / 60 + s / 3600, 8))
    except (ValueError, requests.RequestException) as exc:
        row["error"] = str(exc)
    return row


def official_banks(cache):
    html, fetched = fetch(OFFICIAL_RECORD, cache)
    reference = {}
    retired = []
    for tr in parse_html(html).select("table tr"):
        cells = ["".join(td.get_text().split()) for td in tr.find_all("td", recursive=False)]
        if len(cells) == 6 and cells[1].isdigit():
            name = {"伊東温泉": "伊東", "京都向日町": "向日町"}.get(cells[0], cells[0])
            reference[name.replace("*", "")] = int(cells[1])
        if len(cells) == 7 and cells[0] in RETIRED_CODES:
            name, length, *_, closed = cells
            retired.append(dict(bank_code=RETIRED_CODES[name], bank_name=name,
                                bank_status="retired", circumference_m=int(length),
                                effective_straight_m=None, cant_degrees=None,
                                retired_month=closed, bank_source_url=OFFICIAL_RECORD,
                                bank_fetched_at=fetched, code_source_url=RETIRED_CODE_SOURCE))
    if len(reference) != len(CODES) or len(retired) != len(RETIRED_CODES):
        raise ValueError("Unexpected official bank record format")
    return dict(source_url=OFFICIAL_RECORD, fetched_at=fetched, circumference_m=reference,
                retired=retired)


def chiba_track(cache):
    html, fetched = fetch(CHIBA_TRACK, cache)
    text = normalize("NFKC", parse_html(html).get_text(" ", strip=True))
    length = re.search(r"([0-9]+)メートル木製トラック", text)
    cant = re.search(r"バンクの最大傾斜は([0-9.]+)度", text)
    if not length or not cant:
        raise ValueError("Unexpected Chiba city document")
    return dict(bank_source_url=CHIBA_TRACK, bank_fetched_at=fetched,
                circumference_m=int(length[1]), cant_degrees=float(cant[1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.start <= args.end < datetime.now(JST).date():
        parser.error("Use an inclusive window ending before today in Japan")
    args.cache.mkdir(parents=True, exist_ok=True)
    official = official_banks(args.cache)
    chiba = chiba_track(args.cache)
    index_url = BASE + "/stadium/"
    html, _ = fetch(index_url, args.cache)
    names = {}
    for link in parse_html(html).select("#MAIN a[href]"):
        match = re.fullmatch(rf"{BASE}/([a-z]+)/", link["href"])
        name = link.get_text(strip=True)
        if match and match[1] in CODES and name.endswith("競輪"):
            names[match[1]] = name.removesuffix("競輪")
    if names.keys() != CODES.keys():
        raise ValueError(f"Venue list changed: {names.keys() ^ CODES.keys()}")
    days = [args.start + timedelta(days=n) for n in range((args.end - args.start).days + 1)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        banks = list(pool.map(lambda task: bank(task, args.cache),
                              [(slug, code, names[slug]) for slug, code in CODES.items()]))
        calendars = list(pool.map(lambda day: calendar(day, args.cache), days))
        result_calendars = list(pool.map(lambda day: calendar(day, args.cache, "raceresult"), days))
        for schedule, results in zip(calendars, result_calendars, strict=True):
            if schedule["meetings"] != results["meetings"]:
                raise ValueError(f"Calendar and result index disagree: {schedule['date']}")
        meetings = [(item["date"], mid, url) for item in calendars for mid, url in item["meetings"].items()]
        entries = [row for rows in pool.map(lambda task: meeting(task, args.cache), meetings) for row in rows]
        print(f"{len(banks)} banks, {len(calendars)} days, {len(meetings)} meetings, {len(entries)} races", flush=True)
        if len({row["race_id"] for row in entries}) != len(entries):
            raise ValueError("Duplicate race identifiers")
        rows = []
        for row in pool.map(lambda raw: race(raw, args.cache), entries):
            rows.append(row)
            if len(rows) % 250 == 0:
                print(f"{len(rows)}/{len(entries)} races processed", flush=True)
    payload = dict(start=args.start.isoformat(), end=args.end.isoformat(),
                   official_bank_record=official, chiba_track=chiba,
                   banks=banks, calendars=calendars, result_calendars=result_calendars, races=rows)
    args.output.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(f"Saved evidence: {args.output}", flush=True)


if __name__ == "__main__":
    main()
