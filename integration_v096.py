"""Ver.0.96 unified seven-model research evaluator.

Combines the existing challenge evaluator with the six A/S F1 model evaluators.
This is a research-only integration: missing or undocumented scoring rules stay
unresolved, and no final score/rank or betting recommendation is produced.
"""
from __future__ import annotations

from challenge import evaluate_v05 as evaluate_challenge
from model_rules import models_for
from scoring_engine import evaluate_model
from context_scoring import evaluate_context


def evaluate_grade(grade, lead, partner=None, *, line=None, bank=None,
                   race_type=None, meeting="F1", config=None):
    """Evaluate every applicable model for one candidate.

    A3 routes to the legacy challenge evaluator. A1/A2 and S1/S2/SS route to
    the three F1 scenario models. Unsupported grades/meetings are explicit.
    """
    model_ids = models_for(grade, meeting)
    if not model_ids:
        return {
            "version": "0.96",
            "grade": grade,
            "meeting": meeting,
            "status": "out_of_scope",
            "models": {},
            "final_score_allowed": False,
        }

    if grade == "A3":
        result = evaluate_challenge(
            lead,
            second=partner,
            line=line,
            context={"bank": (bank or {}).get("name"),
                     "race_type": race_type},
        )
        return {
            "version": "0.96",
            "grade": grade,
            "meeting": meeting,
            "status": result.get("status", "research_only"),
            "models": {"challenge_escape": result},
            "final_score_allowed": False,
            "note": "Challenge model retained from existing evaluator; "
                    "unresolved rules remain unresolved.",
        }

    models = {}
    for model_id in model_ids:
        lead_result = evaluate_model(
            model_id, lead, partner, meeting=meeting, config=config
        )
        context_result = evaluate_context(
            model_id, partner=partner, line=line, bank=bank,
            race_type=race_type,
        )
        known_context_points = context_result["line"]["known_points"]
        known_lead_points = lead_result.get("known_lead_subtotal", 0)
        known_total = known_lead_points + (
            known_context_points if known_context_points is not None else 0
        )
        unresolved = list(lead_result.get("unresolved_conditions", []))
        for section in ("partner", "line", "bank", "race_type"):
            if context_result[section].get("status") != "resolved":
                unresolved.append(section)
        models[model_id] = {
            "lead": lead_result,
            "context": context_result,
            "known_points_only": known_total,
            "unresolved": sorted(set(unresolved)),
            "score": None,
            "rank": None,
            "final_score_allowed": False,
            "status": "research_partial",
        }

    return {
        "version": "0.96",
        "grade": grade,
        "meeting": meeting,
        "status": "research_partial",
        "models": models,
        "model_count": len(models),
        "final_score_allowed": False,
        "note": "Known points are partial evidence only; not a final score.",
    }


def evaluate_seven_models(challenge_case, a_case, s_case):
    """Convenience integration entry point for the seven configured models."""
    return {
        "challenge": evaluate_grade("A3", **challenge_case),
        "a_class_f1": evaluate_grade("A1", **a_case, meeting="F1"),
        "s_class_f1": evaluate_grade("S1", **s_case, meeting="F1"),
        "version": "0.96",
        "configured_model_count": 7,
        "final_score_allowed": False,
    }
