"""Independent literal implementation for regression and arithmetic comparison."""
from collections import defaultdict
from datetime import datetime
from fractions import Fraction
from itertools import groupby

YOUNG = {125, 127, 129}


def datum(row, key):
    data = row["features"].get(key, {})
    if data.get("status") == "ok" or (
        data.get("status") == "derived" and data.get("input_capture_id") == row["capture_id"]
        and data.get("parser_version") == row["parser_version"] and data.get("method")
    ):
        value = data.get("value")
        return Fraction(str(value)) if type(value) in (int, float) else value
    return None


def bank_reference(registry, venue, day, decision):
    candidates = [((v["period_end"], datetime.fromisoformat(v["available_at"])), v["version"], v["venues"])
                  for v in registry if v["period_end"] < day
                  and datetime.fromisoformat(v["available_at"]) <= datetime.fromisoformat(decision)]
    if not candidates:
        return 0, None, True, False
    newest, version, venues = max(candidates, key=lambda entry: entry[0])
    if sum(x[0] == newest for x in candidates) != 1:
        return None, None, True, False
    if venue not in venues:
        return 0, version, True, False
    ranks = venues[venue]
    # Reconstruct competition ranks from the underlying counts.
    rate = Fraction(ranks["wins"], ranks["winner_count"])
    rates = [Fraction(v["wins"], v["winner_count"]) for v in venues.values()]
    up = sorted(rates, reverse=True).index(rate) + 1
    down = sorted(rates).index(rate) + 1
    bonus = 20 if up < 5 else 10 if up < 10 else 5 if up < 13 else 0
    if down <= 7:
        return (0 if bonus else -10), version, False, bool(bonus)
    return bonus, version, False, False


