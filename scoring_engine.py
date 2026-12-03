"""Ver.0.94 research scoring engine.

Implements only explicitly specified full-condition lead-role points for the six
A/S F1 models. Unspecified partial points and partner/line/bank/race components
remain unresolved; no final score or rank is produced.
"""
from __future__ import annotations
import json
from pathlib import Path
from math import isfinite
from model_rules import load_models, models_for

METHOD_FIELDS = {"escape": "escape", "makuri": "makuri", "sashi": "sashi"}


def _number(data, key, *, integer=False, maximum=None):
    value = data.get(key)
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value < 0:
        raise ValueError(key)
    if maximum is not None and value > maximum:
        raise ValueError(key)
    if integer and int(value) != value:
        raise ValueError(key)
    return int(value) if integer else float(value)


def evaluate_model(model_id, lead, partner=None, *, meeting="F1", config=None):
    """Evaluate known lead-role full conditions for one A/S F1 model.

    Returns research-only known subtotal. It deliberately does not infer
    unspecified partial scores, partner scores, opponent strength or context.
    """
    config = config if config is not None else load_models()
    models = config["models"]
    if model_id not in models:
        raise ValueError("unknown model_id")
    if model_id == "challenge_escape":
        raise ValueError("challenge model uses challenge.evaluate_v05")
    rule = models[model_id]
    if meeting != "F1":
        return {"model": model_id, "status": "out_of_scope", "known_subtotal": None,
                "score": None, "rank": None, "components": {}, "unresolved": list(rule["unresolved"])}
    if not isinstance(lead, dict):
        raise ValueError("lead")
    partner = partner or {}
    cond = rule["lead_full_conditions"]
    method = cond["dominant_method"]["method"]
    counts = {k: _number(lead, k, integer=True) for k in ("escape", "makuri", "sashi", "mark")}
    race_field = cond["race_first"]["field"]
    race_count = _number(lead, race_field, integer=True)
    win = _number(lead, "win", maximum=100)
    top3 = _number(lead, "top3", maximum=100)
    score_rank = _number(lead, "score_rank", integer=True)
    if score_rank == 0:
        raise ValueError("score_rank")

    components = {}
    # A condition is scored only when its documented full threshold is met.
    # Below-threshold values remain unresolved because the source PDF does not
    # define partial scoring; they are not silently converted to zero.
    method_count = counts[method]
    method_dominant = None
    if method_count is not None and all(v is not None for v in counts.values()):
        max_count = max(counts.values())
        method_dominant = method_count == max_count and list(counts.values()).count(max_count) == 1
    min_method = cond["dominant_method"]["minimum"]
    method_points = cond["dominant_method"]["points"] if method_dominant is True and method_count >= min_method else None
    components["dominant_method"] = {"value": method_count, "dominant": method_dominant,
                                     "threshold": min_method, "points": method_points}

    # Rank field is explicit: <field>_rank=1 means highest count in this race.
    rank_value = _number(lead, f"{race_field}_rank", integer=True)
    first_points = cond["race_first"]["points"] if race_count is not None and rank_value == 1 else None
    components["race_first"] = {"field": race_field, "value": race_count, "rank": rank_value,
                                 "points": first_points}

    win_min = cond["win"]["minimum"]
    win_points = cond["win"]["points"] if win is not None and win >= win_min else None
    components["win"] = {"value": win, "threshold": win_min, "points": win_points}
    top3_min = cond["top3"]["minimum"]
    top3_points = cond["top3"]["points"] if top3 is not None and top3 >= top3_min else None
    components["top3"] = {"value": top3, "threshold": top3_min, "points": top3_points}
    rank_points = cond["score_rank_first"] if score_rank == 1 else None
    components["score_rank_first"] = {"value": score_rank, "points": rank_points}

    missing = [k for k, v in components.items() if v["value"] is None and k != "race_first"]
    if components["race_first"]["value"] is None or components["race_first"]["rank"] is None:
        missing.append("race_first")
    unresolved_conditions = [k for k, v in components.items() if v["points"] is None]
    known = sum(v["points"] for v in components.values() if v["points"] is not None)
    return {
        "version": config["version"], "model": model_id, "meeting": meeting,
        "status": "research_partial" if unresolved_conditions else "research_lead_conditions_met",
        "components": components, "known_lead_subtotal": known,
        "missing_inputs": sorted(set(missing)),
        "unresolved_conditions": unresolved_conditions,
        "unresolved": list(rule["unresolved"]),
        "partner_received": bool(partner), "partner_scoring": "not_implemented_source_incomplete",
        "score": None, "rank": None, "final_score_allowed": False
    }


def evaluate_all(grade, lead, partner=None, *, meeting="F1", config=None):
    """Run all in-scope A/S scenarios for a rider/line lead candidate."""
    config = config if config is not None else load_models()
    ids = models_for(grade, meeting)
    return {mid: evaluate_model(mid, lead, partner, meeting=meeting, config=config) for mid in ids}
