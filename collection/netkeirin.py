"""Extract netkeirin race data with the same output as collection.kdreams.parse.

Source policy (2026-12-07): netkeirin is used for the administrator's private, non-commercial research
only (利用規約 第14条: copies within private use; 第15条: no commercial use; 第16条(12): no burden on the
service). Pages are fetched at a low rate and never stored in public places.

Race IDs: netkeirin uses YYYYMMDD + venue (2) + race (2), for example 202612074309 (2026-12-07, 岐阜, 9R).
The archive manifest keeps the existing internal key format (venue + date + "01" + race), so every
downstream step reads the same race keys as before.
"""
from datetime import date, datetime
from decimal import Decimal
import re
import unicodedata

from collection.kdreams import LABELS, KEY, grid, set_value

HOST = "keirin.netkeiba.com"
ENTRY = "https://keirin.netkeiba.com/race/entry/?race_id={}"
RESULT = "https://keirin.netkeiba.com/race/result/?race_id={}"
LIST = "https://keirin.netkeiba.com/race/api_race_list.html"
PARSER_VERSION = "netkeirin-html/1.0.0"
COLUMNS = dict(LABELS)
COLUMNS.update({"逃げ": "escape", "まくり": "makuri", "差し": "sashi", "マーク": "mark"})
TICKETS = {"2車複": False, "2車単": True, "3連複": False, "3連単": True, "ワイド": False,
           "2枠複": False, "2枠単": True}
MEETINGS = {"FI": "F1", "FII": "F2"}
EMPTY = ("", "-", "--", "―", "–", "—", "未掲載")


def normalize(value):
    return unicodedata.normalize("NFKC", value or "").strip()


def compact(node):
    return "".join(normalize(node.get_text(" ")).split()) if node is not None else ""


def race_key(race_id):
    """netkeirin race ID -> (date, venue_code, race_number) with a two-digit race number."""
    match = re.fullmatch(r"([0-9]{8})([0-9]{2})(0[1-9]|1[0-2])", race_id or "")
    if not match:
        raise ValueError(f"invalid netkeirin race ID: {race_id}")
    day = datetime.strptime(match[1], "%Y%m%d").date()
    return str(day), match[2], match[3]


def internal_id(key):
    """The archive's internal race key (same layout the collection replay has always read)."""
    day, venue, race = key
    return venue + day.replace("-", "") + "01" + race


def netkeirin_id(key):
    day, venue, race = key
    return day.replace("-", "") + venue + race


def page_date(page):
    title = normalize(page.title.get_text()) if page.title else ""
    match = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", title)
    return date(*map(int, match.groups())) if match else None


def venue_name(page):
    title = normalize(page.title.get_text()) if page.title else ""
    match = re.match(r"(\S+?)競輪", title)
    return match[1] if match else None


def start_time(page):
    """Scheduled start "HH:MM" from the race information line, else ""."""
    match = re.search(r"発走\s*([0-9]{1,2}:[0-9]{2})", normalize(compact_text(page.select_one(".RaceList_Item02"))))
    return match[1] if match else ""


def compact_text(node):
    return " ".join(node.get_text(" ").split()) if node is not None else ""


def lines(page):
    """Line forecast (並び予想) as {car: "group:slot"} like the K Dreams parser."""
    positions = {}
    box = page.select_one(".DeployYosoIn")
    group, slot = 1, 0
    for item in box.select(".Shaban_InBox") if box else []:
        if item.select_one(".WakuSeparat"):
            if slot:
                group, slot = group + 1, 0
            continue
        number = compact(item.select_one(".Shaban_Num"))
        if re.fullmatch("[1-9]", number):
            slot += 1
            positions[number] = "" if number in positions else f"{group}:{slot}"
    return positions


def line_groups(page):
    groups = {}
    for car, place in lines(page).items():
        if place:
            group, slot = map(int, place.split(":"))
            groups.setdefault(group, []).append((slot, int(car)))
    return [[car for _, car in sorted(groups[g])] for g in sorted(groups)]


def comments(page):
    """Rider comments by car number from the racecard."""
    found = {}
    table = page.select_one("#RaceCard_Table_Static")
    for tr in table.select("tr.PlayerList") if table else []:
        cells = tr.find_all("td", recursive=False)
        car = compact(cells[1]) if len(cells) > 1 else ""
        note = tr.select_one("td.RaceCardCell01__comment")
        if re.fullmatch("[1-9]", car) and note is not None:
            found[int(car)] = normalize(note.get_text(" "))
    return found


