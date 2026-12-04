"""A3 Ver.2.2 audit. Formal scoring is held until its specification is supplied."""
import json
from pathlib import Path

from challenge import evaluate
from provenance import timestamp
from scoring.formal import feature, snapshot_context

CONFIG = Path(__file__).with_name("config.json")
ROOT = CONFIG.parents[2]


def load_config():
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    if (config["approval_status"] != "blocked" or config["approved_rules"] is not None
            or config["approved_maximum"] is not None):
        raise ValueError("This revision has no approved Ver.2.2 scoring rules")
    rules = json.loads((ROOT / config["research_rules"]).read_text(encoding="utf-8"))
    if rules["provisional"] is not True or rules["aggregation"]["allow_final"] is not False:
        raise ValueError("Expected the existing research-only rules")
    return config, rules


def item(config, key, inputs, research=None, formula=None):
    return {
        "item": key, "inputs": inputs, "condition": config["items"][key],
        "status": "unconfirmed", "points": None,
        "research": research, "research_formula": formula,
    }


def observed(row, field):
    value = feature(row, field)
    return float(value) if value is not None and not isinstance(value, str) else value


def extract_candidates(rows, config, rules):
    # Active A3 cars are inspected individually. The research escape check is
    # recorded for each car without selecting eligible official candidates.
    inspections = []
    for row in sorted(rows, key=lambda row: row["car_number"]):
        if row["withdrawn"] or observed(row, "grade") != "A3":
            continue
        escape = observed(row, "escape")
        check = evaluate({"escape": escape}, rules=rules)["checks"]["lead_escape"]
        audit = item(config, "lead_escape", {"escape": escape}, check,
                     f"escape >= {rules['minimum_escape']}")
        inspections.append((row, audit))
    return inspections


def evaluate_rider(row, config, rules, role):
    values = {field: observed(row, field) for field in ("top3", "win", "score_rank")}
    if role == "lead":
        keys = {"lead_top3": "top3", "lead_win": "win"}
        checks = evaluate({"top3": values["top3"], "win": values["win"]}, rules=rules)["checks"]
    else:
        keys = {"second_top3": "top3", "second_rank": "score_rank"}
        checks = evaluate({}, {"top3": values["top3"], "rank": values["score_rank"]}, rules)["checks"]
    results = []
    for key, field in keys.items():
        if key == "second_rank":
            formula = json.dumps(rules["second_rank_points"], sort_keys=True)
        else:
            p = rules["metrics"][key]
            step = f"{p['base']} + clamp(trunc((x - {p['threshold']}) / {p['step']}), {p['min_adjust']}, {p['max_adjust']})"
            formula = f"0 if x < {p['threshold']}; otherwise {step}" if role == "lead" else step
        results.append(item(config, key, {field: values[field]}, checks[key], formula))
    return results


def evaluate_lead(row, config, rules):
    return evaluate_rider(row, config, rules, "lead")


def evaluate_second(row, config, rules):
    # The rider's value if acting as second. This does not assign a line role.
    return evaluate_rider(row, config, rules, "second")


def evaluate_line(row, config):
    inputs = {"published_line_position": observed(row, "line")}
    return [item(config, key, inputs) for key in ("main_size", "solo", "contest")]


def evaluate_rivals(row, config):
    inputs = {"published_line_position": observed(row, "line")}
    return [item(config, key, inputs) for key in
            ("rival_escape_max", "rival_rank_first", "rival_win", "other_young_count")]


def evaluate_bank(context, banks, config):
    cutoff = timestamp(context["cutoff"])
    matching = [b for b in banks if b["bank_code"] == context["venue_code"] and b["group"] == "challenge"]
    usable = [b for b in matching if timestamp(b["available_at"]) <= cutoff
              and b["period_end"] < context["race_date"] and b["statistics_status"] == "complete"]
    if usable:
        latest = max(timestamp(b["available_at"]) for b in usable)
        usable = [b for b in usable if timestamp(b["available_at"]) == latest]
    selected = usable[0] if len(usable) == 1 else None
    state = "available" if selected else "ambiguous" if usable else "unavailable_at_cutoff"
    return item(config, "bank", {"venue_code": context["venue_code"], "availability": state,
                                "snapshot": selected})


def evaluate_race_type(context, config, race_type=None):
    return item(config, "race_type", {"race_date": context["race_date"], "race_type": race_type})


def calculate_total(items, config):
    return item(config, "total", {"provisional_maximum": config["requested_provisional_maximum"],
                                  "unresolved_components": [record["item"] for record in items
                                                            if record["status"] == "unconfirmed"]})


def compare_candidates(candidates, config):
    return item(config, "comparison", {"inspected_car_numbers": [c["car_number"] for c in candidates],
                                       "selected_car_numbers": []})


def score_race(rows, cutoff, banks, config, rules):
    context = snapshot_context(rows, cutoff)
    active = [row for row in rows if not row["withdrawn"]]
    if not active or any(observed(row, "grade") != "A3" for row in active):
        raise ValueError("expected an A3-only active field")
    race_items = [evaluate_bank(context, banks, config), evaluate_race_type(context, config)]
    candidates = []
    for row, check in extract_candidates(rows, config, rules):
        records = [check, *evaluate_lead(row, config, rules), *evaluate_second(row, config, rules),
                   *evaluate_line(row, config), *evaluate_rivals(row, config)]
        records.append(calculate_total([*records, *race_items], config))
        candidates.append({"car_number": row["car_number"], "items": records})
    return {**context, "score": None, "status": "held", "candidates": candidates,
            "race_items": [*race_items, compare_candidates(candidates, config)]}
