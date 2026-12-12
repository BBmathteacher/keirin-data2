"""Research backtest of the stored Ver.3.0 analyses (read-only; administrator-only production Firestore).

No collection and no write. For each JST day of the range it reads, with the kr-publisher account (GET only):
  kr_analytics_daily_v1/{day}            approved races (SS/S/A/B) with their tickets
  kr_admin_v1/internal_daily/days/{day}  every race of the run (scored any rank / excluded / unscored)
  kr_admin_v1/source_detail/days/{day}   rider records and lines (administrator only)
  kr_analytics_results_v1/{day}          confirmed finishing order and payouts
  kr_admin_v1/bank_counts/days/{day}     winners by finishing method (bank statistics)
and the virtual-purchase policies (kr_admin_v1/policies/{active,approvals}).

What it does with them:
  - inventory per day (counts only);
  - recalculation of every stored Ver.3.0 score under the same conditions: rank from the exact 100-point
    value (rank_policy.json), the bank adjustment from the bank version applicable at the race's cutoff
    (independent of the engine: scoring/seven/evidence CSV or the stored monthly version), the breakdown
    sum where a breakdown is stored. The rider inputs are not stored, so the engine itself is not re-run;
  - strict / retrospective split: a race scored before the bank version's availability is retrospective;
  - "no bank": the same adopted model and pair with the bank points removed (same maximum);
  - ticket outcomes from the stored payouts (the official hit payout of the same combination), checked
    against the finishing order, for races whose pair is stored. Nothing missing is filled in;
  - aggregates by rank, model and week under 100 yen per ticket and under the stored policy.

The log carries counts, rates and yen totals only (no race, rider or venue identifiers).

  python -m backtest.stored_v30 --start 2026-12-01 --end 2026-12-12 --out report.json
"""
import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
from fractions import Fraction
import json
from pathlib import Path

from daily_ops.v30_check import CSV, PUBLIC_RANKS, expected_bank, hundred, unwire
from provenance import timestamp
from scoring.seven.models import CURRENT, CURRENT_VERSION
from scoring.seven.ranks import rank_of

RANKS = ("SS", "S", "A", "B", "ランク外")
KINDS = ("ワイド", "2車複")
REPOSITORY_AVAILABLE = "2026-12-05T21:11:51+09:00"


def days(start, end):
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    return [(first + timedelta(n)).isoformat() for n in range((last - first).days + 1)]


def get(store, path):
    code, body = store.request("/" + path)
    if code == 404:
        return None
    if code != 200:
        raise RuntimeError(f"read failed: {code}")
    return unwire({"mapValue": {"fields": body.get("fields", {})}})


def listing(store, collection):
    found, token = [], ""
    while True:
        code, body = store.request(f"/{collection}?pageSize=100" + (f"&pageToken={token}" if token else ""))
        if code == 404:
            return found
        if code != 200:
            raise RuntimeError(f"list failed: {code}")
        found += [unwire({"mapValue": {"fields": d.get("fields", {})}}) for d in body.get("documents", [])]
        token = body.get("nextPageToken")
        if not token:
            return found


def payload(document):
    """bank_counts documents keep JSON text and its digest."""
    if document and "payload" in document:
        return json.loads(document["payload"])
    return document


# ---------------------------------------------------------------- inventory

def inventory(day, public, internal, detail, results, counts):
    statuses = Counter(r["scoring"]["status"] for r in (internal or {}).get("races", []))
    result_rows = (results or {}).get("races", [])
    counts = payload(counts) or {}
    return {
        "day": day,
        "race_cards_scored_runs": len((internal or {}).get("races", [])),  # races whose card was captured and run
        "internal_status": dict(statuses),
        "approved": len((public or {}).get("races", [])),
        "rider_records_and_lines": len((detail or {}).get("races", [])),
        "results": len(result_rows),
        "results_final": sum(r.get("status") == "final" for r in result_rows),
        "results_with_payouts": sum(any(p.get("status") == "ok" for p in r.get("payouts", [])) for r in result_rows),
        "bank_counts": bool(counts), "bank_counts_complete": bool(counts.get("complete")),
    }


