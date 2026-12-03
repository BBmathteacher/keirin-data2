"""Observed inputs and decision evidence for the research models."""
from collections import Counter
from decimal import Decimal, InvalidOperation

from audit_v06 import RATE_FIELDS, check_rate
RACE_METRICS = {"score": "score_rank", "B": "B_rank", "makuri": "makuri_rank",
                "sashi": "sashi_rank"}
DECISION_COUNTS = ("escape", "makuri", "sashi", "mark")


def source(row):
    return {"url": row.get("source_url"), "captured_at": row.get("captured_at"),
            "scheduled_start": row.get("start_at"), "snapshot_status": row["source_status"],
            "table": row.get("source_table")}


def number(value, *, integer=False):
    try:
        parsed = Decimal(value)
        if parsed.is_finite() and parsed >= 0 and (not integer or parsed == int(parsed)):
            return parsed
    except (InvalidOperation, TypeError, ValueError):
        pass
    return None


def race_positions(rows):
    """Competition ranking of complete pre-race fields; ties never activate points."""
    active = [row for row in rows if not row.get("withdrawn")]
    duplicate = any(count > 1 for count in Counter(row["car"] for row in rows).values())
    timestamps = {(row.get("source_url"), row.get("captured_at"), row.get("start_at"))
                  for row in active}
    common_reason = ("duplicate_car" if duplicate else
                     "snapshot_not_verified" if any(row["source_status"] != "verified_pre_race"
                                                   for row in active) else
                     "mixed_race_snapshots" if len(timestamps) != 1 else
                     "insufficient_active_riders" if len(active) < 2 else None)
    ranks = {row["car"]: {} for row in rows}
    for field in RACE_METRICS:
        values = {row["car"]: number(row.get(field), integer=field != "score") for row in active}
        incomplete = any(value is None for value in values.values())
        ordered = sorted(values.values(), reverse=True) if not incomplete else []
        for row in rows:
            car = row["car"]
            value = values.get(car)
            reason = ("withdrawn" if row.get("withdrawn") else common_reason or
                      ("missing_observation" if row.get(field) in (None, "") else
                       "invalid_observation" if value is None else
                       "incomplete_race_field" if incomplete else None))
            position = None
            tied = False
            cross_check = None
            if reason is None:
                position = 1 + sum(peer > value for peer in values.values())
                cross_check = ordered.index(value) + 1
                if position != cross_check:
                    raise ValueError(f"Rank verification failed for {field}/{car}")
                tied = ordered.count(value) > 1
                if tied:
                    reason = "tie_rule_not_approved"
            ranks[car][field] = {
                "observed": row.get(field), "position": position, "tied": tied,
                "reason": reason, "active_count": len(active),
                "rank_check": {"sorted_position": cross_check, "matched": True}
                if cross_check is not None else None,
                "missing_cars": [key for key, value in values.items() if value is None],
            }
    return ranks


def line_evidence(row, participants):
    groups = row.get("line_prediction") or []
    evidence = {"kind": "prediction" if groups else "missing", "confirmed": None,
                "groups": [], "own_group": None, "other_groups": [], "reason": None,
                "source_label": "並び予想"}
    if not groups:
        evidence["reason"] = "line_prediction_missing"
        return evidence
    if (not isinstance(groups, list) or
            any(not isinstance(group, list) or not group or
                any(not isinstance(car, str) for car in group) for group in groups)):
        evidence["reason"] = "invalid_line_structure"
        return evidence
    cars = [car for group in groups for car in group]
    active = {car for car, withdrawn in participants.items() if not withdrawn}
    if len(cars) != len(set(cars)) or set(cars) - participants.keys():
        evidence["reason"] = "invalid_line_membership"
        return evidence
    evidence["unlisted_active_cars"] = sorted(active - set(cars))
    if active - set(cars):
        evidence["reason"] = "line_coverage_incomplete"
    for index, cars_in_line in enumerate(groups):
        entries = [
            {"car": car, "role": ("withdrawn" if participants[car] else
                                  "solo" if len(cars_in_line) == 1 else
                                  ("lead", "second")[position] if position < 2 else "following")}
            for position, car in enumerate(cars_in_line)
        ]
        evidence["groups"].append({"group": index + 1, "members": entries,
                                   "withdrawal_present": any(participants[car] for car in cars_in_line)})
        if row["car"] in cars_in_line:
            evidence["own_group"] = index + 1
        else:
            evidence["other_groups"].append(index + 1)
    if evidence["own_group"] is None:
        evidence["reason"] = "rider_absent_from_prediction"
    return evidence


