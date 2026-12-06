"""Compare refund policies offline using exact amounts; never select a release default."""
import argparse
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction
import json
from pathlib import Path

SETTLED = {"hit", "miss"}
EXCLUDED = {"pending", "cancelled", "unlinked", "unresolved_ticket", "not_offered",
            "refund_scope_unknown", "missing_score_metadata", "revision_conflict"}


def yen(value):
    return type(value) is int and value >= 0


def rate(numerator, denominator):
    if not denominator:
        return None
    exact = Fraction(100 * numerator, denominator)
    with localcontext() as ctx:
        ctx.prec = len(str(abs(exact.numerator))) + len(str(exact.denominator)) + 4
        display = Decimal(exact.numerator) / exact.denominator
        return {"exact_percent": str(exact),
                "display_percent": str(display.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))}


def compare(rows):
    """Apply both alternatives to identical matched ticket observations.

    Per-ticket stakes here are approved study inputs in yen, not assumptions. No
    proposed policy changes eligibility for hit-rate or substitutes missing yen.
    """
    totals = {"settled_stakes": 0, "settled_returns": 0, "refund_stakes": 0, "refund_returns": 0}
    counts = Counter()
    seen = set()
    missing_valid_amount = missing_refund_amount = False

    for row in rows:
        key, status = row["ticket_id"], row["status"]
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError("invalid or duplicate ticket identity")
        seen.add(key)
        if status not in SETTLED | {"refund"} | EXCLUDED:
            raise ValueError("unsupported settlement status")
        counts[status] += 1
        if status in EXCLUDED:
            continue
        stake, per_unit = row.get("stake_yen"), row.get("published_yen_per_100")
        if per_unit is not None and not yen(per_unit):
            raise ValueError("official amount must be nonnegative integer yen or missing")
        if stake is not None and (not yen(stake) or not stake or stake % 100):
            raise ValueError("approved stake must be a positive multiple of 100 yen or missing")
        if status == "miss":
            if per_unit not in (None, 0):
                raise ValueError("miss cannot have a positive payout")
            per_unit = 0
        if stake is None or per_unit is None:
            if status == "refund":
                missing_refund_amount = True
            else:
                missing_valid_amount = True
            continue
        bucket = "refund" if status == "refund" else "settled"
        totals[bucket + "_stakes"] += stake
        totals[bucket + "_returns"] += per_unit * (stake // 100)

    decisions = sum(counts[status] for status in SETTLED)
    net = None if missing_valid_amount else rate(totals["settled_returns"], totals["settled_stakes"])
    gross = None if missing_valid_amount or missing_refund_amount else rate(
        totals["settled_returns"] + totals["refund_returns"], totals["settled_stakes"] + totals["refund_stakes"])
    return {
        "counts": dict(counts), "decided_tickets": decisions, "hit_rate": rate(counts["hit"], decisions),
        "refund_excluded_rate": net, "refund_included_rate": gross,
        "missing_settled_amount": missing_valid_amount, "missing_refund_amount": missing_refund_amount,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tickets_json", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(json.loads(args.tickets_json.read_bytes())), indent=2, ensure_ascii=False))
