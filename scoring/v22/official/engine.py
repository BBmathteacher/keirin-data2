"""A3 Ver.2.2 scoring over a verified pre-race capture and sourced context."""
import argparse
from collections import defaultdict
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlsplit

from provenance import timestamp
from scoring.formal import feature, snapshot_context
from scoring.v22.official.banks import bank_adjustment, load_registry

RULES = json.loads(Path(__file__).with_name("rules.json").read_text(encoding="utf-8"))
START_FIELDS = ("first", "second", "third", "other")


def measurement(row, key, *, integer=False, percentage=False):
    value = feature(row, key)
    if value is None:
        return None
    if (not isinstance(value, Decimal) or value < 0
            or (integer and value != value.to_integral_value())
            or (percentage and value > 100)):
        raise ValueError(f"invalid {key} for car {row['car_number']}")
    return int(value) if integer else value


def audit(points, inputs, condition):
    return {"points": points, "inputs": inputs, "condition": condition}


def rate(value, rule):
    baseline, base, step, cap = rule
    delta = int((value - baseline) / step)
    return base + max(-cap, min(cap, delta))


def evaluate_lead(lead, winner_escape):
    cfg = RULES["lead"]
    return {
        "lead_escape": audit(cfg["escape_points"] if lead["escape"] >= cfg["escape_minimum"] else 0,
                             lead["escape"], "escape >= minimum"),
        "lead_escape_rank": audit(cfg["escape_leader_points"] if lead["escape"] == winner_escape else 0,
                                  [lead["escape"], winner_escape], "escape equals race maximum"),
        "lead_top3": audit(rate(lead["top3"], cfg["top3"]), lead["top3"], "lead top3 adjustment"),
        "lead_win": audit(rate(lead["win"], cfg["win"]), lead["win"], "lead win adjustment"),
        "lead_starts": audit(cfg["low_starts_points"] if lead["starts"] < cfg["minimum_starts"] else 0,
                             lead["starts"], "sum(first, second, third, other) < minimum"),
    }


def evaluate_second(second, rank):
    cfg = RULES["second"]
    serial = cfg["rank_points"]
    return {
        "second_rank": audit(serial[rank - 1] if rank <= len(serial) else 0, rank, "competition rank"),
        "second_top3": audit(rate(second["top3"], cfg["top3"]), second["top3"], "second top3 adjustment"),
        "second_mark": audit(min(second["mark"], cfg["mark_cap"]), second["mark"], "one per mark, capped"),
    }


def evaluate_line(size):
    cfg = RULES["line"]
    return {
        "main_size": audit(cfg["four_plus"] if size >= 4 else cfg["three"] if size == 3 else 0,
                           size, "main line size"),
    }


def evaluate_rivals(rivals, ranks, maximum_win):
    cfg = RULES["line"]
    escape = [car for car, values in rivals.items() if values["escape"] >= cfg["rival_escape_threshold"]]
    lead_rank = [car for car in rivals if ranks[car] == 1]
    young = [car for car, values in rivals.items() if values["term"] in RULES["terms"]]
    wins = {car: values["win"] for car, values in rivals.items()
            if values["win"] == maximum_win or values["win"] > cfg["rival_win_threshold"]}
    extras = {car: min(cfg["rival_win_cap"],
                       max(0, int((value - cfg["rival_win_threshold"]) / cfg["rival_win_step"])))
              for car, value in wins.items()}
    return {
        "rival_escape": audit(cfg["rival_escape"] * len(escape), escape, "per rival above escape threshold"),
        "rival_rank": audit(cfg["rival_rank"] if lead_rank else 0, lead_rank, "at least one rival ranked first"),
        "rival_win": audit(cfg["rival_win"] * len(wins), wins, "per rival at maximum or above threshold"),
        "rival_win_extra": audit(-sum(extras.values()), extras, "per qualifying rival, capped increments"),
        "rival_young": audit(cfg["rival_young"] * len(young), young, "per rival in eligible terms"),
    }


