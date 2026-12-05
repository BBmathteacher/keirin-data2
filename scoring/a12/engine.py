"""Formal A1/A2 three-model scoring over a verified pre-race capture."""
import argparse
from datetime import date
import json
from pathlib import Path
from unicodedata import normalize
from urllib.parse import parse_qsl, urlsplit

from provenance import timestamp
from scoring.formal import feature, snapshot_context
from scoring.v22.official.banks import bank_adjustment, load_registry
from scoring.v22.official.engine import audit, line_positions, measurement, rate

HERE = Path(__file__).parent
RULES = json.loads((HERE / "rules.json").read_text(encoding="utf-8"))
MODELS = tuple(RULES["models"])
FIELDS = ("score", "win", "top3", *MODELS)


def phase_points(label, *, rules=RULES):
    if label is None:
        return None
    value = normalize("NFKC", label).strip().removeprefix(rules.get("grade_prefix", "A級")).strip()
    return rules["rounds"].get(value)


def field_data(active):
    return {car: {key: measurement(row, key, integer=key in MODELS, percentage=key in ("win", "top3"))
                  for key in FIELDS} for car, row in active.items()}


def bank_score(context, registry, model, *, rules=RULES, research_bank_cutoff=None):
    cutoff = timestamp(research_bank_cutoff or context["cutoff"])
    day = date.fromisoformat(context["race_date"])
    usable = [(date.fromisoformat(v["period_end"]), timestamp(v["available_at"]), v)
              for v in registry if timestamp(v["available_at"]) <= cutoff
              and date.fromisoformat(v["period_end"]) < day]
    if not usable:
        return audit(0, {"version": None, "missing": True, "overlap": False}, "bank_unavailable_at_cutoff")
    latest = max((end, received) for end, received, _ in usable)
    versions = [item for end, received, item in usable if (end, received) == latest]
    if len(versions) != 1:
        return audit(None, {"version": None, "missing": True, "overlap": False}, "ambiguous_bank_version")
    version = versions[0]
    row = version["methods"][model].get(context["venue_code"])
    if row is None:
        return audit(0, {"version": version["version"], "missing": True, "overlap": False}, "venue_unavailable")
    points, overlap = bank_adjustment(row, rules["bank"])
    if row["points"] != points or row["overlap"] != overlap:
        raise ValueError("bank artifact disagrees with A1/A2 rules")
    return audit(points, {"version": version["version"], "missing": False, "overlap": overlap,
                          "rank": row["rank"], "bottom_rank": row["bottom_rank"],
                          "available_at": version["available_at"]},
                 "bank_rank_overlap_neutralized" if overlap else "bank_competition_rank")


def rank_points(rank, values, default=0):
    return values[rank-1] if rank <= len(values) else default


def rider_items(lead, partner, lead_rank, partner_rank, *, rules=RULES):
    items = {}
    for field, rule in rules["lead_rate"].items():
        points = rate(lead[field], rule) if lead[field] >= rule[0] else 0
        items[f"lead_{field}"] = audit(points, lead[field], "threshold and capped three-point steps")
    for prefix, values, rank, table, default in (
        ("lead", lead, lead_rank, rules["lead_rank"], 0),
        ("partner", partner, partner_rank, rules["partner_rank"], rules["partner_other_rank"]),
    ):
        items[f"{prefix}_rank"] = audit(rank_points(rank, table, default), rank, "competition rank")
        score = values["score"]
        items[f"{prefix}_score_bonus"] = audit(rules["score_bonus"] if score >= rules["score_threshold"] else 0,
                                                score, f"competition score >= {rules['score_threshold']}")
    items["partner_top3"] = audit(rate(partner["top3"], rules["partner_top3"]),
                                   partner["top3"], "signed capped three-point steps")
    return items


