"""Validate an approved daily projection exported as JSON. Does not publish."""
import argparse
from datetime import date, datetime
import json
import math
import re
from zoneinfo import ZoneInfo

PUBLICATION_STATUS = "approved_official_v1"
TOP = {"schema_version", "race_date", "publication_status", "races"}
RACE = {"venue_code", "venue_name", "race_number", "grade", "period",
        "scheduled_start_at", "captured_at", "scoring"}
SCORING = {"status", "final_score_allowed", "score", "rank", "scored_at"}
TOKYO = ZoneInfo("Asia/Tokyo")


def exact_fields(value, fields):
    return isinstance(value, dict) and value.keys() == fields


def instant(value):
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("timestamp must be ISO 8601 with timezone")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("invalid ISO 8601 timestamp") from None
    if parsed.utcoffset() is None:
        raise ValueError("timestamp must include timezone")
    return parsed


STATS = set("term score score_rank escape makuri sashi mark first second third other win top2 top3 S H B".split())
ANALYSIS = {"schema_version", "publication_status", "model", "tickets", "lines",
            "riders", "breakdown", "bank_adjustment", "selection_reason"}
# Schema 2 (approved 2026-12-07): a rider stat may be null when the source did not provide it, with
# the reason recorded in rider["missing"]. A measured 0 stays the number 0. Schema 1 has no gaps.
MISSING_REASONS = {"not_published": "原本未掲載", "failed": "読取不可", "not_applicable": "対象外"}
# Schema 3 (invitation-only, 2026-12-07): the invited-reader projection carries KR Analytics' own
# analysis only. Source detail (rider names and figures, line forecasts) is left out; riders are car numbers.
ANALYSIS_OWN = {"schema_version", "publication_status", "model", "tickets", "riders", "breakdown",
                "bank_adjustment", "selection_reason"}
TICKETS = {"2車単": 2, "2車複": 2, "3連単": 3, "3連複": 3, "ワイド": 2}


def finite_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def label(value):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 300


def car(value):
    return type(value) is int and 1 <= value <= 9


def car_list(values):
    return isinstance(values, list) and bool(values) and all(map(car, values)) and len(values) == len(set(values))


def validate_analysis(data):
    own = isinstance(data, dict) and data.get("schema_version") == "3"
    if not isinstance(data, dict) or set(data) - {"score_100"} != (ANALYSIS_OWN if own else ANALYSIS) or (
            data["schema_version"] not in ("1", "2", "3")
            or data["publication_status"] != "approved_official_analysis_v1"):
        raise ValueError("invalid analysis fields")
    if "score_100" in data and (not finite_number(data["score_100"]) or not 0 <= data["score_100"] <= 100):
        raise ValueError("invalid supplied normalized score")
    model = data["model"]
    if not exact_fields(model, {"name", "version"}) or not all(map(label, model.values())):
        raise ValueError("missing model identity")
    if not finite_number(data["bank_adjustment"]) or not label(data["selection_reason"]):
        raise ValueError("missing selection evidence")
    for key in ("riders", "tickets", "breakdown") + (() if own else ("lines",)):
        if not isinstance(data[key], list) or not data[key]:
            raise ValueError("missing " + key)
    cars = set()
    for rider in data["riders"] if own else ():
        if not exact_fields(rider, {"car_number"}) or not car(rider["car_number"]) or rider["car_number"] in cars:
            raise ValueError("invalid rider car number")
        cars.add(rider["car_number"])
    for rider in () if own else data["riders"]:
        base = {"car_number", "name", "grade", "stats"}
        if not (exact_fields(rider, base) or (data["schema_version"] == "2" and exact_fields(rider, base | {"missing"}))) or (
                not car(rider["car_number"]) or rider["car_number"] in cars or
                not label(rider["name"]) or not label(rider["grade"]) or not exact_fields(rider["stats"], STATS)):
            raise ValueError("invalid or incomplete rider stats")
        missing = rider.get("missing", {})
        if not isinstance(missing, dict) or not set(missing) <= STATS or not missing and "missing" in rider or any(
                reason not in MISSING_REASONS for reason in missing.values()):
            raise ValueError("invalid missing-value reasons")
        for name, number in rider["stats"].items():
            # Either a measured number, or null with a recorded reason. Never both, never neither.
            if not (finite_number(number) and name not in missing) and not (number is None and name in missing):
                raise ValueError("invalid or incomplete rider stats")
        cars.add(rider["car_number"])
    lined = set()
    for line in () if own else data["lines"]:
        if not exact_fields(line, {"cars"}) or not car_list(line["cars"]) or lined.intersection(line["cars"]):
            raise ValueError("invalid or duplicate line cars")
        lined.update(line["cars"])
    if not own and lined != cars:
        raise ValueError("line/rider keys differ")
    for ticket in data["tickets"]:
        if not exact_fields(ticket, {"kind", "cars"}) or not isinstance(ticket["kind"], str) or (
                not car_list(ticket["cars"]) or TICKETS.get(ticket["kind"]) != len(ticket["cars"])
                or not set(ticket["cars"]) <= cars):
            raise ValueError("invalid ticket")
    for entry in data["breakdown"]:
        if not exact_fields(entry, {"label", "points"}) or not label(entry["label"]) or not finite_number(entry["points"]):
            raise ValueError("invalid breakdown")


