"""KR Analytics Scoring Ver.3.0: seven models over a verified pre-race capture.

Specification: docs/scoring-v3.0.md. The audit records keep the layout of the earlier engines, so the
replay, normalization, approval and publication steps read them unchanged:
  challenge  -> the Ver.2.2 layout (candidates, selected_car_number, score, raw_sum)
  a12 / s    -> the A1/A2 layout (models{escape, makuri, sashi}, integrated)
Safety conditions are those of the earlier engines: pre-race source only, the annotation must describe
the same original, direct contest (ジカ競り) confirmed -> excluded, unknown -> unscored, a missing required
value is never read as 0 (unscored), unknown line or race type -> unscored.
Rounding: rate steps are truncated toward zero (int()), as before. Ranks are competition ranks.
"""
from fractions import Fraction
import json
from pathlib import Path
from unicodedata import normalize
from urllib.parse import parse_qsl, urlsplit

from scoring.formal import feature, snapshot_context
from scoring.v22.official.engine import audit, line_positions, measurement
from scoring.v30.banks import bank_item

HERE = Path(__file__).parent
RULES = json.loads((HERE / "rules.json").read_text(encoding="utf-8"))
VERSION = RULES["version"]
MAXIMA = RULES["maxima"]
METHODS = ("escape", "makuri", "sashi")
START_FIELDS = ("first", "second", "third", "other")


def clamp_steps(value, baseline, rule):
    """base + steps truncated toward zero, limited to [low, high]."""
    return max(rule["low"], min(rule["high"], rule["base"] + int((value - baseline) / rule["step"])))


def capped_rate(value, rule):
    """Ver.2.2 rate: base + truncated steps, step count capped at ±cap."""
    baseline, base, step, cap = rule
    return base + max(-cap, min(cap, int((value - baseline) / step)))


def ranks(data, exclude=None):
    """Competition ranks by competition score, optionally without one rider."""
    pool = {car: row for car, row in data.items() if car != exclude}
    return {car: 1 + sum(other["score"] > row["score"] for other in pool.values()) for car, row in pool.items()}


def table_points(rank, table):
    return table[rank - 1] if rank <= len(table) else 0


def size_points(size, table):
    return table["4+"] if size >= 4 else table.get(str(size), 0)


def rival_win(rivals, data, threshold, rule):
    """Only the rival with the highest win rate counts: base penalty above the threshold, then -1 per step."""
    best = max(rivals, key=lambda car: (data[car]["win"], -car), default=None)
    if best is None or data[best]["win"] <= threshold:
        return audit(0, {"car": best, "win": data[best]["win"] if best else None}, f"highest rival win > {threshold}")
    points = max(rule["cap"], rule["points"] - int((data[best]["win"] - threshold) / rule["step"]))
    return audit(points, {"car": best, "win": data[best]["win"]}, f"highest rival win > {threshold}, capped")


def read_inputs(active):
    data = {}
    for car, row in active.items():
        data[car] = {key: measurement(row, key, integer=True) for key in ("term", "mark", *METHODS)}
        data[car].update({key: measurement(row, key, percentage=True) for key in ("win", "top3")})
        data[car]["score"] = measurement(row, "score")
        finishes = [measurement(row, key, integer=True) for key in START_FIELDS]
        data[car]["starts"] = None if None in finishes else sum(finishes)
    return data


def race_type_points(label, table, prefixes=()):
    if label is None:
        return None
    value = normalize("NFKC", label).strip()
    for prefix in prefixes:
        value = value.removeprefix(prefix).strip()
    return table.get(value)


def missing_of(data, required):
    return [f"car_{car}.{key}" for car, key in sorted(required) if data[car][key] is None]


def check_source(context):
    if any(key.lower() == "pagetype" and "result" in value.lower()
           for key, value in parse_qsl(urlsplit(context["source_url"]).query)):
        raise ValueError("result view is not a pre-race source")


# ---------------------------------------------------------------- challenge

def validate_challenge_note(note, context):
    if not note:
        return {}
    if (set(note) != {"capture_id", "source_sha256", "race_type", "contest", "evidence"}
            or note["capture_id"] != context["capture_id"] or note["source_sha256"] != context["source_sha256"]
            or not isinstance(note["evidence"], str) or not note["evidence"].strip()
            or (note["contest"] is not None and type(note["contest"]) is not bool)
            or note["race_type"] is not None and not isinstance(note["race_type"], str)):
        raise ValueError("context annotation must identify the same pre-race original")
    return note