def line_items(model, main, rivals, sizes, data, ranks, lead, partner, *, rules=RULES):
    cfg = rules["models"][model]
    highest = max(row["win"] for row in data.values())
    matches = {car: data[car]["win"] for car in rivals
               if data[car]["win"] == highest or data[car]["win"] > rules["rival_win_threshold"]}
    extras = {car: min(rules["rival_win_cap"], max(0, int((win - rules["rival_win_threshold"])
                                                        / rules["rival_win_step"])))
              for car, win in matches.items()}
    leaders = [car for car in rivals if ranks[car] == 1]
    method = cfg.get("rival_method")
    method_hits = [car for car in rivals if data[car][method] >= rules["rival_method_threshold"]] if method else []
    return {
        "pair_rank": audit(rules["pair_bonus"] if {ranks[lead], ranks[partner]} == {1, 2} else 0,
                           [ranks[lead], ranks[partner]], "ranks 1 and 2 in either order"),
        "main_size": audit(rules["four_plus_bonus"] if len(main) >= 4 else 0, len(main), "main size >= 4"),
        "rival_rank": audit(rules["rival_rank"] if leaders else 0, leaders, "any rival rank == 1"),
        "rival_win": audit(rules["rival_win"] * len(matches), matches, f"race maximum or above {rules['rival_win_threshold']} once per car"),
        "rival_win_extra": audit(-sum(extras.values()), extras, "per qualifying car capped at 5"),
        "rival_method": audit(rules["rival_method"] * len(method_hits), method_hits, method),
        "rival_three": audit(cfg.get("rival_three", 0) if 3 in sizes else 0, sizes, "any rival line size == 3"),
    }


def eligibility(car, model, data, positions, groups, *, rules=RULES):
    cfg = rules["models"][model]
    first, second, main = positions[car]
    partner = first if cfg["position"] == 2 else second
    slot = second if cfg["position"] == 2 else first
    other_sizes = sorted(len(group) for group in groups if group != main)
    checks = {"main_size": len(main), "candidate_slot_matches": car == slot,
              "method_count": data[car][model], "rival_sizes": other_sizes, "partner_support": None}
    if car != slot or len(main) < cfg["main_min"]:
        return partner, main, other_sizes, checks, "wrong_position_or_short_line", []
    if cfg.get("rival_max") and max(other_sizes, default=0) > cfg["rival_max"]:
        return partner, main, other_sizes, checks, "rival_line_too_long", []
    minimum = cfg.get("partner_min")
    missing = []
    count = data[car][model]
    if minimum is not None:
        rates = {key: data[partner][key] for key in ("escape", "makuri")}
        checks["partner_support"] = rates
        if not any(value is not None and value >= minimum for value in rates.values()):
            missing.extend(f"car_{partner}.{key}" for key, value in rates.items() if value is None)
            if not missing:
                return partner, main, other_sizes, checks, "partner_method_below_minimum", []
    if count is not None and count < cfg["minimum"]:
        return partner, main, other_sizes, checks, "method_below_minimum", []
    if count is None:
        missing.append(f"car_{car}.{model}")
    return partner, main, other_sizes, checks, ("eligibility_unknown" if missing else None), missing


def evaluate_model(model, data, positions, groups, bank, stage, *, rules=RULES):
    cfg = rules["models"][model]
    entries = []
    for car in data:
        partner, main, sizes, observed, reason, missing = eligibility(car, model, data, positions, groups, rules=rules)
        entry = {"lead": car, "partner": partner, "score": None, "raw_sum": None, "items": {},
                 "eligibility": observed, "missing": missing}
        entries.append(entry)
        if reason:
            entry.update(status="unscored" if missing else "excluded", reason=reason)
            continue
        rivals = sorted(set(data) - main)
        required = {(n, "score") for n in data} | {(n, "win") for n in data}
        required |= {(car, "top3"), (partner, "top3")}
        if cfg.get("rival_method"):
            required |= {(n, cfg["rival_method"]) for n in rivals}
        missing.extend(f"car_{n}.{key}" for n, key in sorted(required) if data[n][key] is None)
        missing.extend(key for key, value in (("bank", bank["points"]), ("race_type", stage["points"])) if value is None)
        if missing:
            entry.update(status="unscored", reason="required_input_missing")
            continue
        ranks = {n: 1 + sum(other["score"] > row["score"] for other in data.values()) for n, row in data.items()}
        items = rider_items(data[car], data[partner], ranks[car], ranks[partner], rules=rules)
        items.update(line_items(model, main, rivals, sizes, data, ranks, car, partner, rules=rules), bank=bank, race_type=stage)
        raw = sum(item["points"] for item in items.values())
        entry.update(status="scored", reason="lower_candidate", score=max(0, raw), raw_sum=raw, items=items)

    if any(entry["status"] == "unscored" for entry in entries):
        return {"status": "unscored", "reason": "candidate_comparison_incomplete", "winner": None, "candidates": entries}
    scored = [entry for entry in entries if entry["status"] == "scored"]
    if not scored:
        return {"status": "excluded", "reason": "no_eligible_candidate", "winner": None, "candidates": entries}
    winner = max(scored, key=lambda e: (e["score"], data[e["lead"]]["top3"], data[e["partner"]]["top3"],
                                         data[e["lead"]]["score"], -e["lead"]))
    winner["reason"] = "model_winner"
    return {"status": "scored", "reason": "model_winner", "winner": winner, "candidates": entries}


