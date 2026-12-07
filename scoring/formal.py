"""Evaluate only explicitly approved formal scoring rules against one pre-race capture."""
import argparse
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import operator
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from collection import netkeirin
from collection.kdreams import FIELDS, identity
from provenance import timestamp

CATALOG = Path(__file__).with_name("formal_models.json")
MAXIMUM = 110
FEATURES = frozenset(FIELDS)
METADATA = frozenset("""
schema_version record_type race_date venue_code race_number source_url captured_at capture_id
source_sha256 parser_version car_number scheduled_start_at eligibility withdrawn features
""".split())
OPERATORS = {"eq": operator.eq, "ne": operator.ne, "lt": operator.lt, "le": operator.le,
             "gt": operator.gt, "ge": operator.ge}


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError("numeric value required")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("invalid number") from exc
    if not result.is_finite():
        raise ValueError("non-finite number")
    return result


def operand(spec):
    if isinstance(spec, str) and spec in FEATURES:
        return
    if isinstance(spec, dict) and set(spec) == {"ratio"}:
        fields = spec["ratio"]
        if isinstance(fields, list) and len(fields) == 2 and all(isinstance(x, str) and x in FEATURES for x in fields):
            return
    raise ValueError("unknown or unsupported feature operand")


def validate_conditions(conditions):
    if not isinstance(conditions, list):
        raise ValueError("missing candidate or adjustment conditions")
    for item in conditions:
        if not isinstance(item, dict) or set(item) != {"feature", "op", "value"}:
            raise ValueError("invalid predicate")
        operand(item["feature"])
        if item["op"] not in OPERATORS:
            raise ValueError("unsupported operator")
        if not isinstance(item["value"], str):
            number(item["value"])
        elif item["op"] not in ("eq", "ne"):
            raise ValueError("text predicates require equality or inequality")


def validate_model(model):
    if model["status"] == "blocked":
        if not model["missing_material"] or any(model[k] is not None for k in
                                                ("candidate_conditions", "tie_fields", "adjustments")):
            raise ValueError("blocked model requires explicit gaps and empty rules")
        return
    if (model["status"] != "approved" or model["missing_material"] or
            not model["approval_references"] or
            any(not isinstance(ref, str) or not ref.strip() for ref in model["approval_references"])):
        raise ValueError("official scoring requires documented approval and complete rules")
    validate_conditions(model["candidate_conditions"])
    fields = model["tie_fields"]
    if (not isinstance(fields, list) or not fields or set(fields) - FEATURES or
            len(set(fields)) != len(fields)):
        raise ValueError("tie comparison requires an approved feature list")
    rules = model["adjustments"]
    if not isinstance(rules, list) or not rules:
        raise ValueError("missing adjustments")
    identifiers = set()
    for rule in rules:
        if (set(rule) != {"id", "when", "points"} or not isinstance(rule["id"], str)
                or not rule["id"] or rule["id"] in identifiers or type(rule["points"]) is not int):
            raise ValueError("invalid or duplicate adjustment")
        validate_conditions(rule["when"])
        identifiers.add(rule["id"])
    if sum(max(0, rule["points"]) for rule in rules) != MAXIMUM:
        raise ValueError("positive adjustment ceiling must equal 110")


def load_catalog():
    content = CATALOG.read_bytes()
    catalog = json.loads(content)
    if catalog["schema_version"] != "1" or catalog["maximum_points"] != MAXIMUM:
        raise ValueError("invalid formal catalog version or ceiling")
    for model in catalog["models"].values():
        validate_model(model)
    return catalog, sha256(content).hexdigest()


def snapshot_context(rows, cutoff):
    if not rows:
        raise ValueError("empty pre-race snapshot")
    decision = timestamp(cutoff)
    context = None
    cars = set()
    for row in rows:
        if (set(row) != METADATA or row["schema_version"] != "1" or
                row["record_type"] != "pre_race_snapshot" or row["eligibility"] != "verified_pre_race"):
            raise ValueError("only normalized verified pre-race rows are accepted")
        captured = timestamp(row["captured_at"])
        start = timestamp(row["scheduled_start_at"])
        if not captured <= decision < start:
            raise ValueError("capture must be available at cutoff before scheduled start")
        race = (row["race_date"], row["venue_code"], row["race_number"])
        if (type(race[2]) is not int or not 1 <= race[2] <= 12 or
                date.fromisoformat(race[0]) != start.astimezone(ZoneInfo("Asia/Tokyo")).date()):
            raise ValueError("invalid race key or scheduled date")
        url = urlsplit(row["source_url"])
        if url.scheme == "https" and url.netloc == netkeirin.HOST:
            # netkeirin race card (2026-12-07 source change): /race/entry/?race_id=YYYYMMDDVVRR
            ids = parse_qs(url.query).get("race_id", [])
            if url.path != "/race/entry/" or len(ids) != 1:
                raise ValueError("source must be a pre-race racecard URL")
            day, venue, number = netkeirin.race_key(ids[0])
            if race != (day, venue, int(number)):
                raise ValueError("race key does not match source URL")
        else:
            match = re.fullmatch(r"/[^/]+/racedetail/([0-9]+)/", url.path)
            if (url.scheme != "https" or url.netloc != "keirin.kdreams.jp" or match is None or
                    any(value.lower() == "result" for value in parse_qs(url.query).get("pageType", []))):
                raise ValueError("source must be a pre-race racecard URL")
            key = identity(match[1])
            if race != (key["date"], key["venue_code"], int(key["race_number"])):
                raise ValueError("race key does not match source URL")
        if any(not re.fullmatch("[a-f0-9]{64}", row[name]) for name in ("capture_id", "source_sha256")):
            raise ValueError("invalid capture identity or original digest")
        candidate_context = (*race, row["capture_id"], row["source_sha256"], row["source_url"],
                             row["parser_version"], captured, start)
        if context is not None and candidate_context != context:
            raise ValueError("mixed race or capture")
        context = candidate_context
        car = row["car_number"]
        if type(car) is not int or not 1 <= car <= 9 or car in cars:
            raise ValueError("invalid or duplicate car number")
        if type(row["withdrawn"]) is not bool or not isinstance(row["features"], dict):
            raise ValueError("invalid participant")
        if set(row["features"]) - FEATURES:
            raise ValueError("unrecognized feature in pre-race data")
        cars.add(car)
    return dict(zip(("race_date", "venue_code", "race_number", "capture_id", "source_sha256",
                     "source_url", "parser_version"), context[:7])) | {
        "captured_at": context[7].isoformat(), "scheduled_start_at": context[8].isoformat(),
        "cutoff": decision.isoformat(),
    }