def challenge_candidate(car, data, positions, common):
    cfg = RULES["challenge"]
    _, second, main = positions[car]
    candidate = {"car_number": car, "second_car_number": second, "score": None, "items": {}, "missing": []}
    rivals = sorted(set(data) - main)
    required = {(n, k) for n in data for k in ("escape", "score")}
    required |= {(n, "win") for n in rivals} | {(n, "term") for n in rivals}
    required |= {(car, k) for k in ("starts", "top3", "win")} | {(second, k) for k in ("top3", "mark")}
    missing = missing_of(data, required) + [k for k, item in common.items() if item["points"] is None]
    if missing:
        return candidate | {"status": "unscored", "reason": "required_input_missing", "missing": missing}
    lead, two, lcfg = data[car], data[second], cfg["lead"]
    overall = ranks(data)
    without_lead = ranks(data, exclude=car)
    top_escape = max(row["escape"] for row in data.values())
    young = [n for n in rivals if data[n]["term"] in cfg["terms"]]
    leaders = [n for n in rivals if overall[n] == 1]
    items = {
        "lead_escape": audit(lcfg["escape_points"] if lead["escape"] >= lcfg["escape_minimum"] else 0,
                             lead["escape"], "escape >= minimum"),
        "lead_escape_rank": audit(lcfg["escape_leader_points"] if lead["escape"] == top_escape else 0,
                                  [lead["escape"], top_escape], "escape equals race maximum"),
        "lead_top3": audit(capped_rate(lead["top3"], lcfg["top3"]), lead["top3"], "Ver.2.2 lead top3"),
        "lead_win": audit(capped_rate(lead["win"], lcfg["win"]), lead["win"], "Ver.2.2 lead win"),
        "lead_starts": audit(lcfg["low_starts_points"] if lead["starts"] < lcfg["minimum_starts"] else 0,
                             lead["starts"], "starts < minimum"),
        "second_rank": audit(table_points(without_lead[second], cfg["second"]["rank_points"]),
                             without_lead[second], "competition rank without the lead"),
        "second_top3": audit(clamp_steps(two["top3"], cfg["second"]["top3"]["baseline"], cfg["second"]["top3"]),
                             two["top3"], "50% = 10, ±1 per 3 points, 0-20"),
        "second_mark": audit(min(two["mark"], cfg["second"]["mark_cap"]), two["mark"], "one per mark, capped"),
        "main_size": audit(size_points(len(main), cfg["main_size"]), len(main), "own line size"),
        "rival_win": rival_win(rivals, data, cfg["rival_win"]["threshold"], cfg["rival_win"]),
        "rival_rank": audit(cfg["rival_rank"] if leaders else 0, leaders, "competition rank 1 on a rival line"),
        "rival_young": audit(cfg["rival_young"] * len(young), young, "per rival of terms 125/127/129"),
        **common,
    }
    total = sum(item["points"] for item in items.values())
    if total > MAXIMA["challenge"]:
        raise ValueError("sum exceeds the model maximum")
    return candidate | {"status": "scored", "reason": "complete", "score": max(0, total), "raw_sum": total,
                        "items": items}


