"""Normalize offline netkeirin racecards and audit joins separately from scoring inputs."""

import argparse
from collections import Counter, defaultdict
import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re

from bs4 import BeautifulSoup

from collection.kdreams import compact, normalize
from collection.november_export import KEY, write_csv
from collection.replay import timestamp

FIELDS = dict(zip(
    "競走得点 S H B 逃げ まくり 差し マーク 1着 2着 3着 着外 勝率 2連対率 3連対率".split(),
    "score S H B escape makuri sashi mark first second third other win top2 top3".split(),
    strict=True,
))
INPUT_FIELDS = (*FIELDS.values(), "name", "term", "age", "style", "rider_class",
                "score_rank", "line", "line_position", "solo", "direct_contest")
META = ("source_url", "retrieved_at", "basis_at", "basis_status", "quality",
        "source_sha256", "missing_fields", "supplemental_source_url")
GROUP_REQUIREMENTS = {
    "challenge": {"term", "win", "top3", "first", "second", "third", "other", "mark", "escape"},
    "a12": {"win", "top3"},
    "s": {"win", "top3"},
}
COMMON = {"name", "rider_class", "score", "score_rank", "line", "line_position", "direct_contest"}
MODELS = (("challenge", "challenge", "escape"),
          ("a12_escape", "a12", "escape"), ("a12_makuri", "a12", "makuri"), ("a12_sashi", "a12", "sashi"),
          ("s_escape", "s", "escape"), ("s_makuri", "s", "makuri"), ("s_sashi", "s", "sashi"))


def card_id(race):
    return race["race_date"].replace("-", "") + race["venue_code"] + str(race["race_number"]).zfill(2)


def text_name(value):
    return "".join(normalize(value).split())


def read_card(capture, race):
    ident = card_id(race)
    url = f"https://keirin.netkeiba.com/race/entry/?race_id={ident}"
    if capture["url"] != url or not timestamp(capture["at"]):
        raise ValueError("source URL or acquisition metadata disagrees")
    html = capture["html"]
    page = BeautifulSoup(html, "html.parser")
    title = compact(page.title)
    year, month, day = map(int, race["race_date"].split("-"))
    date = re.search(r"(\d+)年(\d+)月(\d+)日", title)
    number = int(race["race_number"])
    card_title = "出走表" in title
    if not card_title and "直近成績" in title:
        card_title = any(compact(link) == "出走表" for link in page.select(f'a[href="{url}"]'))
    if (not date or tuple(map(int, date.groups())) != (year, month, day)
            or not re.search(rf"(?<!\d)0?{number}R(?!\d)", title)
            or text_name(race["venue"]) + "競輪" not in title or not card_title):
        raise ValueError("title does not identify the ledger race")
    tables = [table for table in page.select("table.RaceCard_Table")
              if table.select_one("td .bottomPlayerInfo")]
    if len(tables) != 1:
        raise ValueError("detailed racecard table missing or ambiguous")
    table, = tables
    headings = [compact(cell) for cell in table.select("tr:first-child th")]
    if not {"車", "脚質", "競走得点"}.issubset(headings):
        raise ValueError("unrecognized racecard header")
    rows = {}
    for tr in table.select("tr"):
        player = tr.select_one("td.Player_Info a.Player01")
        if not player:
            continue
        if not player.get("id", "").endswith("_" + ident):
            raise ValueError("rider row belongs to a different race")
        cells = tr.find_all("td", recursive=False)
        if len(cells) != len(headings):
            raise ValueError("unexpected racecard row width")
        values = dict(zip(headings, map(compact, cells)))
        car = values["車"]
        node = player.select_one(".PlayerName")
        name = "".join(str(child).strip() for child in node.find_all(string=True, recursive=False)) if node else ""
        if not name or not re.fullmatch("[1-9]", car) or car in rows:
            raise ValueError("invalid or duplicate rider identity")
        profile = compact(player.select_one(".bottomPlayerInfo"))
        ages = re.search(r"(\d+)歳", profile)
        term = re.search(r"(\d+)期", profile)
        grade = re.search(r"SS|[ASL][123]", profile)
        style = re.search(r"[逃両追]$", values["脚質"])
        row = dict(car_number=int(car), name=name, age=int(ages[1]) if ages else None,
                   term=int(term[1]) if term else None, rider_class=grade[0] if grade else None,
                   style=style[0] if style else None, line=None, line_position=None, solo=None,
                   direct_contest=None, score_rank=None)
        for label, field in FIELDS.items():
            value = values.get(label, "").removesuffix("%")
            if field in ("score", "win", "top2", "top3"):
                row[field] = float(value) if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value) else None
            else:
                row[field] = int(value) if re.fullmatch(r"[0-9]+", value) else None
        rows[car] = row
    if not rows:
        raise ValueError("no rider rows")
    scores = [r["score"] for r in rows.values()]
    for row in rows.values():
        if all(score is not None for score in scores):
            row["score_rank"] = 1 + sum(score > row["score"] for score in scores)
    groups = [[]]
    for box in page.select(".DeployYosoIn .DeployYosoWrap .DeployInBox"):
        if box.select_one(".WakuSeparat"):
            groups.append([])
        else:
            car = compact(box.select_one(".Shaban_Num"))
            if car:
                groups[-1].append(car)
    groups = [group for group in groups if group]
    members = [car for group in groups for car in group]
    if len(members) == len(rows) and set(members) == rows.keys():
        for index, group in enumerate(groups, 1):
            for position, car in enumerate(group, 1):
                rows[car].update(line=index, line_position=position, solo=len(group) == 1)
    if page.select_one(".DeployYosoIn") and "競り" in compact(page.select_one(".DeployYosoIn")):
        for row in rows.values():
            row["direct_contest"] = True
    provenance = dict(source_url=url, retrieved_at=capture["at"], basis_at=None,
                      basis_status="unverified_historical_racecard", quality="B",
                      source_sha256=sha256(html.encode()).hexdigest(), supplemental_source_url=None)
    return [row | provenance | {"missing_fields": " ".join(field for field in INPUT_FIELDS if row[field] is None)}
            for row in rows.values()]


