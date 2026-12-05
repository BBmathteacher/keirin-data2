"""Experimental offline parser for K Dreams result tabs saved by Safari."""

import plistlib
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from collection.kdreams import TICKETS, compact, identity, normalize
from collection.replay import verify_source

NON_PLACEMENTS = {
    "落": "did_not_finish", "落車": "did_not_finish",
    "失": "disqualified", "失格": "disqualified",
    "棄": "did_not_finish", "棄権": "did_not_finish",
    "欠": "withdrawn", "欠車": "withdrawn",
}
COMBINATION = re.compile(r"[1-9](?:[-=][1-9]){1,2}")
AMOUNT = re.compile(r"([0-9][0-9,]*)円(?:\(([0-9]+)\))?")


def result_key(url):
    match = re.fullmatch(r"/[^/]+/racedetail/([0-9]+)/", urlsplit(url).path)
    if not match:
        raise ValueError("result URL lacks a race ID")
    key = tuple(identity(match[1]).values())
    if not verify_source(url, key):
        raise ValueError("source URL must identify the result tab")
    return key


def web_resource(data):
    archive = plistlib.loads(data)
    root = archive.get("WebMainResource") if isinstance(archive, dict) else None
    if not isinstance(root, dict) or root.get("WebResourceMIMEType") != "text/html":
        raise ValueError("WebArchive must contain an HTML main resource")
    html, url = root.get("WebResourceData"), root.get("WebResourceURL")
    if not isinstance(html, bytes) or not isinstance(url, str):
        raise ValueError("WebArchive main resource lacks HTML bytes or URL")
    return html, url


def result_rows(section):
    tables = [
        table for table in section.select(".result_table table")
        if "決まり手" in [compact(cell) for cell in table.select("tr:first-child th")]
    ]
    if len(tables) != 1:
        raise ValueError("expected exactly one result table")
    header, *body = tables[0].select("tr")
    columns = [compact(cell) for cell in header.find_all("th", recursive=False)]
    fields = ("着", "車番", "選手名", "決まり手")
    if any(columns.count(field) != 1 for field in fields):
        raise ValueError("unrecognized result columns")

    finishes = []
    for row in body:
        cells = row.find_all("td", recursive=False)
        if len(cells) != len(columns):
            raise ValueError("incomplete result row")
        published, car, name, technique = (compact(cells[columns.index(field)]) for field in fields)
        place = int(published) if re.fullmatch("[1-9]", published) else None
        status = "placed" if place else NON_PLACEMENTS.get(published)
        if not status or not name or not re.fullmatch("[1-9]", car):
            raise ValueError("unrecognized result row")
        finishes.append(dict(car_number=int(car), name=name, published_place=published,
                             place=place, place_status=status, technique=technique or None))
    if (len({row["car_number"] for row in finishes}) != len(finishes) or
            not any(row["place"] == 1 for row in finishes)):
        raise ValueError("duplicate result car or no published winner")
    return finishes


def payout_rows(section):
    tables = section.select(".refund_table table")
    if len(tables) != 1:
        raise ValueError("expected exactly one payout table")
    payouts, seen = [], set()
    ticket = None
    for row in tables[0].select("tr"):
        labels = row.find_all("th", recursive=False)
        values = row.find_all("td", recursive=False)
        if labels:
            if len(labels) != 1:
                raise ValueError("ambiguous ticket label")
            ticket = compact(labels[0])
        if ticket not in TICKETS or len(values) != 1:
            raise ValueError("unrecognized payout row")
        value = compact(values[0])
        published = normalize(values[0].get_text(" ", strip=True))
        combo = COMBINATION.match(value)
        rest = value[combo.end():] if combo else value
        remainder = rest.replace("(返還)", "返還")
        amount_text = remainder.replace("返還", "").strip(":")
        amount = AMOUNT.fullmatch(amount_text)
        if value in ("未発売", "発売なし"):
            status = "not_applicable"
        elif "返還" in remainder and (amount or not amount_text):
            status = "refund"
        elif combo and amount:
            status = "ok"
        else:
            raise ValueError(f"unrecognized payout for {ticket}")
        combination = combo[0] if combo else None
        line_key = (ticket, combination, status)
        if line_key in seen:
            raise ValueError("duplicate payout detail")
        seen.add(line_key)
        payouts.append(dict(ticket_type=ticket, combination=combination,
                            yen=int(amount[1].replace(",", "")) if amount else None,
                            popularity=int(amount[2]) if amount and amount[2] else None,
                            status=status, published_text=published))
    if not payouts or not any(row["status"] in ("ok", "refund") for row in payouts):
        raise ValueError("no published payout or refund")
    return payouts


def parse_html(html, url):
    key = result_key(url)
    page = BeautifulSoup(html, "html.parser", from_encoding="utf-8")
    title = compact(page.title)
    year, month, day = map(int, key[0].split("-"))
    date = re.search(r"(\d+)年(\d+)月(\d+)日", title)
    if (not date or tuple(map(int, date.groups())) != (year, month, day)
            or not re.search(rf"(?<!\d)0?{int(key[2])}R(?!\d)", title)):
        raise ValueError("result title disagrees with race date or number")
    sections = page.select("#JS_CONTENTS_RESULT")
    if len(sections) != 1:
        raise ValueError("expected exactly one result tab")
    return key, result_rows(sections[0]), payout_rows(sections[0])