def validate(document, *, extended=False):
    fields = TOP | {"updated_at", "race_keys"} if extended else TOP
    if not exact_fields(document, fields) or document["schema_version"] != "1" or (
            document["publication_status"] != PUBLICATION_STATUS):
        raise ValueError("invalid publication envelope")
    day = document["race_date"]
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise ValueError("invalid race date")
    races = document["races"]
    if not isinstance(races, list) or not races:
        raise ValueError("expected at least one approved race")
    keys = set()
    for row in races:
        if not exact_fields(row, RACE | {"analysis"} if extended else RACE):
            raise ValueError("invalid race fields")
        venue, number = row["venue_code"], row["race_number"]
        if not isinstance(venue, str) or not re.fullmatch(r"[0-9]{2}", venue) or (
                type(number) is not int or not 1 <= number <= 12):
            raise ValueError("invalid race key")
        if (venue, number) in keys:
            raise ValueError("duplicate race key")
        keys.add((venue, number))
        if not all(isinstance(row[k], str) and row[k].strip() for k in ("venue_name", "grade")):
            raise ValueError("missing venue name or grade")
        if row["period"] not in (None, "day", "night", "midnight"):
            raise ValueError("invalid period")
        scoring = row["scoring"]
        if not exact_fields(scoring, SCORING) or scoring["status"] != "official_scored" or (
                scoring["final_score_allowed"] is not True):
            raise ValueError("formal publication is not approved")
        if not finite_number(scoring["score"]):
            raise ValueError("invalid official score")
        if scoring["rank"] not in ("SS", "S", "A", "B", "ランク外"):
            raise ValueError("unknown official rank")
        start, capture, scored = (instant(row["scheduled_start_at"]), instant(row["captured_at"]),
                                  instant(scoring["scored_at"]))
        if start.astimezone(TOKYO).date().isoformat() != day or not capture <= scored < start:
            raise ValueError("publication is missing pre-race timing evidence")
        if extended:
            validate_analysis(row["analysis"])
            if not scored <= instant(document["updated_at"]):
                raise ValueError("publication precedes scoring")
    if extended and document["race_keys"] != [
            {"venue_code": row["venue_code"], "race_number": row["race_number"]} for row in races]:
        raise ValueError("inconsistent race key index")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("document")
    parser.add_argument("--extended", action="store_true")
    args = parser.parse_args()
    with open(args.document, encoding="utf-8") as handle:
        validate(json.load(handle), extended=args.extended)
    print("Publication structure verified")
