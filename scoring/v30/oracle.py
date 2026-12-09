"""Independent recalculation of Scoring Ver.3.0 (written from docs/scoring-v3.0.md, not from rules.json).

Used by the replay freeze and by the tests: every scored race must give the same models, candidates,
raw sums and selections as scoring.v30.engine. Inputs are read with plain Decimal parsing here.
"""
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path

from scoring.formal import feature
from scoring.v22.official.engine import line_positions

BANKS = Path(__file__).with_name("banks")
MAX = {"challenge": 115, "escape": 115, "makuri": 105, "sashi": 110}
A = dict(top3=50, win=30, floor=20, score=90, back=45, rival=35, sashi=(40, 35, 30, 25, 20))
S = dict(top3=45, win=25, floor=15, score=110, back=40, rival=30, sashi=(35, 30, 25, 20, 15))
RACE_AS = {"予選": 10, "特予選": 10, "一般": 5, "特一般": 5, "選抜": 5, "準決勝": 0, "特選": 0, "初日特選": 0,
           "初特選": 0, "決勝": 0}
RACE_CHALLENGE = RACE_AS | {"準決勝": 5}


def steps(value, baseline, step):
    """Whole steps toward zero."""
    d = (Decimal(value) - Decimal(baseline)) / Decimal(step)
    return int(d) if d >= 0 else -int(-d)


def limit(value, low, high):
    return low if value < low else high if value > high else value


def bank_points(rank):
    for last, points in ((3, 15), (6, 12), (9, 9), (12, 6), (15, 3), (29, 0), (34, -5), (39, -10)):
        if rank <= last:
            return points
    return -10  # rank 40 and below


def number(row, key):
    value = feature(row, key)
    return None if value is None else Decimal(value)


def riders(rows):
    out = {}
    for row in rows:
        if row["withdrawn"]:
            continue
        get = lambda key: number(row, key)  # noqa: E731
        finishes = [get(k) for k in ("first", "second", "third", "other")]
        out[row["car_number"]] = dict(score=get("score"), win=get("win"), top3=get("top3"), escape=get("escape"),
                                      makuri=get("makuri"), sashi=get("sashi"), mark=get("mark"), term=get("term"),
                                      starts=None if None in finishes else sum(finishes))
    return out


def comp_rank(car, pool):
    return 1 + sum(1 for other in pool.values() if other["score"] > pool[car]["score"])


def rival_penalty(rivals, threshold):
    if not rivals:
        return 0
    best = max(r["win"] for r in rivals)
    if best <= threshold:
        return 0
    return max(-10, -5 - steps(best, threshold, 5))


def challenge_raw(car, second, main, r, bank, race):
    lead, two = r[car], r[second]
    rivals = [v for k, v in r.items() if k not in main]
    others = {k: v for k, v in r.items() if k != car}
    pts = 0
    pts += 5 if lead["escape"] >= 5 else 0
    pts += 5 if lead["escape"] == max(v["escape"] for v in r.values()) else 0
    pts += 10 + limit(steps(lead["top3"], 75, 3), -5, 5)
    pts += 5 + limit(steps(lead["win"], 40, 5), -5, 5)
    pts += -5 if lead["starts"] < 10 else 0
    pts += {1: 15, 2: 10, 3: 5}.get(comp_rank(second, others), 0)
    pts += limit(10 + steps(two["top3"], 50, 3), 0, 20)
    pts += min(int(two["mark"]), 10)
    pts += 10 if len(main) >= 4 else 5 if len(main) == 3 else 0
    pts += rival_penalty(rivals, 40)
    pts += -5 if any(comp_rank(k, r) == 1 for k in r if k not in main) else 0
    pts += -5 * sum(1 for v in rivals if v["term"] in (125, 127, 129))
    return pts + bank + race


def division_raw(method, g, lead, second, main, groups, r, bank, race):
    front, back = r[lead], r[second]
    candidate = r[second] if method == "sashi" else front
    others = {k: v for k, v in r.items() if k != lead}
    rivals = [v for k, v in r.items() if k not in main]
    longest = max(len(x) for x in groups if x != main)
    pts = 5 if candidate[method] == max(v[method] for v in r.values()) else 0
    pts += limit(10 + steps(front["top3"], g["top3"], 5), 0, 15)
    if method == "sashi":
        table = lambda w: next((5 - i for i, t in enumerate(g["sashi"]) if w >= t), 0)  # noqa: E731
        pts += table(front["win"]) + table(back["win"])
    else:
        pts += 0 if front["win"] < g["floor"] else limit(5 + steps(front["win"], g["win"], 5), 0, 10)
    pts += {1: 10, 2: 8, 3: 6, 4: 4, 5: 2}.get(comp_rank(lead, r), 0)
    pts += 5 if front["score"] >= g["score"] else 0
    pts += {1: 15, 2: 10, 3: 5}.get(comp_rank(second, others), 0)
    pts += limit(5 + steps(back["top3"], g["back"], 3), 0, 15)
    pts += 5 if back["score"] >= g["score"] else 0
    n = len(main)
    pts += {"escape": 10 if n >= 4 else 5 if n == 3 else 0, "makuri": 0, "sashi": 5 if n >= 3 else 0}[method]
    if method != "escape":
        pts += -10 if longest >= 4 else -5 if longest == 3 else 0
    pts += rival_penalty(rivals, g["rival"])
    pts += -5 if any(comp_rank(k, r) == 1 for k in r if k not in main) else 0
    return pts + bank + race


