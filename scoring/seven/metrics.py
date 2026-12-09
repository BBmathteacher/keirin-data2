"""Exact score normalization and conservative settlement of virtual 100-yen bets."""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from itertools import combinations
from math import sqrt
import re

from backtest.engine import join_outcome, key, result_index
from provenance import timestamp

METHODS = ("escape", "makuri", "sashi")
from scoring.seven.models import CURRENT, maximum  # noqa: E402

MODELS = {model: value for model, (_, value) in CURRENT.items()}  # current (Ver.3.0) maxima
GROUPS = (*MODELS, "a12_integrated", "s_integrated", "all_final")
TICKETS = {"wide": "ワイド", "quinella": "2車複", "exacta_forward": "2車単", "exacta_reverse": "2車単"}


def normalize_score(model, score, version=None):
    top = maximum(model, version)
    if score is None:
        return None
    if type(score) is not int or not 0 <= score <= top:
        raise ValueError("official score outside its proven bounds")
    return Fraction(100 * score, top)


def display(score):
    if score is None:
        return None
    return str((Decimal(score.numerator) / score.denominator).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def band(score):
    if score is None:
        return None
    if not 0 <= score <= 100:
        raise ValueError("percentage outside range")
    return min(19, score // 5)


def percent(n, d):
    return 100 * n / d if d else None


def wilson(hits, count):
    if not count:
        return None, None
    z = 1.959963984540054
    p = hits / count
    midpoint = p + z*z/(2*count)
    radius = z * sqrt((p*(1-p) + z*z/(4*count))/count)
    scale = 1 + z*z/count
    return max(0.0, 100*(midpoint-radius)/scale), min(100.0, 100*(midpoint+radius)/scale)


def payout_index(rows):
    indexed = defaultdict(list)
    for row in rows:
        if row.get("schema_version") != "1" or row.get("record_type") != "payout":
            raise ValueError("expected normalized payout records")
        identity = key(row | {"car_number": 1})[:3]
        indexed[identity].append(row)
    return indexed


def ticket_pair(text, ordered):
    pattern = r"([1-9])-([1-9])" if ordered else r"([1-9])[=\-]([1-9])"
    m = re.fullmatch(pattern, text or "")
    if not m or m[1] == m[2]:
        return None
    pair = tuple(map(int, m.groups()))
    return pair if ordered else tuple(sorted(pair))


def settle(ticket, lead, partner, finishers, payouts):
    ordered = ticket.startswith("exacta")
    pair = (lead, partner) if ticket.endswith("forward") else (
        (partner, lead) if ordered else tuple(sorted((lead, partner))))
    rows = [r for r in payouts if r["ticket_type"] == TICKETS[ticket]]
    if not rows:
        return "payout_missing", None
    entries = {}
    for row in rows:
        status = row["status"]
        if status == "not_applicable":
            return "not_offered", None
        combo = ticket_pair(row.get("combination"), ordered)
        if status == "refund":
            if combo is None:
                return "refund_scope_unknown", None
            if combo == pair:
                return "refund", None
            continue
        yen = row.get("yen")
        if status != "ok" or combo is None or type(yen) is not int or yen <= 0 or combo in entries:
            return "payout_incomplete", None
        entries[combo] = yen
    if not entries:
        return "payout_incomplete", None
    top = {
        place: [r["car_number"] for r in finishers
                if r["place_status"] == "placed" and r["place"] == place]
        for place in (1, 2, 3)
    }
    required = (1, 2) if ticket != "wide" else (1, 2, 3)
    if any(len(top[pos]) != 1 for pos in required):
        # A positive listed dividend remains verifiable. A missing pair at a
        # dead heat or with an incomplete finish table is inconclusive.
        if pair in entries:
            return "hit", entries[pair]
        return "nonstandard_finish_scope_unknown", None
    cars = [top[pos][0] for pos in required]
    expected = {(cars[0], cars[1])} if ordered else {
        tuple(sorted(c)) for c in combinations(cars, 2)}
    if expected != entries.keys():
        return "payout_result_mismatch", None
    return ("hit", entries[pair]) if pair in entries else ("miss", 0)


def match(prediction, official, payouts):
    identity = key(prediction | {"car_number": prediction["lead"]})[:3]
    requested = (prediction["lead"], prediction["partner"])
    # All finishers and dividends must come from the same source capture.
    selected = []
    for car in requested:
        rows = official.get((*identity, car), [])
        distinct = list({tuple(sorted(row.items())): row for row in rows}.values())
        selected.append(join_outcome(prediction | {"car_number": car, "selected": True}, distinct))
    if any(r["status"] != "matched" for r in selected):
        reason = "+".join(sorted({r["reason"] for r in selected if r["status"] != "matched"}))
        return reason, {name: ("result_" + reason, None) for name in TICKETS}
    captures = {r["outcome_capture_id"] for r in selected}
    if len(captures) != 1 or len({r["outcome_source_sha256"] for r in selected}) != 1:
        return "mixed_result_capture", {name: ("result_mixed_capture", None) for name in TICKETS}
    capture = selected[0]["outcome_capture_id"]
    source_sha = selected[0]["outcome_source_sha256"]
    capture_time = timestamp(selected[0]["outcome_captured_at"])
    if any(r["place_status"] == "withdrawn" for r in selected):
        return "matched", {name: ("refund_withdrawn", None) for name in TICKETS}
    if any(r["place_status"] == "cancelled" for r in selected):
        return "matched", {name: ("cancelled", None) for name in TICKETS}
    def same_capture(row):
        if row.get("capture_id") != capture or row.get("source_sha256") != source_sha:
            return False
        try:
            return timestamp(row.get("captured_at")) == capture_time
        except (ValueError, TypeError, AttributeError):
            return False

    finish = [row for car in range(1, 10) for row in official.get((*identity, car), [])
              if same_capture(row)]
    finish = list({tuple(sorted(r.items())): r for r in finish}.values())
    dividends = [r for r in payouts.get(identity, []) if same_capture(r) and r.get("combination_kind") == "car"]
    dividends = list({tuple(sorted(r.items())): r for r in dividends}.values())
    return "matched", {ticket: settle(ticket, *requested, finish, dividends) for ticket in TICKETS}


def summarize(predictions, official_rows, payout_rows):
    official = result_index(official_rows)
    payouts = payout_index(payout_rows)
    buckets = {(group, index): [] for group in GROUPS for index in range(20)}
    seen = set()
    audits = []
    for row in predictions:
        identity = (row["group"], row["race_date"], row["venue_code"], row["race_number"])
        if identity in seen:
            raise ValueError(f"duplicate group/race {identity}")
        seen.add(identity)
        outcome, tickets = match(row, official, payouts)
        buckets[row["group"], band(normalize_score(row["model_id"], row["score"], row.get("model_version")))].append((outcome, tickets))
        audits.append(row | {"result": outcome, **{f"{ticket}_status": value[0]
                                                  for ticket, value in tickets.items()}})
    totals = {group: sum(len(buckets[group, i]) for i in range(20)) for group in GROUPS}
    bands, settlements = [], []
    for (group, index), items in buckets.items():
        matched = sum(state == "matched" for state, _ in items)
        common = dict(group=group, band=index, minimum=index*5, maximum=(index+1)*5,
                      includes_max=index==19, scored=len(items), race_share=percent(len(items), totals[group]),
                      matched=matched, unmatched=len(items)-matched)
        bands.append(common)
        for ticket in TICKETS:
            settled = [t[ticket] for _, t in items]
            valid = [yen for status, yen in settled if status in ("hit", "miss")]
            hits = sum(yen > 0 for yen in valid)
            low, high = wilson(hits, len(valid))
            settlements.append(common | dict(ticket=ticket, valid=len(valid), hits=hits, stake_yen=100*len(valid),
                                              returns_yen=sum(valid), hit_pct=percent(hits, len(valid)),
                                              return_pct=percent(sum(valid), 100*len(valid)),
                                              ci95_lower=low, ci95_upper=high, small_sample=len(valid)<30))
    return bands, settlements, audits