# ---------------------------------------------------------------- recalculation

def bank_points(row, analysis, day, monthly, reference):
    """(version, points, source). The stored adjustment where stored, checked against the recalculation."""
    version, points = expected_bank(row["venue_code"], row["model_id"], row["scoring"]["scored_at"], day,
                                    monthly, reference)
    return version, Fraction(points), analysis is not None and "bank_adjustment" in analysis


def recalc(row, analysis, day, monthly, reference):
    """Recalculated facts of one stored internal_scored row, or (None, issue)."""
    model, scoring = row.get("model_id"), row["scoring"]
    if model not in CURRENT:
        return None, "unknown_model"
    maximum = CURRENT[model][1]
    score = Fraction(str(scoring["score"]))
    issues = []
    exact, shown = hundred(scoring["score"], maximum)
    if rank_of(exact) != scoring["rank"]:
        issues.append("rank_differs")
    if scoring.get("score_100") is not None and Fraction(str(scoring["score_100"])) != Fraction(str(shown)):
        issues.append("score_100_differs")
    version, bank, stored = bank_points(row, analysis, day, monthly, reference)
    if stored and Fraction(str(analysis["bank_adjustment"])) != bank:
        issues.append("bank_differs")
    if analysis and analysis.get("breakdown") and \
            sum(Fraction(str(e["points"])) for e in analysis["breakdown"]) != score:
        issues.append("breakdown_does_not_sum")
    # Strict: scored at or after the availability of the 2026-12 version (the first Ver.3.0 bank version).
    # A race scored before it is kept apart as a retrospective reference (none is expected in December).
    strict = timestamp(scoring["scored_at"]) >= timestamp(REPOSITORY_AVAILABLE)
    no_bank = score - bank
    return {"model": model, "score": score, "rank": scoring["rank"], "exact": exact, "bank": bank,
            "bank_version": version, "strict": strict,
            "rank_no_bank": rank_of(no_bank * 100 / maximum),
            "pair": (analysis or {}).get("pair"), "issues": issues}, None


# ---------------------------------------------------------------- outcomes

def outcome(kind, pair, result):
    """('hit', yen) / ('miss', 0) / (state, None). The official hit payout of the same combination."""
    if result is None:
        return "no_result", None
    if result.get("status") != "final":
        return "not_final", None
    if kind not in result.get("complete_ticket_types", []):
        return "unsettled", None
    combo = sorted(pair)
    paid = [p for p in result.get("payouts", []) if p["kind"] == kind and p.get("status") == "ok"
            and sorted(p.get("cars") or []) == combo]
    places = {p["car_number"]: p["place"] for p in result.get("places", []) if p.get("status") == "placed"}
    limit = 3 if kind == "ワイド" else 2
    by_order = all(places.get(car) is not None and places[car] <= limit for car in combo)
    if paid:
        return ("hit", int(paid[0]["yen"])) if by_order else ("order_conflict", None)
    return ("miss", 0) if not by_order else ("order_conflict", None)


def policy_ready(policy, day):
    return bool(policy) and policy.get("status") == "approved" and policy.get("unit_yen") == 100 and \
        isinstance(policy.get("effective_from"), str) and day >= policy["effective_from"]


def stake(policy, kind, day, rank):
    """Same rule as kp-analytics/statistics.mjs: rank_stakes by rank, else stakes by ticket type."""
    if policy is None:
        return 100
    if not policy_ready(policy, day):
        return None
    key = {"ワイド": "wide", "2車複": "quinella"}[kind]
    amount = (policy.get("rank_stakes") or {}).get(rank) if policy.get("rank_stakes") else \
        (policy.get("stakes") or {}).get(key)
    return amount if isinstance(amount, int) and amount > 0 and amount % 100 == 0 else None