def verify_join(cards, outcomes):
    left = {int(row["car_number"]): text_name(row["name"]) for row in cards}
    right = {int(row["car_number"]): text_name(row["name"]) for row in outcomes}
    if len(left) != len(cards) or len(right) != len(outcomes) or left != right:
        return False
    return bool(left)


def model_fields(group, method):
    fields = COMMON | GROUP_REQUIREMENTS[group] | {method}
    return fields | {"escape", "makuri"} if method == "sashi" else fields


def model_inputs(race, cards, quality):
    for model, group, method in MODELS:
        if race["requested_model_scope"] != group or race["cancelled"] == "True":
            yield model, "out_of_scope", ""
            continue
        if quality == "C":
            yield model, "quality_excluded", ""
            continue
        if not cards:
            yield model, "input_missing", "historical_racecard"
            continue
        if any(row["direct_contest"] is True for row in cards):
            yield model, "condition_not_met", "direct_contest_confirmed"
            continue
        fields = model_fields(group, method)
        missing = {field for row in cards for field in fields if row[field] is None}
        for field in ("race_class", "grade", "scheduled_start_at", "venue_code"):
            if not race.get(field):
                missing.add(field)
        yield model, ("input_missing" if missing else "requires_engine_validation"), " ".join(sorted(missing))


