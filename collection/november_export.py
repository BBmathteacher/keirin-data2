"""Export an offline historical race ledger and result CSVs with coverage diagnostics."""

import argparse
from collections import Counter, defaultdict
import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
from time import perf_counter
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

from collection.kdreams import compact, identity, normalize
from collection.safari_results import NON_PLACEMENTS

KEY = ("race_date", "venue_code", "race_number")
SOURCE = "https://keirin.jp/pc/raceschedule?scyy=2026&scym=11"
GRADES = r"GP|G[123]|F[12]"
TIME_BAND_SOURCE = "https://www.chariloto.com/keirin/calendars/2026/11/grade"
PAYOUT = re.compile(r"([1-9](?:[-=][1-9]){1,2})\s+([0-9,]+)円")


def calendar_rows(html):
    page = BeautifulSoup(html, "html.parser", from_encoding="utf-8")
    current = page.select_one("li.active.VisiTabDay a")
    if not current or parse_qs(urlsplit(current["href"]).query) != {"scyy": ["2026"], "scym": ["11"]}:
        raise ValueError("expected the official November 2026 calendar")
    rows = []
    for table in page.select("table.chiku_tbl"):
        if [int(compact(cell)) for cell in table.select("thead .td_day")] != list(range(1, 31)):
            raise ValueError("calendar has an unexpected day axis")
        for row in table.select("tbody > tr"):
            venue = row.select_one("td.td_keirinjo a")
            if not venue:
                raise ValueError("calendar venue identification missing")
            code, = parse_qs(urlsplit(venue["href"]).query)["jocd"]
            day = 1
            for cell in row.select("td.td_day"):
                span = int(cell.get("colspan", 1))
                if "bk_kaisai" in cell.get("class", ()):
                    icon = cell.select_one("img.gradeIconSize")
                    grade = re.search(r"ico_([a-z0-9]+)\.png", icon["src"])[1].upper() if icon else None
                    for offset in range(span):
                        rows.append(dict(race_date=f"2026-11-{day + offset:02}", venue_code=code,
                                         venue=compact(venue), grade=grade, source_url=SOURCE))
                day += span
            if day != 31:
                raise ValueError(f"calendar venue {code} has an unexpected day span")
    if not rows or len({(r["race_date"], r["venue_code"]) for r in rows}) != len(rows):
        raise ValueError("empty or duplicate official calendar keys")
    return rows


def meeting_time_bands(html, names):
    page = BeautifulSoup(html, "html.parser", from_encoding="utf-8")
    heading = [compact(node) for node in page.select("h2.heading-title")]
    if not any("2026年11月" in node for node in heading):
        raise ValueError("unexpected Chariloto calendar month")
    codes = {"".join(normalize(name).split()): code for code, name in names.items()}
    bands = {"Mo": "morning", "N": "night", "MD": "midnight", "": "day"}
    result = {}
    for row in page.select("#calendar-keirin tr"):
        venue = compact(row.select_one("td.cell-name"))
        if venue not in codes:
            continue
        current = None
        for day, cell in enumerate(row.select("td.cell-date"), 1):
            if cell.select_one(".event-info"):
                current = bands.get(compact(cell.select_one(".night-type")))
            elif "has-basic" not in cell.get("class", ()):
                current = None
            if current:
                result[f"2026-11-{day:02}", codes[venue]] = current
    return result


def scheduled_starts(path, day, code):
    if not path.is_file():
        return {}
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        saved = json.load(stream)
    if "html" not in saved:
        return {}
    html = saved["html"]
    soup = BeautifulSoup(html, "html.parser")
    results = {}
    for table in soup.select("table"):
        headings = [compact(h) for h in table.select("tr:first-child th")]
        if headings[:2] != ["レース", "発走予定"]:
            continue
        for row in table.select("tr"):
            cells = row.find_all("td", recursive=False)
            if len(cells) != 4:
                continue
            link = cells[0].select_one("a[href]")
            match = re.fullmatch(rf"/keirin/athletes/{day}/{code}/([0-9]+)", link["href"]) if link else None
            clock = compact(cells[1])
            if match and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", clock):
                results[int(match[1])] = dict(scheduled_start_at=f"{day}T{clock}:00+09:00",
                                               schedule_source_url=saved["url"],
                                               schedule_fetched_at=saved["retrieved_at"])
    return results



