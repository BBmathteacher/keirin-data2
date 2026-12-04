"""Extract K Dreams race data independently of scoring and analysis."""
from datetime import date, datetime, timedelta
from decimal import Decimal
import re
import unicodedata

KEY = ("date", "venue_code", "race_number")
LABELS = dict(zip(
    "級班 競走得点 得点順位 S H B 逃 捲 差 マ 1着 2着 3着 着外 勝率 2連対率 3連対率".split(),
    "grade score score_rank S H B escape makuri sashi mark first second third other win top2 top3".split(),
))
LABELS.update({"連対率": "top2", "マーク": "mark", "競走得点順位": "score_rank"})
FIELDS = ("name", "prefecture", "age", "term", *dict.fromkeys(LABELS.values()), "line")
TICKETS = ("2枠複", "2枠単", "2車複", "2車単", "3連複", "3連単", "ワイド")


def normalize(value):
    return unicodedata.normalize("NFKC", value).strip()


def compact(node):
    return "".join(normalize(node.get_text()).split()) if node else ""


def identity(race_id):
    match = re.fullmatch(r"([0-9]{2})([0-9]{8})([0-9]{2})(?:00)?(0[1-9]|1[0-2])", race_id)
    if not match:
        raise ValueError(f"invalid race ID: {race_id}")
    venue, first, day, race = match.groups()
    if day == "00":
        raise ValueError(f"invalid meeting day: {race_id}")
    first_date = datetime.strptime(first, "%Y%m%d").date()
    return dict(zip(KEY, (str(first_date + timedelta(days=int(day) - 1)), venue, race)))


def grid(table):
    """Expand HTML table spans while preserving cell identities."""
    active = {}
    for row in table.select(":scope > tr, :scope > :is(thead, tbody, tfoot) > tr"):
        cells = {column: cell for column, (cell, _) in active.items()}
        active = {column: (cell, remaining - 1)
                  for column, (cell, remaining) in active.items() if remaining > 1}
        column = 0
        for cell in row.find_all(["th", "td"], recursive=False):
            width = int(cell.get("colspan", 1))
            height = int(cell.get("rowspan", 1))
            if not 1 <= width <= 100 or not 1 <= height <= 100:
                raise ValueError("invalid table span")
            while column in cells:
                column += 1
            for position in range(column, column + width):
                if position in cells:
                    raise ValueError("overlapping table spans")
                cells[position] = cell
                if height > 1:
                    active[position] = cell, height - 1
            column += width
        yield row, cells


def lines(page):
    positions = {}
    group, slot = 1, 0
    for marker in page.select(".racecard_footer-contents .line_position > .icon_p"):
        if "space" in marker.get("class", ()):
            if slot:
                group, slot = group + 1, 0
            continue
        car = marker.find("span", class_=re.compile(r"^p00[1-9]$"))
        if car and re.fullmatch("[1-9]", compact(car)):
            slot += 1
            number = compact(car)
            positions[number] = "" if number in positions else f"{group}:{slot}"
    return positions


def set_value(row, field, value, *, invalid=False):
    row[field] = value
    row[field + "_status"] = "failed" if invalid else "ok" if value != "" else "not_published"


def riders(page, issues):
    table = page.select_one("table.racecard_table:not(.none)")
    if table is None:
        raise ValueError("missing racecard table")
    columns, records = {}, []
    expected_width = 0
    positions = lines(page)
    for tr, cells in grid(table):
        if tr.find("th", recursive=False):
            expected_width = max(expected_width, len(cells))
            for index, cell in cells.items():
                label = compact(cell)
                if label in LABELS:
                    columns[LABELS[label]] = index
            continue
        car_cell = tr.select_one("td.num")
        if car_cell is None:
            if any(re.fullmatch(r"n[1-9]", name) for name in tr.get("class", ())):
                issues.append("rider row missing car number")
            continue
        car = compact(car_cell)
        if not re.fullmatch("[1-9]", car) or any(row["car"] == car for row in records):
            issues.append(f"invalid or duplicate car number: {car!r}")
            continue
        row = {"car": car, "withdrawn": "欠車" in compact(tr.select_one("td.rider"))}
        aligned = len(cells) == expected_width
        if not aligned:
            issues.append(f"car {car}: unexpected rider row width")
        for field, column in columns.items():
            cell = cells.get(column)
            value = compact(cell).removesuffix("%")
            if value in ("", "-", "--", "―", "–", "—", "未掲載"):
                value = ""
            pattern = (r"[ASL][123S]|SS" if field == "grade" else
                       r"[0-9]+(?:\.[0-9]+)?" if field in ("score", "win", "top2", "top3")
                       else r"[0-9]+")
            invalid = not aligned or cell is None or bool(value and not re.fullmatch(pattern, value))
            set_value(row, field, "" if invalid else value, invalid=invalid)
        for field in LABELS.values():
            if field not in row:
                set_value(row, field, "")
        person = tr.select_one("td.rider")
        home_node = person.select_one(".home") if person else None
        name_parts = [str(part).strip() for part in person.find_all(string=True)
                      if (home_node is None or home_node not in part.parents)
                      and str(part).strip()] if person else []
        name = re.sub(r"\s*\(欠車\)$", "", normalize(" ".join(name_parts)))
        set_value(row, "name", name)
        home = normalize(home_node.get_text(strip=True)) if home_node else ""
        detail = re.fullmatch(r"(.+?)/([0-9]+)/([0-9]+)期?(?:\(欠車\))?", home)
        for field, index in (("prefecture", 1), ("age", 2), ("term", 3)):
            set_value(row, field, detail[index].strip() if detail else "", invalid=bool(home and not detail))
        set_value(row, "line", positions.get(car, ""), invalid=car in positions and not positions[car])
        if not row["line"] and row["grade"] == "L1" and car not in positions:
            row["line_status"] = "not_applicable"
        records.append(row)
    if not records or not columns:
        raise ValueError("empty racecard")
    # Competition ranking is exact when every rider has a published score.
    if not issues and all(row["score"] for row in records):
        scores = [Decimal(row["score"]) for row in records]
        for row, score in zip(records, scores):
            if row["score_rank_status"] == "not_published":
                set_value(row, "score_rank", str(1 + sum(other > score for other in scores)))
                row["score_rank_status"] = "derived"
    return records