def rider_evidence(row, positions, participants):
    return {"source": source(row),
            "withdrawn": bool(row.get("withdrawn")),
            "race_fields": positions,
            "rates": {field: check_rate(row, field) for field in RATE_FIELDS},
            "line": line_evidence(row, participants), "models": {}}


def attach_eligible_inputs(values, evidence):
    for field, key in RACE_METRICS.items():
        rank = evidence["race_fields"][field]
        if rank["reason"] is None:
            values[key] = rank["position"]
    return values


def model_evidence(name, model, row, evidence):
    if name == "challenge_escape":
        fields = {"lead_escape": "escape", "lead_win": "win", "lead_top3": "top3"}
        checks = {}
        for key, check in model["checks"].items():
            field = fields.get(key)
            value = check.get("value")
            threshold = check.get("threshold")
            reason = None
            if field is None:
                reason = "verified_context_not_connected"
            elif value is None:
                reason = (evidence["rates"].get(field, {}).get("reason") or "missing_observation")
            met = (check.get("met") if threshold is None else
                   value >= threshold if value is not None else None)
            checks[key] = {"observed": row.get(field) if field else None,
                           "used_value": value, "threshold": threshold,
                           "status": ("unavailable" if reason else
                                      "met" if met is True else "not_met" if met is False else "unresolved"),
                           "rate_audit": evidence["rates"].get(field),
                           "awarded_points": check.get("points"),
                           "reason": reason}
        subtotal = sum(check["awarded_points"] for check in checks.values()
                       if check["awarded_points"] is not None)
        observed = model["audit"]["observed_subtotal"]
        if subtotal != observed:
            raise ValueError("Point verification failed for challenge_escape")
        return {"rule_version": model["version"], "checks": checks,
                "subtotal_check": {"recalculated": subtotal, "engine": observed, "matched": True}}

    lead = model["lead"]
    checks = {}
    for key, component in lead["components"].items():
        value = component["value"]
        threshold = component.get("threshold")
        reason = None
        inputs = {}
        if key == "dominant_method":
            inputs = {field: row.get(field) for field in DECISION_COUNTS}
            reason = "missing_decision_counts" if component["dominant"] is None else None
        elif key in ("win", "top3"):
            inputs = evidence["rates"][key]
            reason = inputs["reason"]
        elif key in ("race_first", "score_rank_first"):
            inputs = evidence["race_fields"][component.get("field", "score")]
            reason = inputs["reason"]
            threshold = 1
            value = inputs["position"] if not reason else None
        status = ("unavailable" if reason else
                  "met" if component["points"] is not None else "not_met")
        if status == "not_met":
            if key == "dominant_method" and component["dominant"] is False:
                reason = "method_not_unique_maximum"
            else:
                reason = "condition_threshold_not_met"
        checks[key] = {"used_value": value, "threshold": threshold, "inputs": inputs,
                       "status": status, "reason": reason}
    for section in ("partner", "line", "bank", "race_type"):
        checks[section] = {"status": "unresolved", "reason": "verified_context_not_connected"}
    points = {key: item["points"] for key, item in lead["components"].items()
              if item["points"] is not None}
    subtotal = sum(points.values())
    if subtotal != lead["known_lead_subtotal"]:
        raise ValueError(f"Point verification failed for {name}")
    for key, decision in checks.items():
        if key in lead["components"]:
            decision["awarded_points"] = points.get(key)
    return {"rule_version": lead["version"], "checks": checks,
            "subtotal_check": {"recalculated": subtotal, "engine": lead["known_lead_subtotal"],
                               "matched": True}}