def score_challenge(rows, cutoff, registry, annotation=None, *, research_bank_cutoff=None):
    cfg = RULES["challenge"]
    context = snapshot_context(rows, cutoff)
    check_source(context)
    note = validate_challenge_note(annotation, context)
    active = {r["car_number"]: r for r in sorted(rows, key=lambda r: r["car_number"]) if not r["withdrawn"]}
    grades = {feature(r, "grade") for r in active.values()}
    result = context | {"model_id": "challenge_v3_0", "model_version": VERSION, "minimum": 0,
                        "maximum": MAXIMA["challenge"], "candidates": [], "score": None, "raw_sum": None,
                        "selected_car_number": None, "missing": [], "bank_data_version": None,
                        "bank_missing": None, "bank_overlap": None, "contest": None}
    if not active or grades - {*cfg["grades"], None}:
        return result | {"status": "excluded", "reason": "outside_challenge"}
    if None in grades:
        return result | {"status": "unscored", "reason": "grade_unknown", "missing": ["grade"]}
    contest = note.get("contest")
    result.update(contest=contest, annotation_evidence=note.get("evidence"))
    if contest is True:
        return result | {"status": "excluded", "reason": "direct_contest_confirmed"}
    data = read_inputs(active)
    eligible = [car for car, row in data.items() if row["term"] in cfg["terms"]]
    unknown_terms = [car for car, row in data.items() if row["term"] is None]
    if not eligible and not unknown_terms:
        return result | {"status": "excluded", "reason": "no_eligible_term"}
    positions = line_positions(active)
    if positions is None:
        return result | {"status": "unscored", "reason": "line_unknown",
                         "missing": ["line"] if contest is False else ["line", "contest"]}
    leads = {car for car, (first, second, _) in positions.items() if first == car and second is not None}
    if leads.intersection(unknown_terms):
        return result | {"status": "unscored", "reason": "term_unknown", "missing": ["term"]}
    eligible = [car for car in eligible if car in leads]  # 単騎 is never a candidate
    if not eligible:
        return result | {"status": "excluded", "reason": "no_eligible_lead"}
    if contest is None:
        return result | {"status": "unscored", "reason": "direct_contest_unknown", "missing": ["contest"]}
    bank = bank_item(context, registry, cfg["bank_method"], research_bank_cutoff=research_bank_cutoff)
    common = {"bank": bank, "race_type": audit(race_type_points(note.get("race_type"), cfg["race"], ("A級", "チャレンジ")),
                                               note.get("race_type"), "race type")}
    candidates = [challenge_candidate(car, data, positions, common) for car in eligible]
    result.update(candidates=candidates, bank_data_version=bank["inputs"]["version"],
                  bank_missing=bank["inputs"]["missing"], bank_overlap=False, shared_items=common)
    missing = sorted({field for c in candidates for field in c["missing"]})
    if missing:
        return result | {"status": "unscored", "reason": "candidate_comparison_incomplete", "missing": missing}
    order = sorted(candidates, key=lambda c: (
        -c["score"], -data[c["car_number"]]["top3"], -data[c["second_car_number"]]["top3"],
        -data[c["car_number"]]["score"], c["car_number"]))
    comparisons = [{"score": c["score"], "lead_top3": data[c["car_number"]]["top3"],
                    "second_top3": data[c["second_car_number"]]["top3"],
                    "lead_competition_score": data[c["car_number"]]["score"], "car_number": c["car_number"]}
                   for c in order]
    reason = "only_scored_candidate"
    if len(comparisons) > 1:
        reason = next(key for key, value in comparisons[0].items() if value != comparisons[1][key])
    best = order[0]
    return result | {"status": "scored", "score": best["score"], "selected_car_number": best["car_number"],
                     "raw_sum": best["raw_sum"], "reason": reason, "selection_order": comparisons}


# ---------------------------------------------------------------- A / S divisions

def sashi_win(value, table):
    return next((points for threshold, points in table if value >= threshold), 0)


def eligibility(car, method, data, positions, groups):
    """(lead, second, main, checks, reason, missing). Candidate: lead for escape/makuri, second for sashi."""
    shared = RULES["shared"]
    first, second, main = positions[car]
    position_ok = car == (second if method == "sashi" else first) and len(main) >= 2  # 単騎 excluded
    rivals = sorted(len(g) for g in groups if g != main)
    checks = {"main_size": len(main), "candidate_slot_matches": position_ok, "method_count": data[car][method],
              "rival_sizes": rivals, "front_support": None}
    if not position_ok:
        return first, second, main, checks, "wrong_position_or_short_line", []
    missing = []
    if method == "sashi":
        support = {key: data[first][key] for key in ("escape", "makuri")}
        checks["front_support"] = support
        if not any(v is not None and v >= shared["sashi_front_minimum"] for v in support.values()):
            missing = [f"car_{first}.{k}" for k, v in support.items() if v is None]
            if not missing:
                return first, second, main, checks, "front_method_below_minimum", []
    count = data[car][method]
    if count is not None and count < shared["method_minimum"]:
        return first, second, main, checks, "method_below_minimum", []
    if count is None:
        missing.append(f"car_{car}.{method}")
    return first, second, main, checks, ("eligibility_unknown" if missing else None), missing