def finishes(section):
    tables = [table for table in section.select("table")
              if table.select_one("thead") and "決まり手" in [compact(h) for h in table.select("thead th")]]
    if len(tables) != 1:
        raise ValueError("finish table unavailable")
    table, = tables
    header = [compact(h) for h in table.select("thead th")]
    rows = []
    for tr in table.select("tbody > tr"):
        cells = [normalize(td.get_text(" ", strip=True)) for td in tr.find_all("td", recursive=False)]
        if len(cells) != len(header):
            raise ValueError("invalid finish row width")
        values = dict(zip(header, cells))
        car, place = values["車番"], values["着"]
        status = "placed" if re.fullmatch("[1-9]", place) else NON_PLACEMENTS.get(place)
        if place == "故":
            status = "mechanical_nonfinish"
        if not re.fullmatch("[1-9]", car) or not values["選手名"]:
            raise ValueError("invalid finish identity")
        if status is None:
            status = NON_PLACEMENTS.get(values["個人状況"]) or "unresolved_published_status"
        rows.append(dict(car_number=int(car), name=values["選手名"], published_place=place,
                         place=int(place) if status == "placed" else None, place_status=status,
                         technique=values["決まり手"] or None, personal_status=values["個人状況"] or None,
                         rider_class=values["級班"], term=values["期別"], age=values["年齢"]))
    if not rows or len({r["car_number"] for r in rows}) != len(rows):
        raise ValueError("empty or duplicate finish rows")
    return rows


def payouts(section):
    groups = {"2枠連": "2枠", "2車連": "2車", "3連勝": "3連", "ワイド": "ワイド"}
    rows = []
    for table in section.select(".g-fixed-table > div > table"):
        group = groups.get(compact(table.select_one("th")))
        if not group:
            continue
        for row in table.select("tr"):
            cells = row.find_all("td", recursive=False)
            if not cells:
                continue
            ticket = group if group == "ワイド" else group + compact(cells[0])
            lines = cells[-1].select("p") or [cells[-1]]
            for node in lines:
                text = " ".join(normalize(node.get_text(" ", strip=True)).split())
                match = PAYOUT.fullmatch(text)
                if match:
                    status = "paid"
                elif text in ("発売無し", "未発売", "発売なし"):
                    status = "not_sold"
                elif "返還" in text:
                    status = "refund"
                else:
                    status = "unresolved_published_status"
                combo = re.search(r"[1-9](?:[-=][1-9]){1,2}", text) if status == "refund" else None
                amount = re.search(r"([0-9,]+)円", text) if status == "refund" else None
                rows.append(dict(ticket_type=ticket, combination=match[1] if match else combo[0] if combo else None,
                                 yen=int(match[2].replace(",", "")) if match else
                                 int(amount[1].replace(",", "")) if amount else None,
                                 payout_status=status, published_text=text or None))
    expected = {"2枠複", "2枠単", "2車複", "2車単", "3連複", "3連単", "ワイド"}
    if {r["ticket_type"] for r in rows} != expected:
        raise ValueError("payout ticket groups incomplete")
    return rows


def line_forecast(section):
    label = next((cell for cell in section.select("th") if compact(cell) == "周回予想"), None)
    if not label:
        return None
    groups, current = [], []
    for cell in label.find_next_sibling("td").select("table tr td"):
        token = compact(cell)
        if re.fullmatch("[1-9]", token):
            current.append(token)
        elif current:
            groups.append("-".join(current))
            current = []
    if current:
        groups.append("-".join(current))
    return " / ".join(groups) or None