def stepped(value, reference, step, base):
    delta = value - reference
    return base + (-1 if delta < 0 else 1) * min(5, abs(delta) // step)


def reference(rows, cutoff, registry, annotation, *, research_bank_cutoff=None):
    cars = {row["car_number"]: row for row in rows if not row["withdrawn"]}
    grades = {datum(row, "grade") for row in cars.values()}
    result = dict(status="excluded", reason="outside_challenge", score=None, raw_sum=None,
                  selected_car_number=None, candidates={}, bank_data_version=None, bank_missing=None,
                  bank_overlap=None, contest=None, missing=[])
    if not cars or grades - {"A3", None}:
        return result
    if None in grades:
        return result | dict(status="unscored", reason="grade_unknown", missing=["grade"])
    contest = annotation.get("contest")
    result["contest"] = contest
    if contest is True:
        return result | dict(reason="direct_contest_confirmed")
    f = {car: {key: datum(row, key) for key in
               ("term", "score", "escape", "top3", "win", "mark", "first", "second", "third", "other")}
         for car, row in cars.items()}
    eligible = sorted(car for car, fields in f.items() if fields["term"] in YOUNG)
    if not eligible and all(fields["term"] is not None for fields in f.values()):
        return result | dict(reason="no_eligible_term")
    lines = defaultdict(list)
    valid_lines = True
    for car, row in cars.items():
        value = datum(row, "line")
        parts = value.split(":") if isinstance(value, str) else []
        if len(parts) != 2 or not all(part.isascii() and part.isdecimal() and part[0] != "0" for part in parts):
            valid_lines = False
            break
        group, place = map(int, parts)
        lines[group].append((place, car))
    for members in lines.values():
        members.sort()
        valid_lines &= [pos for pos, _ in members] == list(range(1, len(members) + 1))
    ordered = {car: [member for _, member in members]
               for members in lines.values() for _, car in members}
    if not valid_lines:
        return result | dict(status="unscored", reason="line_unknown",
                             missing=["line"] if contest is False else ["line", "contest"])
    leads = {members[0][1] for members in lines.values() if len(members) >= 2}
    if any(f[car]["term"] is None for car in leads):
        return result | dict(status="unscored", reason="term_unknown", missing=["term"])
    eligible = [car for car in eligible if car in leads]
    if not eligible:
        return result | dict(reason="no_eligible_lead")
    if contest is None:
        return result | dict(status="unscored", reason="direct_contest_unknown", missing=["contest"])
    bank, version, absent, overlap = bank_reference(registry, rows[0]["venue_code"], rows[0]["race_date"],
                                                        research_bank_cutoff or cutoff)
    result.update(bank_data_version=version, bank_missing=absent, bank_overlap=overlap)
    stage = {"予選": 10, "準決勝": 5, "一般": 5, "選抜": 5, "決勝": 0}.get(annotation.get("race_type"))
    tie_keys = []
    for car in eligible:
        entry = {"status": "unscored", "score": None, "second_car_number": None, "items": {}, "missing": []}
        result["candidates"][car] = entry
        main = ordered[car]
        rivals = set(f) - set(main)
        second = main[1]
        entry["second_car_number"] = second
        missing = {f"car_{number}.{key}" for number, fields in f.items()
                   for key in ("escape", "score", "win") if fields[key] is None}
        missing.update(f"car_{number}.term" for number in rivals if f[number]["term"] is None)
        missing.update(f"car_{number}.{key}" for number, keys in
                       ((car, ("top3",)), (second, ("top3", "mark")))
                       for key in keys if f[number][key] is None)
        counts = [f[car][key] for key in ("first", "second", "third", "other")]
        if None in counts:
            missing.add(f"car_{car}.starts")
        for key, value in (("bank", bank), ("race_type", stage)):
            if value is None:
                missing.add(key)
        if missing:
            entry.update(reason="required_input_missing", missing=sorted(missing))
            continue

        ranking = {}
        offset = 1
        for _, group in groupby(sorted(f, key=lambda n: -f[n]["score"]), lambda n: f[n]["score"]):
            tied = list(group)
            ranking.update(dict.fromkeys(tied, offset))
            offset += len(tied)
        high_win = max(v["win"] for v in f.values())
        winning_rivals = [n for n in rivals if f[n]["win"] > 40 or f[n]["win"] == high_win]
        lead, follower = f[car], f[second]
        scores = {
            "lead_escape": 5 * (lead["escape"] >= 5),
            "lead_escape_rank": 5 * all(lead["escape"] >= v["escape"] for v in f.values()),
            "lead_top3": stepped(lead["top3"], 75, 3, 10),
            "lead_win": stepped(lead["win"], 40, 5, 5),
            "lead_starts": -5 * (sum(counts) < 10),
            "second_rank": max(0, 25 - 5 * ranking[second]),
            "second_top3": stepped(follower["top3"], 50, 5, 10),
            "second_mark": min(10, int(follower["mark"])),
            "main_size": min(10, 5 * (len(main) - 2)),
            "rival_escape": -5 * sum(f[n]["escape"] >= 5 for n in rivals),
            "rival_rank": -5 * any(ranking[n] == 1 for n in rivals),
            "rival_win": -5 * len(winning_rivals),
            "rival_win_extra": -sum(min(5, max(0, (f[n]["win"] - 40) // 5)) for n in winning_rivals),
            "rival_young": -5 * sum(f[n]["term"] in YOUNG for n in rivals),
            "bank": bank,
            "race_type": stage,
        }
        total = sum(scores.values())
        final = total if total >= 0 else 0
        entry.update(status="scored", reason="complete", score=final, items=scores, raw_sum=total)
        tie_keys.append((final, lead["top3"], follower["top3"], lead["score"], -car))
    gaps = sorted({gap for entry in result["candidates"].values() for gap in entry["missing"]})
    if gaps:
        return result | dict(status="unscored", reason="candidate_comparison_incomplete", missing=gaps)
    tie_keys.sort(reverse=True)
    best = tie_keys[0]
    why = "only_scored_candidate"
    if len(tie_keys) > 1:
        criteria = ("score", "lead_top3", "second_top3", "lead_competition_score", "car_number")
        why = next(field for field, a, b in zip(criteria, best, tie_keys[1], strict=True) if a != b)
    return result | dict(status="scored", score=best[0], selected_car_number=-best[-1],
                         raw_sum=result["candidates"][-best[-1]]["raw_sum"], reason=why)