def feature(row, name):
    item = row["features"].get(name, {})
    value = item.get("value")
    if item.get("status") not in ("ok", "derived") or value is None or isinstance(value, bool):
        return None
    if item["status"] == "derived" and (item.get("input_capture_id") != row["capture_id"] or
                                       not item.get("method") or item.get("parser_version") != row["parser_version"]):
        return None
    return value if isinstance(value, str) else number(value)


def resolve(row, spec):
    if isinstance(spec, str):
        return feature(row, spec)
    numerator, denominator = (feature(row, name) for name in spec["ratio"])
    if not isinstance(numerator, Decimal) or not isinstance(denominator, Decimal) or denominator == 0:
        return None
    return numerator / denominator


def evaluate_conditions(row, conditions):
    checks = []
    for item in conditions:
        value = resolve(row, item["feature"])
        expected = item["value"] if isinstance(item["value"], str) else number(item["value"])
        matched = None if value is None or type(value) is not type(expected) else OPERATORS[item["op"]](value, expected)
        checks.append({"predicate": item, "observed": str(value) if isinstance(value, Decimal) else value,
                       "matched": matched})
    outcomes = [check["matched"] for check in checks]
    return (False if False in outcomes else None if None in outcomes else True), checks


def evaluate_candidate(row, model):
    result = {"car_number": row["car_number"], "score": None, "adjustments": [], "selected": False}
    if row["withdrawn"]:
        return result | {"reason": "withdrawn"}
    eligible, checks = evaluate_conditions(row, model["candidate_conditions"])
    result["candidate_checks"] = checks
    if eligible is not True:
        return result | {"reason": "candidate_data_unavailable" if eligible is None else "not_a_candidate"}
    for rule in model["adjustments"]:
        applies, checks = evaluate_conditions(row, rule["when"])
        result["adjustments"].append({"id": rule["id"], "configured_points": rule["points"],
            "applied_points": rule["points"] if applies else 0 if applies is False else None,
            "checks": checks})
    points = [item["applied_points"] for item in result["adjustments"]]
    if None in points:
        return result | {"reason": "scoring_data_unavailable"}
    return result | {"score": sum(points), "reason": "scored"}


def evaluate(model_id, model, rows, cutoff):
    validate_model(model)
    result = snapshot_context(rows, cutoff) | {"model_id": model_id, "model_version": model["version"],
        "maximum_points": MAXIMUM, "score": None, "selected_car_numbers": [], "candidates": []}
    if model["status"] == "blocked":
        return result | {"status": "held", "reason": "official_specification_unavailable",
                         "missing_material": model["missing_material"]}
    candidates = [evaluate_candidate(row, model) for row in sorted(rows, key=lambda row: row["car_number"])]
    result["candidates"] = candidates
    scored = [item for item in candidates if item["score"] is not None]
    if any(item["reason"].endswith("_data_unavailable") for item in candidates):
        return result | {"status": "held", "reason": "candidate_evaluation_incomplete"}
    if not scored:
        return result | {"status": "rejected", "reason": "no_candidate"}
    highest = max(item["score"] for item in scored)
    leaders = [item for item in scored if item["score"] == highest]
    if len(leaders) > 1:
        by_car = {row["car_number"]: row for row in rows}
        signatures = []
        for leader in leaders:
            row = by_car[leader["car_number"]]
            values = [feature(row, name) for name in model["tie_fields"]]
            signature = tuple((value, row["features"].get(name, {}).get("status"))
                              for name, value in zip(model["tie_fields"], values))
            leader["tie_features"] = {name: {"value": str(value) if isinstance(value, Decimal) else value,
                                            "status": status}
                                      for name, (value, status) in zip(model["tie_fields"], signature)}
            signatures.append(signature)
        if any(value is None for signature in signatures for value, _ in signature) or len(set(signatures)) != 1:
            for item in scored:
                item["reason"] = "tied_extractions_differ_or_unavailable" if item in leaders else "below_maximum"
            return result | {"status": "rejected", "reason": "tied_extractions_differ_or_unavailable"}
    for item in scored:
        item["selected"] = item in leaders
        item["reason"] = "highest_score" if item["selected"] else "below_maximum"
    return result | {"status": "accepted", "score": highest,
                     "selected_car_numbers": [item["car_number"] for item in leaders]}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--model", required=True)
    cli.add_argument("--snapshot", type=Path, required=True)
    cli.add_argument("--cutoff", required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    catalog, digest = load_catalog()
    try:
        model = catalog["models"][args.model]
        rows = json.loads(args.snapshot.read_text(encoding="utf-8"))
        result = evaluate(args.model, model, rows, args.cutoff)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        cli.error(str(exc))
    result["catalog_sha256"] = digest
    with args.out.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
