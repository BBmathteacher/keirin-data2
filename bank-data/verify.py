"""Independently verify exports against source evidence using SQLite counts."""
import argparse
from collections import Counter
import csv
from datetime import date, datetime, timedelta
from itertools import product
import json
from pathlib import Path
import re
import sqlite3
from unicodedata import normalize


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load_pair(path, stem):
    records = json.loads((path / f"{stem}.json").read_text(encoding="utf-8"))
    with (path / f"{stem}.csv").open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        csv_rows = list(reader)
    require(csv_rows == [{key: "" if value is None else str(value)
                          for key, value in item.items()} for item in records], f"CSV/JSON mismatch: {stem}")
    return records


def verify(path):
    evidence = json.loads((path / "race_evidence.json").read_text(encoding="utf-8"))
    exported = load_pair(path, "bank_characteristics")
    rankings = load_pair(path, "national_rankings")
    extremes = load_pair(path, "top7_bottom3")
    retired = load_pair(path, "retired_banks")
    groups = ("challenge", "a12", "s", "men")
    methods = ("escape", "makuri", "sashi")
    outcomes = dict(zip(("逃", "捲", "差", "ク"), (*methods, "other"), strict=True))
    start, end = (date.fromisoformat(evidence[field]) for field in ("start", "end"))
    dates = [(start + timedelta(days=step)).isoformat() for step in range((end - start).days + 1)]
    schedule, result_indexes = evidence["calendars"], evidence["result_calendars"]
    require([row["date"] for row in schedule] == dates == [row["date"] for row in result_indexes],
            "Calendar date coverage mismatch")
    meetings = {}
    for day, results in zip(schedule, result_indexes, strict=True):
        require(day["meetings"] == results["meetings"], f"Result index differs: {day['date']}")
        for meeting, url in day["meetings"].items():
            require(meeting not in meetings, f"Duplicate meeting: {meeting}")
            meetings[meeting] = (day["date"], url)

    official = evidence["official_bank_record"]
    acquisition_times = [timestamp for row in [
        *schedule, *result_indexes, *evidence["races"], *evidence["banks"],
        official, evidence["chiba_track"]
    ] for field, timestamp in row.items() if field.endswith("fetched_at") and timestamp]
    latest_acquisition = max(map(datetime.fromisoformat, acquisition_times))
    raw_banks = {row["bank_code"]: row for row in evidence["banks"]}
    require(len(raw_banks) == len(evidence["banks"]) == len(official["circumference_m"]), "Venue coverage mismatch")
    for bank in raw_banks.values():
        expected = official["circumference_m"][bank["bank_name"]]
        require(bank["circumference_m"] == expected, f"Official track length differs: {bank}")
    require(retired == official["retired"] and
            len({row["bank_code"] for row in retired}) == len(retired) and
            all(r["bank_status"] == "retired" and r["bank_code"] not in raw_banks for r in retired),
            "Retired venue register mismatch")

    with sqlite3.connect(":memory:") as db:
        db.executescript("""
            CREATE TABLE race (
                id TEXT PRIMARY KEY, bank TEXT, race_group TEXT, status TEXT, method_count INTEGER
            );
            CREATE TABLE win (race_id TEXT REFERENCES race(id), method TEXT);
        """)
        race_numbers = {}
        for race in evidence["races"]:
            rid, bank, group, status, wins = (race[key] for key in
                                             ("race_id", "bank_code", "group", "status", "methods"))
            require(bool(re.fullmatch(r"[0-9]{16}", rid)), f"Invalid race ID: {rid}")
            require(bank == rid[:2] and bank in raw_banks, f"Bank code mismatch: {rid}")
            require((race["date"], race["listing_url"]) == meetings[rid[:14]], f"Meeting mismatch: {rid}")
            require(race["result_url"].endswith(f"/racedetail/{rid}/?pageType=result"),
                    f"Unexpected result URL: {rid}")
            race_numbers.setdefault(rid[:14], []).append(int(rid[-2:]))
            label = normalize("NFKC", race["class_label"])
            if "ガールズ" in label or label.startswith("L級"):
                require(status == "girls", f"Girls status mismatch: {rid}")
            if status == "ok":
                if "チャレンジ" in label:
                    expected_group = "challenge"
                elif label.startswith("A級"):
                    expected_group = "a12"
                elif label.startswith("S級"):
                    expected_group = "s"
                else:
                    classes = set(race.get("roster_classes", []))
                    mappings = {"challenge": {"A3"}, "a12": {"A1", "A2"}, "s": {"S1", "S2", "SS"}}
                    expected_group = next((key for key, allowed in mappings.items()
                                           if classes and classes <= allowed), None)
                require(group == expected_group and group in groups[:3] and wins
                        and wins == [outcomes[label] for label in race["method_labels"]],
                        f"Invalid male result: {rid}")
                cars = race["winner_cars"]
                require(len(cars) == len(set(cars)) == len(wins) and race["listing_winner"] in cars
                        and all(re.fullmatch(r"[1-9]", car) for car in cars), f"Winner coverage: {rid}")
                require(race["result_fetched_at"] and datetime.fromisoformat(race["result_fetched_at"]).date()
                        > date.fromisoformat(race["date"]), f"Result before next day: {rid}")
            elif status in ("girls", "cancelled", "missing"):
                require(not wins, f"Excluded race contains wins: {rid}")
            else:
                require(status == "unknown_group" and group is None, f"Unknown race status: {rid}")
            db.execute("INSERT INTO race VALUES (?, ?, ?, ?, ?)", (rid, bank, group, status, len(wins)))
            if status == "ok":
                db.executemany("INSERT INTO win VALUES (?, ?)", [(rid, method) for method in wins])
        require(set(race_numbers) == set(meetings), "Meeting evidence missing")
        for meeting, numbers in race_numbers.items():
            require(sorted(numbers) == list(range(1, len(numbers) + 1)), f"Race numbering gap: {meeting}")

        keys = [(row["bank_code"], row["group"]) for row in exported]
        require(len(set(keys)) == len(keys) and set(keys) == set(product(raw_banks, groups)),
                "Missing or duplicate bank/group rows")
        missing_geometry = {}
        for row in exported:
            code, group = row["bank_code"], row["group"]
            require(row["period_start"] == start.isoformat() and row["period_end"] == end.isoformat()
                    and datetime.fromisoformat(row["available_at"]).date() > end
                    and datetime.fromisoformat(row["available_at"]) >= latest_acquisition
                    and row["available_at"] >= evidence["built_at"], f"Time bounds mismatch: {code}/{group}")
            raw = raw_banks[code]
            missing_fields = [key for key in ("circumference_m", "effective_straight_m", "cant_degrees")
                              if row[key] is None]
            if missing_fields:
                missing_geometry[code] = missing_fields
            if code == "32":
                require(row["circumference_m"] == 250 and row["bank_status"] == "suspended"
                        and row["cant_degrees"] == 42.6 and row["cant_reference"] == "maximum"
                        and missing_fields == ["effective_straight_m"], "Chiba geometry")
            else:
                require(row["circumference_m"] == raw["circumference_m"]
                        and row["effective_straight_m"] == raw["effective_straight_m"]
                        and row["cant_degrees"] == raw["cant_degrees"], f"Geometry mismatch: {code}")
                if not missing_fields:
                    d, m, s = map(int, re.findall(r"[0-9]+", row["cant_dms"]))
                    require(0 < row["effective_straight_m"] < row["circumference_m"]
                            and 0 < d < 90 and 0 <= m < 60 and 0 <= s < 60
                            and abs(row["cant_degrees"] * 3600 - (3600*d + 60*m + s)) < 0.00002,
                            f"Invalid geometry: {code}")

            race_count, winner_count = db.execute("""
                SELECT count(*), coalesce(sum(method_count), 0)
                FROM race WHERE bank = ? AND status = 'ok' AND (? = 'men' OR race_group = ?)
            """, (code, group, group)).fetchone()
            lost = db.execute("""
                SELECT count(*) FROM race
                WHERE bank = ? AND status IN ('missing', 'unknown_group')
                  AND (? = 'men' OR race_group = ? OR race_group IS NULL)
            """, (code, group, group)).fetchone()[0]
            cancelled = db.execute("""
                SELECT count(*) FROM race
                WHERE bank = ? AND status = 'cancelled' AND (? = 'men' OR race_group = ?)
            """, (code, group, group)).fetchone()[0]
            require((row["observed_race_count"], row["missing_race_count"], row["cancelled_race_count"])
                    == (race_count, lost, cancelled), f"Race count mismatch: {code}/{group}")
            calculated = bool(race_count and not lost)
            require((row["statistics_status"] == "complete") == calculated, f"Status mismatch: {code}/{group}")
            require(row["race_count"] == (race_count if calculated else None) and
                    row["winner_count"] == (winner_count if calculated else None), f"Denominator: {code}/{group}")
            for method in outcomes.values():
                hits = db.execute("""
                    SELECT count(*) FROM win JOIN race ON race.id = win.race_id
                    WHERE bank = ? AND method = ? AND (? = 'men' OR race_group = ?)
                """, (code, method, group, group)).fetchone()[0]
                require(row[f"{method}_wins"] == (hits if calculated else None), f"Win count: {code}/{group}/{method}")
                require(row[f"{method}_pct"] == (round(hits * 100 / winner_count, 6) if calculated else None),
                        f"Rate: {code}/{group}/{method}")
            if calculated:
                require(abs(sum(row[f"{method}_pct"] for method in outcomes.values()) - 100) <= 0.0000021,
                        f"Rates do not sum to 100: {code}/{group}")

        statuses = dict(db.execute("SELECT status, count(*) FROM race GROUP BY status"))
        dead_heats = db.execute("SELECT count(*) FROM race WHERE status = 'ok' AND method_count > 1").fetchone()[0]

    qualified = {(row["group"], row["bank_code"]): row for row in exported
                 if row["statistics_status"] == "complete"}
    rank_keys = [(r["group"], r["bank_code"], r["method"]) for r in rankings]
    require(len(rank_keys) == len(set(rank_keys)) and set(rank_keys) == {
        (group, code, method) for group, code in qualified for method in methods
    }, "Ranking coverage mismatch")
    for row in rankings:
        group, code, method = row["group"], row["bank_code"], row["method"]
        item = qualified[group, code]
        numerator, denominator = item[f"{method}_wins"], item["winner_count"]
        signs = Counter(other[f"{method}_wins"] * denominator - numerator * other["winner_count"]
                        for (g, _), other in qualified.items() if g == group)
        higher = sum(n for sign, n in signs.items() if sign > 0)
        lower = sum(n for sign, n in signs.items() if sign < 0)
        require((row["rank"], row["bottom_rank"], row["tied_banks"], row["ranked_banks"])
                == (1+higher, 1+lower, signs[0], signs.total()), f"Ranking/tie mismatch: {code}/{group}/{method}")
        require((row["wins"], row["winner_count"], row["race_count"], row["pct"])
                == (numerator, denominator, item["race_count"], item[f"{method}_pct"]),
                f"Ranking values: {code}/{group}/{method}")
        require(row["top7"] == (higher < 7) and row["bottom3"] == (lower < 3),
                f"Ranking cutoff: {code}/{group}/{method}")
    require(extremes == [row for row in rankings if row["top7"] or row["bottom3"]], "Extremes mismatch")
    return dict(
        calendar_days=len(dates), meetings=len(meetings), discovered_races=len(evidence["races"]),
        race_status=statuses, first_place_dead_heats=dead_heats, listed_banks=len(raw_banks),
        retired_banks=len(retired), missing_geometry=missing_geometry, rankings_by_group={
            group: sum(key[0] == group for key in qualified) for group in groups
        }, bank_group_status=dict(sorted(Counter(row["statistics_status"] for row in exported).items())),
        unavailable_bank_groups=[
            {"bank_code": row["bank_code"], "bank_name": row["bank_name"], "group": row["group"],
             "status": row["statistics_status"], "missing_races": row["missing_race_count"]}
            for row in exported if row["statistics_status"] != "complete"
        ],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = json.dumps(verify(args.output), ensure_ascii=False, indent=2) + "\n"
    (args.output / "validation.json").write_text(result, encoding="utf-8")
    print(result)