class Tally:
    def __init__(self):
        self.races, self.tickets = set(), Counter()
        self.money = defaultdict(lambda: [0, 0, 0])  # kind -> [wager, returned, unpriced]

    def add(self, race, kind, state, yen, amount):
        self.races.add(race)
        self.tickets[(kind, state)] += 1
        if state in ("hit", "miss"):
            if amount is None:
                self.money[kind][2] += 1
            else:
                self.money[kind][0] += amount
                self.money[kind][1] += yen * amount // 100

    def report(self):
        out = {"races": len(self.races)}
        for kind in KINDS:
            hits, misses = self.tickets[(kind, "hit")], self.tickets[(kind, "miss")]
            wager, returned, unpriced = self.money[kind]
            settled = hits + misses
            out[kind] = {"settled": settled, "hits": hits,
                         "hit_rate": round(100 * hits / settled, 1) if settled else None,
                         "wager": wager if not unpriced and settled else None,
                         "returned": returned if not unpriced and settled else None,
                         "profit": returned - wager if not unpriced and settled else None,
                         "return_rate": round(100 * returned / wager, 1) if wager and not unpriced else None,
                         "excluded": {s: n for (k, s), n in sorted(self.tickets.items())
                                      if k == kind and s not in ("hit", "miss")}}
        both = [self.money[k] for k in KINDS]
        if all(not m[2] for m in both) and sum(m[0] for m in both):
            wager, returned = sum(m[0] for m in both), sum(m[1] for m in both)
            out["total"] = {"wager": wager, "returned": returned, "profit": returned - wager,
                            "return_rate": round(100 * returned / wager, 1)}
        return out


def week_of(day):
    first = date.fromisoformat(day)
    return (first - timedelta(first.weekday())).isoformat()


# ---------------------------------------------------------------- run