def division_items(method, cfg, data, lead, second, main, groups, bank, stage):
    shared = RULES["shared"]
    rivals = sorted(set(data) - main)
    overall, without_lead = ranks(data), ranks(data, exclude=lead)
    candidate = second if method == "sashi" else lead
    most = max(row[method] for row in data.values())
    front, back = data[lead], data[second]
    if method == "sashi":
        front_win = audit(sashi_win(front["win"], cfg["sashi_win"]), front["win"], "sashi model win table")
        back_win = audit(sashi_win(back["win"], cfg["sashi_win"]), back["win"], "sashi model win table")
    else:
        points = 0 if front["win"] < cfg["lead_win_floor"] else clamp_steps(front["win"], cfg["lead_win"], shared["lead_win"])
        front_win = audit(points, front["win"], f"{cfg['lead_win']}% = 5, ±1 per 5 points, 0 below {cfg['lead_win_floor']}%")
        back_win = None
    longest = max((len(g) for g in groups if g != main), default=0)
    rival_table = shared["rival_size"][method]
    items = {
        "method_most": audit(shared["method_most"] if data[candidate][method] == most else 0,
                             [data[candidate][method], most], f"{method} count equals race maximum"),
        "lead_top3": audit(clamp_steps(front["top3"], cfg["lead_top3"], shared["lead_top3"]), front["top3"],
                           f"{cfg['lead_top3']}% = 10, ±1 per 5 points, 0-15"),
        "lead_win": front_win,
        "lead_rank": audit(table_points(overall[lead], shared["lead_rank"]), overall[lead], "competition rank"),
        "lead_score_bonus": audit(shared["score_bonus"] if front["score"] >= cfg["score_threshold"] else 0,
                                  front["score"], f"competition score >= {cfg['score_threshold']}"),
        "second_rank": audit(table_points(without_lead[second], shared["second_rank"]), without_lead[second],
                             "competition rank without the lead"),
        "second_top3": audit(clamp_steps(back["top3"], cfg["second_top3"], shared["second_top3"]), back["top3"],
                             f"{cfg['second_top3']}% = 5, ±1 per 3 points, 0-15"),
        "second_score_bonus": audit(shared["score_bonus"] if back["score"] >= cfg["score_threshold"] else 0,
                                    back["score"], f"competition score >= {cfg['score_threshold']}"),
        "main_size": audit(size_points(len(main), shared["main_size"][method]), len(main), "own line size"),
        "rival_size": audit(size_points(longest, rival_table) if rival_table and longest >= 3 else 0, longest,
                            "longest rival line"),
        "rival_win": rival_win(rivals, data, cfg["rival_win_threshold"], shared["rival_win"]),
        "rival_rank": audit(shared["rival_rank"] if any(overall[n] == 1 for n in rivals) else 0,
                            [n for n in rivals if overall[n] == 1], "competition rank 1 on a rival line"),
        "bank": bank, "race_type": stage,
    }
    if back_win is not None:
        items["second_win"] = back_win
    return items


def evaluate_model(division, method, data, positions, groups, bank, stage):
    cfg = RULES["divisions"][division]
    model = f"{division}_{method}"
    entries = []
    for car in data:
        first, second, main, observed, reason, missing = eligibility(car, method, data, positions, groups)
        partner = first if method == "sashi" else second
        entry = {"lead": car, "partner": partner, "score": None, "raw_sum": None, "items": {},
                 "eligibility": observed, "missing": missing}
        entries.append(entry)
        if reason:
            entry.update(status="unscored" if missing else "excluded", reason=reason)
            continue
        required = {(n, k) for n in data for k in ("score", "win", method)}
        required |= {(first, "top3"), (second, "top3")}
        missing.extend(missing_of(data, required))
        missing.extend(k for k, v in (("bank", bank["points"]), ("race_type", stage["points"])) if v is None)
        if missing:
            entry.update(status="unscored", reason="required_input_missing")
            continue
        items = division_items(method, cfg, data, first, second, main, groups, bank, stage)
        raw = sum(item["points"] for item in items.values())
        if raw > MAXIMA[model]:
            raise ValueError("sum exceeds the model maximum")
        entry.update(status="scored", reason="lower_candidate", score=max(0, raw), raw_sum=raw, items=items)
    if any(e["status"] == "unscored" for e in entries):
        return {"status": "unscored", "reason": "candidate_comparison_incomplete", "winner": None, "candidates": entries}
    scored = [e for e in entries if e["status"] == "scored"]
    if not scored:
        return {"status": "excluded", "reason": "no_eligible_candidate", "winner": None, "candidates": entries}
    winner = max(scored, key=lambda e: (e["score"], data[e["lead"]]["top3"], data[e["partner"]]["top3"],
                                         data[e["lead"]]["score"], -e["lead"]))
    winner["reason"] = "model_winner"
    return {"status": "scored", "reason": "model_winner", "winner": winner, "candidates": entries}


