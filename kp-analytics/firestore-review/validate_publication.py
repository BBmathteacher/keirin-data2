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
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("timestamp must include timezone")
    return parsed


def validate(document):
    if not exact_fields(document, TOP) or document["schema_version"] != "1" or (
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
        if not exact_fields(row, RACE):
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
        if type(scoring["score"]) not in (int, float) or not math.isfinite(scoring["score"]):
            raise ValueError("invalid official score")
        if scoring["rank"] not in ("SS", "S", "A", "B", "ランク外"):
            raise ValueError("unknown official rank")
        start, capture, scored = (instant(row["scheduled_start_at"]), instant(row["captured_at"]),
                                  instant(scoring["scored_at"]))
        if start.astimezone(TOKYO).date().isoformat() != day or not capture <= scored < start:
            raise ValueError("publication is missing pre-race timing evidence")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("document")
    args = parser.parse_args()
    with open(args.document, encoding="utf-8") as handle:
        validate(json.load(handle))
    print("Publication structure verified")