def run(store, start, end, monthly=(), reference=None, configured=None):
    """configured: the site's approved purchase setting (kp-analytics/auth-config.json approvedVirtualPurchase),
    used when no approved policy is stored in Firestore."""
    from scoring.v30 import oracle
    reference = reference or oracle.bank_reference(CSV)
    report = {"range": [start, end], "inventory": [], "recalculation": Counter(), "strict": Counter(),
              "bank_transitions": Counter(), "policies": [], "not_evaluable": Counter()}
    policies = [p for part in ("active", "approvals") for p in listing(store, f"kr_admin_v1/policies/{part}")]
    report["policies"] = [{k: p.get(k) for k in ("id", "version", "status", "unit_yen", "effective_from", "stakes",
                                                  "rank_stakes")} for p in policies]
    approved = [p for p in policies if p.get("status") == "approved"]
    current = max(approved, key=lambda p: p.get("effective_from") or "") if approved else configured
    report["current_policy"] = None if current is None else {k: current.get(k) for k in (
        "id", "version", "effective_from", "stakes", "rank_stakes")} | {
        "source": "firestore" if approved else "auth-config.json"}
    tallies = {name: defaultdict(Tally) for name in ("flat_100", "policy")}
    no_bank = defaultdict(Tally)
    for day in days(start, end):
        public = get(store, f"kr_analytics_daily_v1/{day}")
        internal = get(store, f"kr_admin_v1/internal_daily/days/{day}")
        detail = get(store, f"kr_admin_v1/source_detail/days/{day}")
        results = get(store, f"kr_analytics_results_v1/{day}")
        counts = get(store, f"kr_admin_v1/bank_counts/days/{day}")
        report["inventory"].append(inventory(day, public, internal, detail, results, counts))
        by_result = {(r["venue_code"], r["race_number"]): r for r in (results or {}).get("races", [])}
        tickets = {(r["venue_code"], r["race_number"]): r["analysis"].get("tickets", [])
                   for r in (public or {}).get("races", [])}
        for row in (internal or {}).get("races", []):
            if row["scoring"]["status"] != "internal_scored":
                continue
            key = (row["venue_code"], row["race_number"])
            facts, problem = recalc(row, row.get("analysis"), day, monthly, reference)
            if facts is None:
                report["recalculation"][problem] += 1
                continue
            report["recalculation"]["rows"] += 1
            for issue in facts["issues"]:
                report["recalculation"][issue] += 1
            report["strict"]["strict" if facts["strict"] else "retrospective"] += 1
            report["bank_transitions"][f"{facts['rank']}->{facts['rank_no_bank']}"] += 1
            race_tickets = [t for t in tickets.get(key, []) if t.get("kind") in KINDS]
            if not race_tickets and facts["pair"]:
                race_tickets = [{"kind": kind, "cars": facts["pair"]} for kind in KINDS]
            if not race_tickets:
                report["not_evaluable"][f"{facts['rank']}:no_stored_pair"] += 1
                continue
            race = f"{day}/{key}"
            for ticket in race_tickets:
                state, yen = outcome(ticket["kind"], ticket["cars"], by_result.get(key))
                for name, policy in (("flat_100", None), ("policy", current)):
                    amount = stake(policy, ticket["kind"], day, facts["rank"]) if name == "policy" else 100
                    if name == "policy" and current is None:
                        continue
                    for group in (f"rank:{facts['rank']}", f"model:{facts['model']}", f"week:{week_of(day)}",
                                  "all_ranked" if facts["rank"] in PUBLIC_RANKS else "all_outside"):
                        tallies[name][group].add(race, ticket["kind"], state, yen, amount)
                no_bank[f"rank:{facts['rank_no_bank']}"].add(race, ticket["kind"], state, yen, 100)
                if facts["rank_no_bank"] in PUBLIC_RANKS:
                    no_bank["all_ranked"].add(race, ticket["kind"], state, yen, 100)
    report["performance"] = {name: {group: t.report() for group, t in sorted(groups.items())}
                             for name, groups in tallies.items()}
    report["performance_no_bank_flat_100"] = {group: t.report() for group, t in sorted(no_bank.items())}
    for name in ("recalculation", "strict", "bank_transitions", "not_evaluable"):
        report[name] = dict(sorted(report[name].items()))
    report["engine"] = {"version": CURRENT_VERSION, "models": sorted(CURRENT)}
    return report


def flat(value, path=""):
    """path<TAB>value lines (the Actions log masks braces, the secret being JSON)."""
    if isinstance(value, dict):
        return [line for key, item in value.items() for line in flat(item, f"{path}.{key}" if path else str(key))] \
            or [f"{path}\t(empty)"]
    if isinstance(value, list):
        return [line for index, item in enumerate(value) for line in flat(item, f"{path}[{index}]")] \
            or [f"{path}\t(empty)"]
    return [f"{path}\t{json.dumps(value, ensure_ascii=False, default=str)}"]


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--start", required=True)
    cli.add_argument("--end", required=True)
    cli.add_argument("--out", type=Path)
    cli.add_argument("--flat", action="store_true", help="print path<TAB>value lines")
    args = cli.parse_args(argv)
    from daily_ops.bank_store import Store, VERSIONS
    try:
        store = Store()
        monthly = [store.read(f"{VERSIONS}/{name}")["payload"] for name in store.names(VERSIONS)]
        config = json.loads((Path(__file__).resolve().parents[1] / "kp-analytics/auth-config.json").read_text("utf-8"))
        report = run(store, args.start, args.end, monthly=monthly, configured=config.get("approvedVirtualPurchase"))
    except Exception as error:  # noqa: BLE001  kind only, never payload or key material
        print(json.dumps({"error": type(error).__name__}))
        return 1
    text = json.dumps(report, ensure_ascii=False, default=str)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print("\n".join(flat(json.loads(text))) if args.flat else text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