def evaluate_bank(context, registry, *, research_bank_cutoff=None):
    cutoff = timestamp(research_bank_cutoff or context["cutoff"])
    day = date.fromisoformat(context["race_date"])
    usable = [v for v in registry if timestamp(v["available_at"]) <= cutoff
              and date.fromisoformat(v["period_end"]) < day]
    if not usable:
        return audit(0, {"version": None, "missing": True}, "no snapshot available at cutoff")
    latest_period = max(v["period_end"] for v in usable)
    versions = [v for v in usable if v["period_end"] == latest_period]
    latest = max(timestamp(v["available_at"]) for v in versions)
    chosen = [v for v in versions if timestamp(v["available_at"]) == latest]
    if len(chosen) != 1:
        return audit(None, {"version": None, "missing": True}, "ambiguous bank snapshot")
    version = chosen[0]
    bank = version["venues"].get(context["venue_code"])
    inputs = {"version": version["version"], "available_at": version["available_at"],
              "missing": bank is None, "rank": bank}
    if bank is None:
        return audit(0, inputs, "venue unavailable in chosen snapshot")
    if version.get("point_policy", RULES["bank"]) != RULES["bank"]:
        raise ValueError("bank artifact has a different Ver.2.2 point policy")
    points, overlap = bank_adjustment(bank, RULES["bank"])
    # Preserve historical artifacts that stored an unresolved overlap as null.
    stored = bank.get("points", points)
    if (stored != points and not (overlap and stored is None)) or bank.get("overlap", overlap) != overlap:
        raise ValueError("stored bank adjustment differs from Ver.2.2")
    return audit(points, inputs | {"overlap": overlap},
                 "bank_rank_overlap_neutralized" if overlap else "escape rate competition rank")


def evaluate_race_type(race_type):
    return audit(RULES["race"].get(race_type), race_type, "published challenge round")


def line_positions(active):
    groups = defaultdict(dict)
    for car, row in active.items():
        value = feature(row, "line")
        if not isinstance(value, str) or not re.fullmatch(r"[1-9]\d*:[1-9]\d*", value):
            return None
        group, slot = map(int, value.split(":"))
        if slot in groups[group]:
            return None
        groups[group][slot] = car
    if any(set(slots) != set(range(1, len(slots) + 1)) for slots in groups.values()):
        return None
    return {car: (slots[1], slots.get(2), frozenset(slots.values()))
            for slots in groups.values() for car in slots.values()}


def read_inputs(active):
    data = {}
    for car, row in active.items():
        data[car] = {
            **{key: measurement(row, key, integer=True) for key in ("term", "escape", "mark")},
            **{key: measurement(row, key, percentage=True) for key in ("win", "top3")},
            "score": measurement(row, "score"),
        }
        finishes = [measurement(row, key, integer=True) for key in START_FIELDS]
        data[car]["starts"] = None if None in finishes else sum(finishes)
    return data


def validate_annotation(annotation, context):
    if not annotation:
        return {}
    fields = {"capture_id", "source_sha256", "race_type", "contest", "evidence"}
    if (set(annotation) != fields or annotation["capture_id"] != context["capture_id"]
            or annotation["source_sha256"] != context["source_sha256"]
            or not isinstance(annotation["evidence"], str) or not annotation["evidence"].strip()
            or (annotation["contest"] is not None and type(annotation["contest"]) is not bool)
            or annotation["race_type"] is not None and not isinstance(annotation["race_type"], str)):
        raise ValueError("context annotation must identify the same pre-race original")
    return annotation


def missing_fields(data, car, second, rivals):
    required = defaultdict(set)
    for number in data:
        required[number].update(("escape", "score", "win"))
    for number in rivals:
        required[number].add("term")
    required[car].update(("starts", "top3"))
    required[second].update(("top3", "mark"))
    return [f"car_{number}.{key}" for number in sorted(required) for key in sorted(required[number])
            if data[number][key] is None]


def score_candidate(car, data, positions, common):
    candidate = {"car_number": car, "second_car_number": None, "score": None, "items": {}, "missing": []}
    _, second, main = positions[car]
    candidate["second_car_number"] = second
    rivals = {number: values for number, values in data.items() if number not in main}
    missing = missing_fields(data, car, second, rivals)
    missing.extend(key for key, result in common.items() if result["points"] is None)
    if missing:
        return candidate | {"status": "unscored", "reason": "required_input_missing", "missing": missing}
    ranking = {number: 1 + sum(other["score"] > values["score"] for other in data.values())
               for number, values in data.items()}
    items = {
        **evaluate_lead(data[car], max(v["escape"] for v in data.values())),
        **evaluate_second(data[second], ranking[second]),
        **evaluate_line(len(main)),
        **evaluate_rivals(rivals, ranking, max(v["win"] for v in data.values())),
        **common,
    }
    total = sum(entry["points"] for entry in items.values())
    if total > RULES["maximum"]:
        raise ValueError("sum exceeds the official maximum")
    return candidate | {"status": "scored", "reason": "complete",
                        "score": max(RULES["minimum"], total), "items": items, "raw_sum": total}