def read_csv(path):
    with path.open(encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def export(previous, cache, output):
    ledger = read_csv(previous / "races.csv")
    results = defaultdict(list)
    for row in read_csv(previous / "results.csv"):
        results[tuple(row[field] for field in KEY)].append(row)
    cards, audit, joined, daily, model_rows = [], [], [], defaultdict(list), []
    for race in ledger:
        key = {field: race[field] for field in KEY}
        scope = race["requested_model_scope"]
        path = cache / (card_id(race) + ".gz")
        status, join, quality, missing = "not_acquired", "not_joined", None, ""
        capture = {}
        inspected = []
        if race["cancelled"] == "True":
            status = "cancelled"
        elif path.is_file():
            try:
                with gzip.open(path, "rt", encoding="utf-8") as stream:
                    capture = json.load(stream)
                inspected = read_card(capture, race)
                quality, status = "B", "acquired"
                joined_ok = verify_join(inspected, results[tuple(key.values())])
                join = "matched" if joined_ok else "identity_or_roster_mismatch"
                if joined_ok:
                    for result in results[tuple(key.values())]:
                        joined.append(key | {field: result[field] for field in
                                             ("car_number", "name", "place", "place_status", "technique")}
                                      | {"card_quality": quality})
                else:
                    quality = "C"
                required = COMMON | GROUP_REQUIREMENTS.get(scope, set())
                missing = " ".join(sorted({field for row in inspected for field in required if row[field] is None}))
                race_metadata = {field: race.get(field) for field in
                                 ("grade", "rider_group", "race_class", "scheduled_start_at", "meeting_time_band")}
                for row in inspected:
                    record = key | race_metadata | row | {"quality": quality, "listed_riders": len(inspected)}
                    cards.append(record)
                    daily[race["race_date"]].append(record)
            except (ValueError, KeyError, TypeError, OSError, EOFError) as error:
                status, quality = str(error), "C"
        model_rows.extend(key | dict(model=model, grade=race["grade"], quality=quality,
                                     status=model_status, missing_fields=fields)
                          for model, model_status, fields in model_inputs(race, inspected, quality))
        audit.append(key | dict(grade=race["grade"], rider_group=race["rider_group"], model_scope=scope,
                                quality=quality, card_status=status, join_status=join, listed_riders=len(inspected),
                                source_url=capture.get("url"), retrieved_at=capture.get("at"),
                                missing_common_model_fields=missing,
                                publish_status=("out_of_scope" if not scope else "quality_excluded" if quality == "C"
                                                else "input_missing" if missing or not inspected
                                                else "requires_engine_validation")))
    fields = (*KEY, "grade", "rider_group", "race_class", "scheduled_start_at", "meeting_time_band",
              "listed_riders", "car_number", *INPUT_FIELDS, *META)
    write_csv(output, "historical_racecards.csv", cards, fields)
    write_csv(output, "racecard_audit.csv", audit, tuple(audit[0]))
    write_csv(output, "result_join.csv", joined, (*KEY, "car_number", "name", "place", "place_status", "technique",
                                                   "card_quality"))
    write_csv(output, "model_inputs.csv", model_rows, tuple(model_rows[0]))
    model_summary = []
    by_model = defaultdict(list)
    for row in model_rows:
        if row["status"] != "out_of_scope":
            by_model[row["model"]].append(row)
    for model, _, _ in MODELS:
        for grade in ("A", "B", "C", "unavailable", "all"):
            rows = [row for row in by_model[model]
                    if grade == "all" or (row["quality"] or "unavailable") == grade]
            count = Counter(row["status"] for row in rows)
            filled = count["requires_engine_validation"]
            model_summary.append(dict(model=model, quality=grade, candidate_races=len(rows),
                                      inputs_complete=filled, input_missing=count["input_missing"],
                                      quality_excluded=count["quality_excluded"],
                                      condition_not_met=count["condition_not_met"],
                                      score_ready=0,
                                      complete_rate=filled / len(rows) if rows else None))
    write_csv(output, "model_input_coverage.csv", model_summary, tuple(model_summary[0]))
    per_field = []
    for model, group, method in MODELS:
        eligible = [row for row in by_model[model] if row["quality"] in ("A", "B")
                    and row["status"] != "condition_not_met"]
        counts = Counter(field for row in eligible for field in row["missing_fields"].split())
        for field in sorted(model_fields(group, method) | {"race_class", "grade", "scheduled_start_at", "venue_code"}):
            per_field.append(dict(model=model, field=field, accepted_races=len(eligible),
                                  missing_races=counts[field],
                                  complete_rate=1 - counts[field] / len(eligible) if eligible else None))
    write_csv(output, "model_field_coverage.csv", per_field, tuple(per_field[0]))
    for day in sorted({r["race_date"] for r in ledger}):
        write_csv(output / "daily" / day, "historical_racecards.csv", daily[day], fields)
    coverage = []
    for dimension in ("race_date", "rider_group", "grade", "model_scope"):
        for value in sorted({r[dimension] for r in audit}):
            eligible = [r for r in audit if r[dimension] == value and r["card_status"] != "cancelled"]
            counts = Counter(r["quality"] for r in eligible)
            coverage.append(dict(dimension=dimension, value=value, races=len(eligible), A=counts["A"], B=counts["B"],
                                 C=counts["C"], unavailable=counts[None],
                                 joined=sum(r["join_status"] == "matched" for r in eligible),
                                 accepted_rate=(counts["A"] + counts["B"]) / len(eligible) if eligible else None))
    write_csv(output, "racecard_coverage.csv", coverage, tuple(coverage[0]))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("previous", "cache", "output"):
        cli.add_argument(name, type=Path)
    args = cli.parse_args()
    export(args.previous, args.cache, args.output)


if __name__ == "__main__":
    main()