def facts(page):
    """meeting (F1/F2/G3/...), race type label (for example A級準決勝) and the line forecast text."""
    badge = compact(page.select_one(".Icon_GradeType"))
    meeting = MEETINGS.get(badge, badge) or None
    race_type = compact(page.select_one(".Race_Name")) or None
    box = page.select_one(".DeployYosoIn")
    return meeting, race_type, normalize(box.get_text(" ")) if box else ""


def player(cell):
    """name, prefecture, age, term, grade from the rider cell."""
    head = cell.select_one("dt.PlayerName") if cell else None
    # The kanji name is the first text of the name cell (icons and the favourite label follow it).
    name = "".join(normalize(next((t for t in head.find_all(string=True, recursive=False) if t.strip()), "")).split()) if head else ""
    origin = normalize(compact_text(cell.select_one("dd.PlayerFrom"))) if cell else ""
    klass = normalize(compact_text(cell.select_one("dd.PlayerClass"))) if cell else ""
    where = re.fullmatch(r"(\S+)\s+([0-9]+)歳", origin)
    term = re.fullmatch(r"([0-9]+)期\s+([ASL][123S]|SS)", klass)
    return {"name": name, "prefecture": where[1] if where else "", "age": where[2] if where else "",
            "term": term[1] if term else "", "grade": term[2] if term else "",
            "_origin_invalid": bool(origin and not where), "_class_invalid": bool(klass and not term)}


def riders(page, issues):
    table = page.select_one("#RaceCard_Table_Static")
    if table is None:
        raise ValueError("missing racecard table")
    columns, records, positions = {}, [], lines(page)
    for tr, cells in grid(table):
        if tr.find("th", recursive=False):
            for index, cell in cells.items():
                label = compact(cell)
                if label in COLUMNS:
                    columns[COLUMNS[label]] = index
            continue
        car = compact(cells.get(1))
        if not re.fullmatch("[1-9]", car) or any(row["car"] == car for row in records):
            issues.append(f"invalid or duplicate car number: {car!r}")
            continue
        text = compact(tr)
        row = {"car": car, "withdrawn": "欠車" in text or "取消" in text}
        for field, column in columns.items():
            if field == "grade":
                continue
            cell = cells.get(column)
            hidden = cell.find("span", style=re.compile("display:\\s*none")) if cell else None
            if hidden is not None:
                hidden.extract()
            value = compact(cell).removesuffix("%")
            if value in EMPTY:
                value = ""
            pattern = (r"[0-9]+(?:\.[0-9]+)?" if field in ("score", "win", "top2", "top3") else r"[0-9]+")
            invalid = cell is None or bool(value and not re.fullmatch(pattern, value))
            set_value(row, field, "" if invalid else value, invalid=invalid)
        info = player(tr.select_one("td.Player_Info"))
        set_value(row, "name", info["name"])
        set_value(row, "grade", info["grade"], invalid=info["_class_invalid"])
        set_value(row, "term", info["term"], invalid=info["_class_invalid"])
        for field in ("prefecture", "age"):
            set_value(row, field, info[field], invalid=info["_origin_invalid"])
        for field in LABELS.values():
            if field not in row:
                set_value(row, field, "")
        set_value(row, "line", positions.get(car, ""), invalid=car in positions and not positions[car])
        if not row["line"] and row["grade"] == "L1" and car not in positions:
            row["line_status"] = "not_applicable"
        records.append(row)
    if not records or "score" not in columns:
        raise ValueError("empty racecard")
    # 得点順位 is not published by netkeirin: derived from the competition score (approved 2026-12-07).
    if not issues and all(row["score"] for row in records):
        scores = [Decimal(row["score"]) for row in records]
        for row, score in zip(records, scores):
            if row["score_rank_status"] == "not_published":
                set_value(row, "score_rank", str(1 + sum(other > score for other in scores)))
                row["score_rank_status"] = "derived"
    return records


# Labels the results document accepts (publish_results.py): 逃 escape, 捲 makuri, 差 sashi, マ mark.
TECHNIQUES = ("逃", "捲", "差", "マ")