def compare_candidates(candidates, data):
    return sorted((c for c in candidates if c["status"] == "scored"), key=lambda c: (
        -c["score"], -data[c["car_number"]]["top3"], -data[c["second_car_number"]]["top3"],
        -data[c["car_number"]]["score"], c["car_number"],
    ))


def selection_inputs(candidate, data):
    return {
        "score": candidate["score"],
        "lead_top3": data[candidate["car_number"]]["top3"],
        "second_top3": data[candidate["second_car_number"]]["top3"],
        "lead_competition_score": data[candidate["car_number"]]["score"],
        "car_number": candidate["car_number"],
    }


def score_race(rows, cutoff, registry, annotation=None, *, research_bank_cutoff=None):
    context = snapshot_context(rows, cutoff)
    if any(key.lower() == "pagetype" and "result" in value.lower()
           for key, value in parse_qsl(urlsplit(context["source_url"]).query)):
        raise ValueError("result view is not a pre-race source")
    annotation = validate_annotation(annotation, context)
    active = {row["car_number"]: row for row in sorted(rows, key=lambda r: r["car_number"]) if not row["withdrawn"]}
    grades = {feature(row, "grade") for row in active.values()}
    result = context | {"model_id": RULES["model"], "model_version": RULES["version"],
                        "minimum": RULES["minimum"], "maximum": RULES["maximum"],
                        "candidates": [], "score": None, "raw_sum": None,
                        "selected_car_number": None, "missing": [],
                        "bank_data_version": None, "bank_missing": None, "bank_overlap": None, "contest": None}
    if not active or grades - {"A3", None}:
        return result | {"status": "excluded", "reason": "outside_challenge"}
    if None in grades:
        return result | {"status": "unscored", "reason": "grade_unknown", "missing": ["grade"]}
    contest = annotation.get("contest")
    result.update(contest=contest, annotation_evidence=annotation.get("evidence"))
    if contest is True:
        return result | {"status": "excluded", "reason": "direct_contest_confirmed"}
    data = read_inputs(active)
    eligible = [car for car, values in data.items() if values["term"] in RULES["terms"]]
    unknown_terms = [car for car, values in data.items() if values["term"] is None]
    if not eligible and not unknown_terms:
        return result | {"status": "excluded", "reason": "no_eligible_term"}
    positions = line_positions(active)
    if positions is None:
        return result | {"status": "unscored", "reason": "line_unknown",
                         "missing": ["line"] if contest is False else ["line", "contest"]}
    leads = {car for car, (first, second, _) in positions.items() if first == car and second is not None}
    if leads.intersection(unknown_terms):
        return result | {"status": "unscored", "reason": "term_unknown", "missing": ["term"]}
    eligible = [car for car in eligible if car in leads]
    if not eligible:
        return result | {"status": "excluded", "reason": "no_eligible_lead"}
    if contest is None:
        return result | {"status": "unscored", "reason": "direct_contest_unknown", "missing": ["contest"]}
    bank = evaluate_bank(context, registry, research_bank_cutoff=research_bank_cutoff)
    common = {"bank": bank, "race_type": evaluate_race_type(annotation.get("race_type"))}
    candidates = [score_candidate(car, data, positions, common) for car in eligible]
    result.update(candidates=candidates, bank_data_version=bank["inputs"]["version"],
                  bank_missing=bank["inputs"]["missing"], bank_overlap=bank["inputs"].get("overlap", False),
                  shared_items=common)
    missing = sorted({field for c in candidates for field in c["missing"]})
    if missing:
        return result | {"status": "unscored", "reason": "candidate_comparison_incomplete", "missing": missing}
    ordered = compare_candidates(candidates, data)
    best = ordered[0]
    comparisons = [selection_inputs(candidate, data) for candidate in ordered]
    reason = "only_scored_candidate"
    if len(comparisons) > 1:
        reason = next(key for key, value in comparisons[0].items() if value != comparisons[1][key])
    return result | {"status": "scored", "score": best["score"], "selected_car_number": best["car_number"],
                     "raw_sum": best["raw_sum"], "reason": reason, "selection_order": comparisons}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--snapshot", type=Path, required=True)
    cli.add_argument("--cutoff", required=True)
    cli.add_argument("--annotation", type=Path)
    cli.add_argument("--bank-dir", type=Path, action="append", default=[])
    args = cli.parse_args()
    try:
        rows = json.loads(args.snapshot.read_text(encoding="utf-8"))
        annotation = json.loads(args.annotation.read_text(encoding="utf-8")) if args.annotation else None
        registry = load_registry([Path(__file__).with_name("banks"), *args.bank_dir])
        result = score_race(rows, args.cutoff, registry, annotation)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        cli.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