def division_expected(audit_result, rows, division, bank_by_method, race_label):
    """{method: [(lead, partner, raw), ...]} for every candidate the engine scored, plus the integrated pick."""
    g = A if division == "a12" else S
    r = riders(rows)
    positions = line_positions({row["car_number"]: row for row in rows if not row["withdrawn"]})
    groups = {p[2] for p in positions.values()}
    label = race_label.removeprefix("A級" if division == "a12" else "S級").strip()
    race = RACE_AS[label]
    out = {}
    for method in ("escape", "makuri", "sashi"):
        found = []
        for car, (first, second, main) in sorted(positions.items()):
            if len(main) < 2 or car != (second if method == "sashi" else first) or r[car][method] < 5:
                continue
            if method == "sashi" and not (r[first]["escape"] >= 3 or r[first]["makuri"] >= 3):
                continue
            raw = division_raw(method, g, first, second, main, groups, r, bank_by_method[method], race)
            found.append((car, first if method == "sashi" else second, raw))
        out[method] = sorted(found)
    winners = {}
    for method, found in out.items():
        if found:
            best = max(found, key=lambda c: (max(0, c[2]), r[c[0]]["top3"], r[c[1]]["top3"], r[c[0]]["score"], -c[0]))
            winners[method] = best
    pick = None
    if winners:
        values = {m: Fraction(100 * max(0, w[2]), MAX[m]) for m, w in winners.items()}
        top = max(values.values())
        names = [m for m in ("escape", "makuri", "sashi") if values.get(m) == top]
        pairs = {frozenset(winners[m][:2]) for m in names}
        pick = ("rejected", None) if len(pairs) > 1 else ("scored", names[0])
    return out, pick


def challenge_expected(rows, bank, race_label):
    r = riders(rows)
    positions = line_positions({row["car_number"]: row for row in rows if not row["withdrawn"]})
    label = race_label.removeprefix("A級").removeprefix("チャレンジ").strip()
    race = RACE_CHALLENGE[label]
    found = []
    for car, (first, second, main) in sorted(positions.items()):
        if car == first and second is not None and r[car]["term"] in (125, 127, 129):
            found.append((car, second, challenge_raw(car, second, main, r, bank, race)))
    best = max(found, key=lambda c: (max(0, c[2]), r[c[0]]["top3"], r[c[1]]["top3"], r[c[0]]["score"], -c[0]))
    return found, best


def compare(result, rows, division, note):
    """Raise when the engine's scored result differs from this recalculation. Held results are not compared."""
    if division == "challenge":
        if result["status"] != "scored":
            return
        bank = result["shared_items"]["bank"]["points"]
        found, best = challenge_expected(rows, bank, note["race_type"])
        engine = sorted((c["car_number"], c["second_car_number"], c["raw_sum"]) for c in result["candidates"])
        if engine != sorted(found) or (result["selected_car_number"], result["raw_sum"]) != (best[0], best[2]):
            raise ValueError(f"challenge independent recalculation differs: {engine} != {sorted(found)}")
        return
    models = result["models"]
    if not any(m["candidates"] for m in models.values()) or any(m["status"] == "unscored" for m in models.values()):
        return
    bank = {}
    for method, state in models.items():
        scored = [c for c in state["candidates"] if c["status"] == "scored"]
        bank[method] = scored[0]["items"]["bank"]["points"] if scored else 0
    expected, pick = division_expected(result, rows, division, bank, note["race_type"])
    for method, state in models.items():
        engine = sorted((c["lead"], c["partner"], c["raw_sum"]) for c in state["candidates"] if c["status"] == "scored")
        if engine != expected[method]:
            raise ValueError(f"{division}_{method} independent recalculation differs: {engine} != {expected[method]}")
    integrated = result["integrated"]
    mine = (integrated["status"], integrated.get("representative")) if integrated["status"] != "excluded" else None
    if mine != pick:
        raise ValueError(f"{division} integration differs: {mine} != {pick}")


def bank_reference(path):
    """Recompute the three rankings from the CSV evidence (independent of banks.py and the JSON)."""
    import csv
    with open(path, encoding="utf-8-sig", newline="") as handle:
        rows = [r for r in csv.DictReader(handle) if r["group"] == "men" and r["winner_count"]]
    out = {}
    for method in ("escape", "makuri", "sashi"):
        ratio = {r["bank_code"]: Fraction(int(r[f"{method}_wins"]), int(r["winner_count"]))
                 for r in rows if r[f"{method}_wins"] != ""}
        out[method] = {code: (1 + sum(v > x for v in ratio.values()), bank_points(1 + sum(v > x for v in ratio.values())))
                       for code, x in ratio.items()}
    return out


def stored_banks():
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(BANKS.glob("*.json"))]