def normalized(division, method, score):
    return Fraction(100 * max(0, score), MAXIMA[f"{division}_{method}"])


def integrate(division, models):
    """Highest 100-point score across the three models (maxima differ: 115 / 105 / 110)."""
    decisions = {m: state.get("reason") for m, state in models.items()}
    if any(state["status"] == "unscored" for state in models.values()):
        decisions.update({m: "comparison_held" for m, s in models.items() if s["status"] == "scored"})
        return {"status": "unscored", "reason": "model_comparison_incomplete", "winner": None, "models": [],
                "model_decisions": decisions}
    winners = {m: s["winner"] for m, s in models.items() if s["status"] == "scored"}
    if not winners:
        return {"status": "excluded", "reason": "no_eligible_model", "winner": None, "models": [],
                "model_decisions": decisions}
    values = {m: normalized(division, m, w["score"]) for m, w in winners.items()}
    best = max(values.values())
    names = [m for m in METHODS if m in values and values[m] == best]
    decisions.update({m: "lower_model_score" for m in winners if m not in names})
    if len({frozenset((winners[m]["lead"], winners[m]["partner"])) for m in names}) > 1:
        decisions.update(dict.fromkeys(names, "top_models_have_different_pairs"))
        return {"status": "rejected", "reason": "top_models_have_different_pairs", "winner": None, "models": names,
                "model_decisions": decisions}
    decisions.update(dict.fromkeys(names, "selected"))
    return {"status": "scored", "reason": "same_pair_tie" if len(names) > 1 else "highest_model",
            "winner": winners[names[0]], "models": names, "representative": names[0], "model_decisions": decisions,
            "normalized": {m: f"{v.numerator}/{v.denominator}" for m, v in values.items()}}


def score_division(division, rows, cutoff, registry, annotation=None, *, research_bank_cutoff=None):
    cfg = RULES["divisions"][division]
    context = snapshot_context(rows, cutoff)
    check_source(context)
    note = annotation or {}
    if note and (set(note) != {"capture_id", "source_sha256", "meeting", "race_type", "contest", "evidence"}
                 or any(note[f] != context[f] for f in ("capture_id", "source_sha256"))
                 or (note["contest"] is not None and type(note["contest"]) is not bool)
                 or any(note[k] is not None and not isinstance(note[k], str) for k in ("meeting", "race_type"))
                 or not isinstance(note["evidence"], str) or not note["evidence"].strip()):
        raise ValueError("annotation must describe the same pre-race original")
    active = {r["car_number"]: r for r in sorted(rows, key=lambda r: r["car_number"]) if not r["withdrawn"]}
    grades = {feature(r, "grade") for r in active.values()}
    meeting = note.get("meeting")
    stage_points = race_type_points(note.get("race_type"), RULES["shared"]["race"], (cfg["grade_prefix"],))
    out = context | {"model_version": VERSION, "annotation": note}
    reason, status, positions = None, "excluded", None
    if not active or grades - {*cfg["grades"], None} or (meeting and meeting not in cfg["meetings"]):
        reason = f"outside_{division}_scope"
    elif None in grades or not meeting:
        reason, status = "grade_or_meeting_unknown", "unscored"
    elif note.get("contest") is True:
        reason = "direct_contest_confirmed"
    else:
        positions = line_positions(active)
        if positions is None:
            reason, status = "line_unknown", "unscored"
        elif len({info[2] for info in positions.values()}) < 2:
            reason = "no_rival_line"
        elif note.get("contest") is None:
            reason, status = "direct_contest_unknown", "unscored"
        elif stage_points is None:
            reason, status = "race_type_unknown", "unscored"
    if reason:
        held = {"status": status, "reason": reason, "winner": None}
        return out | {"models": {m: held | {"candidates": []} for m in METHODS},
                      "integrated": held | {"models": [], "model_decisions": dict.fromkeys(METHODS, reason)}}
    groups = {info[2] for info in positions.values()}
    data = read_inputs(active)
    stage = audit(stage_points, note.get("race_type"), "race type")
    models = {m: evaluate_model(division, m, data, positions, groups,
                                bank_item(context, registry, m, research_bank_cutoff=research_bank_cutoff), stage)
              for m in METHODS}
    return out | {"models": models, "integrated": integrate(division, models)}