def integrate(models):
    decisions = {model: state.get("reason") for model, state in models.items()}
    if any(value["status"] == "unscored" for value in models.values()):
        decisions.update({model: "comparison_held" for model, state in models.items()
                          if state["status"] == "scored"})
        return {"status": "unscored", "reason": "model_comparison_incomplete",
                "winner": None, "models": [], "model_decisions": decisions}
    winners = {model: data["winner"] for model, data in models.items() if data["status"] == "scored"}
    if not winners:
        return {"status": "excluded", "reason": "no_eligible_model",
                "winner": None, "models": [], "model_decisions": decisions}
    best = max(w["score"] for w in winners.values())
    names = [model for model in MODELS if model in winners and winners[model]["score"] == best]
    pairs = {frozenset((winners[m]["lead"], winners[m]["partner"])) for m in names}
    decisions.update({model: "lower_model_score" for model in winners if model not in names})
    if len(pairs) > 1:
        decisions.update(dict.fromkeys(names, "top_models_have_different_pairs"))
        return {"status": "rejected", "reason": "top_models_have_different_pairs",
                "winner": None, "models": names, "model_decisions": decisions}
    rep = names[0]
    decisions.update(dict.fromkeys(names, "selected"))
    return {"status": "scored", "reason": "same_pair_tie" if len(names) > 1 else "highest_model",
            "winner": winners[rep], "models": names, "representative": rep, "model_decisions": decisions}


def score_race(rows, cutoff, registry, annotation=None, *, rules=RULES, research_bank_cutoff=None):
    context = snapshot_context(rows, cutoff)
    if any(key.lower() == "pagetype" and "result" in value.lower()
           for key, value in parse_qsl(urlsplit(context["source_url"]).query)):
        raise ValueError("result view is not a pre-race source")
    note = annotation or {}
    if note and (set(note) != {"capture_id", "source_sha256", "meeting", "race_type", "contest", "evidence"}
                 or any(note[field] != context[field] for field in ("capture_id", "source_sha256"))
                 or (note["contest"] is not None and type(note["contest"]) is not bool)
                 or any(note[k] is not None and not isinstance(note[k], str) for k in ("meeting", "race_type"))
                 or not isinstance(note["evidence"], str) or not note["evidence"].strip()):
        raise ValueError("annotation must describe the same pre-race original")
    active = {row["car_number"]: row for row in sorted(rows, key=lambda row: row["car_number"]) if not row["withdrawn"]}
    grades = {feature(row, "grade") for row in active.values()}
    meeting = note.get("meeting")
    round_points = phase_points(note.get("race_type"), rules=rules)
    out = context | {"model_version": rules["version"], "annotation": note}
    reason, status = None, "excluded"
    if not active or grades - {*rules["grades"], None} or (meeting and meeting not in rules["meetings"]):
        reason = rules.get("outside_reason", "outside_a12_f1_f2")
    elif None in grades or not meeting:
        reason, status = "grade_or_meeting_unknown", "unscored"
    elif note.get("contest") is True:
        reason = "direct_contest_confirmed"
    else:
        positions = line_positions(active)
        if positions is None:
            reason, status = "line_unknown", "unscored"
        else:
            groups = set(info[2] for info in positions.values())
            if len(groups) < 2:
                reason = "no_rival_line"
            elif note.get("contest") is None:
                reason, status = "direct_contest_unknown", "unscored"
            elif round_points is None:
                reason, status = "race_type_unknown", "unscored"
    if reason:
        held = {"status": status, "reason": reason, "winner": None}
        return out | {"models": {model: held | {"candidates": []} for model in MODELS},
                      "integrated": held | {"models": [], "model_decisions": dict.fromkeys(MODELS, reason)}}
    data = field_data(active)
    round_item = audit(round_points, note.get("race_type"), "approved race phase")
    models = {}
    for model in MODELS:
        bank = bank_score(context, registry, model, rules=rules, research_bank_cutoff=research_bank_cutoff)
        models[model] = evaluate_model(model, data, positions, groups, bank, round_item, rules=rules)
    return out | {"models": models, "integrated": integrate(models)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--annotation", required=True, type=Path)
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--bank-dir", action="append", default=[], type=Path)
    args = parser.parse_args()
    rows = json.loads(args.snapshot.read_text(encoding="utf-8"))
    note = json.loads(args.annotation.read_text(encoding="utf-8"))
    print(json.dumps(score_race(rows, args.cutoff, load_registry([HERE / "banks", *args.bank_dir]), note),
                     ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