def results(page, issues):
    finishes = []
    table = page.select_one("#All_Result_Table")
    if table is None:
        return finishes
    indexes = {}
    for tr, cells in grid(table):
        if tr.find("th", recursive=False):
            indexes = {compact(cell): index for index, cell in cells.items()}
        elif "車番" in indexes and "着" in indexes:
            car = compact(cells.get(indexes["車番"]))
            place = compact(cells.get(indexes["着"])).removesuffix("着")
            if re.fullmatch("[1-9]", car) and place:
                if any(row["car"] == car for row in finishes):
                    issues.append(f"duplicate result car: {car}")
                    continue
                row = {"car": car, "place": place}
                if "決" in indexes:
                    # 決まり手 as published (netkeirin fills it for 1着 and 2着). Only the known labels
                    # are stored; a blank cell or another label (e.g. ク, meaning not confirmed) is left
                    # empty, never mapped to a guess. The page itself still parses normally.
                    label = compact(cells.get(indexes["決"]))
                    if label in TECHNIQUES:
                        row["technique"] = label
                finishes.append(row)
    return finishes


def refunds(page):
    """Payouts in the K Dreams record layout: ordered tickets "a-b", unordered "a=b"."""
    payouts = []
    table = page.select_one(".Payout_Detail_Table")
    if table is None:
        return payouts
    ticket = None
    for tr in table.find_all("tr"):
        head = tr.find("th")
        if head is not None:
            ticket = compact(head)
        if ticket not in TICKETS:
            continue
        combo = compact(tr.select_one("td.Result"))
        amount = compact(tr.select_one("td.Payout"))
        ninki = compact(tr.select_one("td.Ninki"))
        digits = re.findall("[1-9]", combo)
        joined = ("-" if TICKETS[ticket] else "=").join(digits) if re.fullmatch(r"[1-9](?:[-=>→][1-9])+", combo) else combo
        match = re.fullmatch(r"([0-9][0-9,]*)円", amount)
        popular = re.fullmatch(r"([0-9]+)人気", ninki)
        is_refund = "返還" in combo + amount
        status = ("refund" if is_refund else "ok" if match and digits else
                  "not_applicable" if combo in ("未発売", "発売なし") else
                  "not_published" if not (combo or amount) else "failed")
        payouts.append(dict(ticket=ticket, combination=joined, status=status, published_text=amount,
                            yen=match[1].replace(",", "") if match else "",
                            popularity=popular[1] if popular else ""))
    return payouts


def parse(page, key, source, captured_at):
    """Same contract as collection.kdreams.parse."""
    metadata = dict(zip(KEY, key))
    metadata.update(source_url=source, captured_at=captured_at.isoformat() if captured_at else None, start_at="")
    if page_date(page) != date.fromisoformat(key[0]):
        raise ValueError("missing or mismatched race date")
    start = start_time(page)
    if start:
        metadata["start_at"] = datetime.fromisoformat(f"{key[0]}T{start.zfill(5)}:00+09:00").isoformat()
    problems = {}
    result_issues = []
    finishes = results(page, result_issues)
    if result_issues:
        problems["result_rows"] = result_issues
    listed = refunds(page)
    payouts = listed if (any(r["place"].isdecimal() for r in finishes)
                         or any(r["status"] in ("ok", "refund") for r in listed)) else []
    cards = []
    if page.select_one("#RaceCard_Table_Static") is not None:
        try:
            rider_issues = []
            cards = riders(page, rider_issues)
            if rider_issues:
                problems["racecard_rows"] = rider_issues
        except ValueError as exc:
            problems["racecard"] = str(exc)
    has_result = page.select_one("#All_Result_Table, .Payout_Detail_Table") is not None
    verified = bool(metadata["start_at"] and captured_at and captured_at < datetime.fromisoformat(metadata["start_at"])
                    and not finishes and not has_result)
    return metadata, cards, finishes, payouts, verified, problems


# Finishing method of the winner (決 column of the result table), for the bank statistics.
METHOD_LABELS = {"逃": "escape", "捲": "makuri", "差": "sashi"}


def winners(page):
    """[(car, method)] of the place-1 rows ("other" for any other published label, "" if unpublished)."""
    table = page.select_one("#All_Result_Table")
    if table is None:
        return []
    indexes, found = {}, []
    for tr, cells in grid(table):
        if tr.find("th", recursive=False):
            indexes = {compact(cell): index for index, cell in cells.items()}
        elif {"着", "車番", "決"} <= set(indexes):
            if compact(cells.get(indexes["着"])).removesuffix("着") == "1":
                label = compact(cells.get(indexes["決"]))
                found.append((compact(cells.get(indexes["車番"])), METHOD_LABELS.get(label, "other" if label else "")))
    return found


def is_girls(page):
    """True for a ガールズ (L級) race, False for a men's race, None when the race name is missing."""
    name = compact(page.select_one(".Race_Name"))
    if not name:
        return None
    return "ガールズ" in name or name.startswith("L級")