def write_csv(directory, name, rows, fields):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / name).open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def export(evidence, calendar, cache, out, *, card_cache=None, char_calendar=None):
    started = perf_counter()
    official = {(r["race_date"], r["venue_code"]): r for r in calendar}
    names = {row["bank_code"]: row["bank_name"] for row in evidence["banks"]}
    time_bands = meeting_time_bands(char_calendar, names) if char_calendar else {}
    calendar_by_date = {row["date"]: row for row in evidence["calendars"]}
    result_by_date = {row["date"]: row for row in evidence["result_calendars"]}
    source_meetings = {}
    for day, item in calendar_by_date.items():
        other = result_by_date[day]
        for rid, url in item["meetings"].items():
            race_day, code, _ = identity(rid[:12] + "01").values()
            if race_day != day or (day, code) in source_meetings:
                raise ValueError("invalid or duplicate source meeting")
            source_meetings[day, code] = dict(meeting_id=rid, meeting_url=url,
                schedule_listing_url=item["url"], schedule_listing_fetched_at=item["fetched_at"],
                result_listing_url=other["url"], result_listing_fetched_at=other["fetched_at"],
                result_index_agrees=other["meetings"].get(rid) == url)
    records, results, payments, audit, reference = [], [], [], [], []
    grouped = defaultdict(list)
    seen = set()
    for race in evidence["races"]:
        day, venue, number = identity(race["race_id"]).values()
        key = day, venue, int(number)
        if day != race["date"] or venue != race["bank_code"] or key in seen:
            raise ValueError("invalid or duplicate source race key")
        seen.add(key)
        grouped[day, venue].append(race | dict(zip(KEY, key)))

    for pair, entries in sorted(grouped.items()):
        day, code = pair
        plan = official.get(pair, {})
        starts = scheduled_starts(card_cache / f"{day}_{code}.json.gz", day, code) if card_cache else {}
        path = cache / f"{day}_{code}.json.gz"
        captured, url, page_hash, grade, http_status = None, None, None, None, None
        sections = {}
        problem = "meeting_page_not_acquired"
        if path.is_file():
            with gzip.open(path, "rt", encoding="utf-8") as stream:
                saved = json.load(stream)
            url, captured, http_status = saved["url"], saved["retrieved_at"], saved["status"]
            problem = f"HTTP_{saved['status']}"
            if "html" in saved:
                html = saved["html"]
                page_hash = sha256(html.encode()).hexdigest()
                soup = BeautifulSoup(html, "html.parser")
                heading = compact(soup.select_one("h1.heading-painted-accent"))
                y, m, d = map(int, day.split("-"))
                link = soup.select_one(f'a[href="/velinfos/{code}"]')
                if link and f"{y}年{m}月{d}日" in heading:
                    grade_match = re.search(GRADES, heading)
                    grade = grade_match[0] if grade_match else None
                    sections = {int(section["id"][4:]): section for section in
                                soup.select("#vue-results-show section[id^=race]")
                                if re.fullmatch(r"race[0-9]+", section["id"])}
                    problem = "race_section_unavailable"
                else:
                    problem = "date_or_venue_not_verified"
        for row in entries:
            key = {field: row[field] for field in KEY}
            num = row["race_number"]
            origin = key | dict(source_url=url, retrieved_at=captured, http_status=http_status, source_sha256=page_hash)
            recorded = plan.get("grade")
            grade_conflict = bool(recorded and grade and recorded != grade)
            meeting_grade = None if grade_conflict else recorded or grade
            evidence_winners = row["winner_cars"] or ([row["listing_winner"]] if row["listing_winner"] else [])
            found, paid = [], []
            error = problem
            if num in sections:
                try:
                    section = sections[num]
                    if row["cancelled"]:
                        paid = payouts(section)
                        error = "cancelled_in_existing_inventory"
                    else:
                        found = finishes(section)
                        observed_winners = {str(x["car_number"]) for x in found if x["place"] == 1}
                        if not observed_winners or (evidence_winners and observed_winners != set(evidence_winners)):
                            found = []
                            raise ValueError("winning cars disagree with existing evidence")
                        paid = payouts(section)
                        error = None
                        forecast = line_forecast(section)
                        if forecast:
                            reference.append(origin | dict(line_forecast=forecast, basis_status="unverified",
                                                           input_eligibility="reference_only"))
                except (ValueError, KeyError, TypeError) as exc:
                    error = str(exc)
            elif row["cancelled"]:
                error = "cancelled_in_existing_inventory"
            results.extend(origin | item for item in found)
            payments.extend(origin | item for item in paid)
            records.append(key | starts.get(num, {}) | dict(
                venue=plan.get("venue") or names.get(code), race_id=row["race_id"], grade=meeting_grade,
                official_calendar_grade=recorded, result_page_grade=grade, grade_conflict=grade_conflict,
                rider_group=row["group"], race_class=row["class_label"], cancelled=row["cancelled"],
                published_result_rows=len(found), observed_starters=sum(r["place_status"] != "withdrawn" for r in found) if found else None,
                meeting_time_band=time_bands.get(pair),
                time_band_source_url=TIME_BAND_SOURCE if pair in time_bands else None,
                requested_model_scope=(row["group"] if (row["group"], meeting_grade) in
                                       {("challenge", "F2"), ("a12", "F1"), ("a12", "F2"), ("s", "F1")} else None),
                bank_evidence_winner_cars=" ".join(evidence_winners),
                winner_techniques=" ".join(row["method_labels"]) if "method_labels" in row else None,
                listing_url=row["listing_url"], listing_fetched_at=row["listing_fetched_at"],
                bank_result_url=row["result_url"], bank_result_fetched_at=row["result_fetched_at"],
            ))
            audit.append(origin | dict(grade=meeting_grade, rider_group=row["group"], cancelled=row["cancelled"],
                                      result_rows=len(found), payout_rows=len(paid), result_error=error,
                                      unresolved_result_statuses=sum(x["place_status"] == "unresolved_published_status" for x in found),
                                      unresolved_payout_statuses=sum(x["payout_status"] == "unresolved_published_status" for x in paid),
                                      card_status="unavailable", card_basis_at=None,
                                      scheduled_start_at=starts.get(num, {}).get("scheduled_start_at"),
                                      join_status="cancelled" if row["cancelled"] else "missing_verified_racecard"))
    meeting_rows = [
        {"race_date": pair[0], "venue_code": pair[1], "official_grade": official.get(pair, {}).get("grade"),
         "official_calendar_present": pair in official, "existing_index_present": pair in source_meetings,
         "discovered_races": len(grouped.get(pair, ()))}
        | source_meetings.get(pair, {})
        for pair in sorted(official.keys() | source_meetings.keys())
    ]
    write_csv(out, "official_calendar.csv", calendar, ("race_date", "venue_code", "venue", "grade", "source_url"))
    write_csv(out, "meetings.csv", meeting_rows, tuple(dict.fromkeys(k for r in meeting_rows for k in r)))
    for name, rows in (("races", records), ("results", results), ("payouts", payments),
                       ("audit", audit), ("reference_line_forecast", reference)):
        if not rows:
            continue
        fields = tuple(dict.fromkeys(k for r in rows for k in r))
        write_csv(out, f"{name}.csv", rows, fields)
        daily = defaultdict(list)
        for row in rows:
            daily[row["race_date"]].append(row)
        for day, group in daily.items():
            write_csv(out / "daily" / day, f"{name}.csv", group, fields)
    cards = (*KEY, "car_number", "name", "term", "age", "style", "score", "score_rank", "escape", "makuri", "sashi",
             "mark", "first", "second", "third", "other", "win", "top2", "top3", "S", "H", "B", "line", "line_position",
             "solo", "direct_contest", "source_url", "retrieved_at", "basis_at", "basis_evidence")
    write_csv(out, "racecards.csv", [], cards)
    for day in sorted(calendar_by_date):
        write_csv(out / "daily" / day, "racecards.csv", [], cards)
    coverage = []
    for dimension in ("race_date", "venue_code", "rider_group", "grade", "all"):
        groups = defaultdict(list)
        for row in audit:
            groups[row.get(dimension) or "unknown" if dimension != "all" else "all"].append(row)
        for group, rows in sorted(groups.items()):
            active = [r for r in rows if not r["cancelled"]]
            denominator = len(active)
            stats = dict(dimension=dimension, value=group, ledger_races=len(rows), active_races=denominator,
                         result_races=sum(bool(r["result_rows"]) for r in active),
                         payout_races=sum(bool(r["payout_rows"]) for r in active),
                         card_races=0, joined_races=0, score_ready_races=0)
            for kind in ("result", "payout", "card", "joined"):
                rate = stats[f"{kind}_races"] / denominator if denominator else None
                stats[f"{kind}_rate"] = rate
                stats[f"{kind}_missing_rate"] = None if rate is None else 1 - rate
            coverage.append(stats)
    write_csv(out, "coverage.csv", coverage, tuple(coverage[0]))
    scope = Counter((r["requested_model_scope"], r["grade"]) for r in records
                    if r["requested_model_scope"] and not r["cancelled"])
    scope_rows = [dict(rider_group=group, grade=grade, candidate_races=count, score_ready_races=0)
                  for (group, grade), count in sorted(scope.items())]
    write_csv(out, "model_scope.csv", scope_rows, ("rider_group", "grade", "candidate_races", "score_ready_races"))
    missing_rows = [row for row in audit if row["result_error"] or row["card_status"] != "verified"]
    write_csv(out, "missing.csv", missing_rows, tuple(audit[0]))
    summary = dict(official_meeting_days=len(official), indexed_meeting_days=len(source_meetings),
                   indexed_meetings=len({r["meeting_id"][:10] for r in source_meetings.values()}),
                   official_only=sorted(official.keys() - source_meetings.keys()),
                   index_only=sorted(source_meetings.keys() - official.keys()),
                   coverage=coverage[-1], result_rows=len(results), payout_rows=len(payments),
                   requested_model_scope_races=sum(scope.values()),
                   scheduled_start_races=sum(bool(r.get("scheduled_start_at")) for r in records),
                   time_band_races=sum(bool(r.get("meeting_time_band")) for r in records),
                   reference_line_races=len(reference), grade_conflicts=sum(r["grade_conflict"] for r in records),
                   result_status_counts=Counter(r["place_status"] for r in results),
                   payout_status_counts=Counter(r["payout_status"] for r in payments),
                   result_error_counts=Counter(r["result_error"] for r in audit if r["result_error"]),
                   known_result_pages=len(list(cache.glob("*.json.gz"))),
                   cache_bytes=sum(p.stat().st_size for p in cache.glob("*.json.gz")),
                   export_seconds=round(perf_counter() - started, 3))
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("inventory", "calendar", "cache", "out"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--card-cache", type=Path)
    cli.add_argument("--char-calendar", type=Path)
    args = cli.parse_args()
    print(json.dumps(export(json.loads(args.inventory.read_bytes()), calendar_rows(args.calendar.read_bytes()),
                            args.cache, args.out, card_cache=args.card_cache,
                            char_calendar=args.char_calendar.read_bytes() if args.char_calendar else None), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
