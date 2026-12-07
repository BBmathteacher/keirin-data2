"""Rank labels from the 100-point conversion, and rank totals built from the 5-point bands.

The policy (rank_policy.json) only sets boundaries. Scores and the conversion are unchanged.
Each boundary is a multiple of 5, so every 5-point band lies inside one rank and the rank totals
are exact sums of the existing band rows.
"""
from fractions import Fraction
import json
from pathlib import Path

POLICY_PATH = Path(__file__).with_name("rank_policy.json")


def load(path=POLICY_PATH):
    policy = json.loads(Path(path).read_text(encoding="utf-8"))
    minimums = [item["minimum"] for item in policy["ranks"]]
    if minimums != sorted(minimums, reverse=True) or len(set(minimums)) != len(minimums):
        raise ValueError("rank minimums must be strictly descending")
    if any(type(m) is not int or not 0 < m <= 100 or m % 5 for m in minimums):
        raise ValueError("rank boundaries must be multiples of 5 within (0, 100]")
    if len(set(policy["applies_to"])) != 7:
        raise ValueError("rank policy must cover the seven models")
    return policy


POLICY = load()
ORDER = [item["rank"] for item in POLICY["ranks"]] + [POLICY["outside"]]


def rank_of(exact, policy=POLICY):
    """Rank for an exact 100-point value (Fraction or numeric text). None stays None (unscored)."""
    if exact is None or exact == "":
        return None
    value = Fraction(exact)
    if not 0 <= value <= 100:
        raise ValueError("percentage outside range")
    for item in policy["ranks"]:
        if value >= item["minimum"]:
            return item["rank"]
    return policy["outside"]


def aggregate(bands, tickets, policy=POLICY):
    """Rank rows from band rows (counts) and ticket rows (virtual 100-yen bets)."""
    from scoring.seven.metrics import percent, wilson  # kept local: rank_of stays dependency-free

    def rank_of_band(row):
        return rank_of(Fraction(int(row["minimum"])), policy)

    counts, totals = {}, {}
    for row in bands:
        key = (row["group"], rank_of_band(row))
        item = counts.setdefault(key, dict(scored=0, matched=0, unmatched=0))
        for name in item:
            item[name] += int(row[name])
        totals[row["group"]] = totals.get(row["group"], 0) + int(row["scored"])
    ranks = [dict(group=group, rank=rank, rank_policy=policy["version"], race_share=percent(c["scored"], totals[group]),
                  **c) for (group, rank), c in sorted(counts.items(), key=lambda kv: (kv[0][0], ORDER.index(kv[0][1])))]
    sums = {}
    for row in tickets:
        key = (row["group"], rank_of_band(row), row["ticket"])
        item = sums.setdefault(key, dict(valid=0, hits=0, stake_yen=0, returns_yen=0))
        for name in item:
            item[name] += int(row[name])
    settled = []
    for (group, rank, ticket), s in sorted(sums.items(), key=lambda kv: (kv[0][0], ORDER.index(kv[0][1]), kv[0][2])):
        low, high = wilson(s["hits"], s["valid"])
        settled.append(dict(group=group, rank=rank, rank_policy=policy["version"], ticket=ticket, **s,
                            hit_pct=percent(s["hits"], s["valid"]), return_pct=percent(s["returns_yen"], s["stake_yen"]),
                            ci95_lower=low, ci95_upper=high, small_sample=s["valid"] < 30))
    return ranks, settled
