"""Independent literal oracle for the published A3 research rider rules."""
from fractions import Fraction


def input_value(row, name):
    cell = row["features"].get(name, {})
    if cell.get("status") == "ok":
        return cell.get("value")
    if (cell.get("status") == "derived" and cell.get("input_capture_id") == row["capture_id"]
            and cell.get("parser_version") == row["parser_version"] and cell.get("method")):
        return cell.get("value")
    return None


def expected_rider(row):
    top3, wins, escapes, rank = (input_value(row, field)
                                for field in ("top3", "win", "escape", "score_rank"))
    top3 = Fraction(str(top3)) if top3 is not None else None
    wins = Fraction(str(wins)) if wins is not None else None
    return {
        "lead_escape": None if escapes is None else escapes >= 5,
        "lead_top3": None if top3 is None else 0 if top3 < 75 else min(15, 10 + (top3 - 75) // 3),
        "lead_win": None if wins is None else 0 if wins < 40 else min(15, 10 + (wins - 40) // 5),
        "second_top3": None if top3 is None else min(20, max(0, 10 + int((top3 - 50) / 5))),
        "second_rank": None if rank is None else max(0, 25 - 5 * rank),
    }


def discrepancies(rows, result):
    race_id = f"{result['race_date']}/{result['venue_code']}/{result['race_number']}"
    by_car = {row["car_number"]: row for row in rows if not row["withdrawn"]}
    differences = []
    checked = 0
    for candidate in result["candidates"]:
        car = candidate["car_number"]
        expected = expected_rider(by_car.pop(car))
        actual = {entry["item"]: entry["research"] for entry in candidate["items"]
                  if entry["research"] is not None}
        for key, value in expected.items():
            output_field = "met" if key == "lead_escape" else "points"
            cell = actual.get(key, {})
            if output_field in cell and cell[output_field] == value:
                checked += 1
            else:
                differences.append(dict(race_id=race_id, car_number=car, item=key,
                                        expected=value, observed=cell.get(output_field),
                                        reason="missing_output" if output_field not in cell else "calculation_differs"))
    for car in sorted(by_car):
        differences.append(dict(race_id=race_id, car_number=car, item="candidate_inventory",
                                expected="present", observed=None, reason="candidate_missing"))
    return checked, differences


def check_derived_ranks(rows):
    """Reconstruct ranks from the published score distribution of the capture."""
    scores = {row["car_number"]: input_value(row, "score") for row in rows}
    missing = any(value is None for value in scores.values())
    ranks = {}
    if not missing:
        for rank, value in enumerate(sorted(scores.values(), reverse=True), 1):
            ranks.setdefault(value, rank)
    for row in rows:
        cell = row["features"].get("score_rank", {})
        if cell.get("status") == "derived":
            car = row["car_number"]
            yield car, ranks.get(scores[car]), cell.get("value")