def results(page, issues):
    finishes = []
    table = page.select_one("table.result_table")
    if table is None:
        return finishes
    indexes = {}
    for tr, cells in grid(table):
        if tr.find("th", recursive=False):
            indexes = {compact(cell): index for index, cell in cells.items()}
        elif "車番" in indexes and "着順" in indexes:
            car = compact(cells.get(indexes["車番"]))
            place = compact(cells.get(indexes["着順"]))
            if re.fullmatch("[1-9]", car) and place:
                if any(row["car"] == car for row in finishes):
                    issues.append(f"duplicate result car: {car}")
                    continue
                finishes.append({"car": car, "place": place})
    return finishes


def refunds(page):
    payouts = []
    refund = page.select_one("table.refund_table")
    if refund is None:
        return payouts
    labels = {"2枠連": "2枠", "2車連": "2車", "3連勝": "3連"}
    for _, cells in grid(refund):
        for col, cell in cells.items():
            label = compact(cell)
            if cell.name != "th" or label not in (*labels, "ワイド"):
                continue
            suffix = compact(cells.get(col + 1))
            ticket = label if label == "ワイド" else labels[label] + suffix
            if ticket not in TICKETS or any(row["ticket"] == ticket for row in payouts):
                continue
            amount_cell = cells.get(col + (1 if label == "ワイド" else 2))
            details = amount_cell.select("dl") if amount_cell else []
            if not details:
                payouts.append({"ticket": ticket, "status": "failed"})
            for detail in details:
                combination = compact(detail.find("dt"))
                amount = compact(detail.find("dd"))
                match = re.fullmatch(r"([0-9][0-9,]*)円(?:\(([0-9]+)\))?", amount)
                is_refund = any("返還" in text for text in (combination, amount))
                status = ("refund" if is_refund else "ok" if match else "not_applicable" if combination in ("未発売", "発売なし")
                          else "not_published" if not (combination or amount) else "failed")
                if is_refund and not match:
                    match = re.fullmatch(r"(?:返還[:：]?)?([0-9][0-9,]*)円(?:\(([0-9]+)\))?(?:返還)?", amount)
                payouts.append(dict(ticket=ticket, combination=combination, status=status,
                                    published_text=amount,
                                    yen=match[1].replace(",", "") if match else "",
                                    popularity=(match[2] or "") if match else ""))
    return payouts


def parse(page, key, source, captured_at):
    metadata = dict(zip(KEY, key))
    metadata.update(source_url=source, captured_at=captured_at.isoformat() if captured_at else None, start_at="")
    heading = compact(page.select_one(".kaisai-detail_contents-header"))
    expected = date.fromisoformat(key[0])
    observed = re.search(r"(\d+)年(\d+)月(\d+)日", heading)
    if not observed or date(*map(int, observed.groups())) != expected:
        raise ValueError("missing or mismatched race date")
    start = compact(page.select_one(".racecard_header .time dt.start + dd"))
    if re.fullmatch(r"[0-9]{1,2}:[0-9]{2}", start):
        metadata["start_at"] = datetime.fromisoformat(f"{key[0]}T{start.zfill(5)}:00+09:00").isoformat()
    problems = {}
    try:
        result_issues = []
        finishes = results(page, result_issues)
        if result_issues:
            problems["result_rows"] = result_issues
    except ValueError as exc:
        finishes = []
        problems["results"] = str(exc)
    payouts = []
    try:
        listed = refunds(page)
        if (any(row["place"].isdecimal() for row in finishes) or
                any(row["status"] in ("ok", "refund") for row in listed)):
            payouts = listed
    except ValueError as exc:
        problems["payout"] = str(exc)
    try:
        rider_issues = []
        cards = riders(page, rider_issues)
        if rider_issues:
            problems["racecard_rows"] = rider_issues
    except ValueError as exc:
        cards = []
        problems["racecard"] = str(exc)
    verified = (metadata["start_at"] and captured_at and captured_at < datetime.fromisoformat(metadata["start_at"])
                and not finishes and not page.select_one(".result_table, .refund_table"))
    return metadata, cards, finishes, payouts, bool(verified), problems
