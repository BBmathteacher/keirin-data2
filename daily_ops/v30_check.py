"""Read-only check of one stored day of Ver.3.0 analysis (administrator-only production Firestore).

Reads kr_analytics_daily_v1/{day} (approved SS/S/A/B races) and kr_admin_v1/internal_daily/days/{day}
(every race) with the kr-publisher account, and checks, printing counts only (no race or rider data):
  - envelope: race_keys equal the races, no duplicate race;
  - every approved race is a Ver.3.0 model of the catalog, its raw score is within the model maximum,
    the breakdown sums to the score, score_100 = score x 100 / maximum (2 decimals, half up), the rank
    follows rank_policy.json and is one of SS/S/A/B;
  - the bank adjustment equals an independent recalculation: the ranking of the model's finishing method
    (challenge and escape: escape, makuri: makuri, sashi: sashi) recomputed from the evidence CSV for
    the 2026-12 version, or the stored monthly version applicable at the race's cutoff; a venue
    without a ranking scores 0;
  - every approved race appears in the internal document with the same model, score and rank;
  - internal scored rows follow the rank policy as well;
  - the results document (kr_analytics_results_v1/{day}), when present, has each race once.

  python -m daily_ops.v30_check --day 2026-12-10
"""
import argparse
from collections import Counter
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
import json
from pathlib import Path
import sys

from daily_ops.bank_store import VERSIONS, Store
from provenance import timestamp
from scoring.seven.models import CURRENT, CURRENT_VERSION
from scoring.seven.ranks import rank_of
from scoring.v30 import oracle

DISPLAY_FIELDS = ("venue_name", "grade", "period", "captured_at")

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "scoring/seven/evidence/2026-12/bank_characteristics.csv"
PUBLIC_RANKS = ("SS", "S", "A", "B")
REPOSITORY_VERSION = {"version": "2026-12-men", "period_end": "2026-11-30", "available_at": "2026-12-05T21:11:51+09:00"}


def method_of(model):
    return "escape" if model == "challenge" else model.split("_", 1)[1]


def hundred(score, maximum):
    exact = Fraction(str(score)) * 100 / maximum
    return exact, float((Decimal(exact.numerator) / Decimal(exact.denominator)).quantize(Decimal("0.01"), ROUND_HALF_UP))


def unwire(value):
    kind, data = next(iter(value.items()))
    if kind == "mapValue":
        return {k: unwire(v) for k, v in data.get("fields", {}).items()}
    if kind == "arrayValue":
        return [unwire(v) for v in data.get("values", [])]
    if kind == "integerValue":
        return int(data)
    if kind == "doubleValue":
        return float(data)
    if kind == "nullValue":
        return None
    return data


def document(store, path):
    code, body = store.request("/" + path)
    if code == 404:
        return None
    if code != 200:
        raise RuntimeError(f"read failed: {code}")
    return unwire({"mapValue": {"fields": body["fields"]}})


def expected_bank(venue, model, cutoff, day, monthly, reference):
    """(version name, points) for the version the engine must have chosen (see scoring.v30.banks.bank_item)."""
    method = method_of(model)
    versions = [REPOSITORY_VERSION | {"table": {code: points for code, (_, points) in reference[method].items()}}]
    for version in monthly:
        versions.append({k: version[k] for k in ("version", "period_end", "available_at")} |
                        {"table": {code: row["points"] for code, row in version["methods"][method].items()}})
    usable = [v for v in versions if timestamp(v["available_at"]) <= timestamp(cutoff)
              and date.fromisoformat(v["period_end"]) < date.fromisoformat(day)]
    if not usable:
        return None, 0
    chosen = max(usable, key=lambda v: (v["period_end"], timestamp(v["available_at"])))
    return chosen["version"], chosen["table"].get(venue, 0)


def venue_table():
    from daily_ops.approve import venue_names
    return venue_names()


def check(public, internal, day, monthly=(), reference=None, venues=None):
    reference = reference or oracle.bank_reference(CSV)
    venues = venues or venue_table()
    missing_fields = Counter()
    issues, ranks, models, banks, versions = Counter(), Counter(), Counter(), Counter(), Counter()
    report = {"day": day, "public_document": public is not None, "internal_document": internal is not None}
    internal_rows = {}
    if internal is not None:
        for row in internal["races"]:
            key = (row["venue_code"], row["race_number"])
            if key in internal_rows:
                issues["internal_duplicate_race"] += 1
            internal_rows[key] = row
            if row.get("venue_name") is not None and row["venue_name"] != venues.get(row["venue_code"]):
                issues["internal_venue_name_differs_from_code"] += 1
            for name in DISPLAY_FIELDS:
                if row.get(name) in (None, ""):
                    missing_fields[f"{row['scoring']['status']}:{name}"] += 1
            scoring = row["scoring"]
            if scoring["status"] == "internal_scored":
                model = row.get("model_id")
                if model not in CURRENT:
                    issues["internal_unknown_model"] += 1
                    continue
                exact, shown = hundred(scoring["score"], CURRENT[model][1])
                if rank_of(exact) != scoring["rank"]:
                    issues["internal_rank_differs_from_policy"] += 1
        report["internal_races"] = len(internal["races"])
        report["internal_status"] = dict(Counter(r["scoring"]["status"] for r in internal["races"]))
        report["internal_ranks"] = dict(Counter(r["scoring"].get("rank") for r in internal["races"]
                                                if r["scoring"]["status"] == "internal_scored"))
    if public is not None:
        races = public["races"]
        keys = [(r["venue_code"], r["race_number"]) for r in races]
        if len(set(keys)) != len(keys):
            issues["public_duplicate_race"] += 1
        if [(k["venue_code"], k["race_number"]) for k in public["race_keys"]] != keys:
            issues["race_keys_differ"] += 1
        if public["race_date"] != day:
            issues["race_date_differs"] += 1
        for race in races:
            analysis, scoring = race["analysis"], race["scoring"]
            model, version = analysis["model"]["name"], analysis["model"]["version"]
            models[model] += 1
            if race.get("venue_name") != venues.get(race["venue_code"]):
                issues["venue_name_differs_from_code"] += 1
            for name in DISPLAY_FIELDS:
                if race.get(name) in (None, ""):
                    issues[f"public_missing_{name}"] += 1
            if version != CURRENT_VERSION or model not in CURRENT:
                issues["not_a_v30_model"] += 1
                continue
            maximum = CURRENT[model][1]
            score = Fraction(str(scoring["score"]))
            if not 0 <= score <= maximum:
                issues["score_out_of_range"] += 1
            if sum(Fraction(str(e["points"])) for e in analysis["breakdown"]) != score:
                issues["breakdown_does_not_sum"] += 1
            exact, shown = hundred(scoring["score"], maximum)
            if analysis.get("score_100") != shown:
                issues["score_100_differs"] += 1
            if scoring["rank"] != rank_of(exact) or scoring["rank"] not in PUBLIC_RANKS:
                issues["rank_differs_from_policy"] += 1
            ranks[scoring["rank"]] += 1
            chosen, points = expected_bank(race["venue_code"], model, scoring["scored_at"],
                                           day, monthly, reference)
            versions[chosen] += 1
            banks[str(analysis["bank_adjustment"])] += 1
            if Fraction(str(analysis["bank_adjustment"])) != points:
                issues["bank_adjustment_differs"] += 1
            bank_entries = [e for e in analysis["breakdown"] if e["label"] == "バンク補正"]
            if len(bank_entries) != 1 or Fraction(str(bank_entries[0]["points"])) != points:
                issues["bank_breakdown_differs"] += 1
            stored = internal_rows.get((race["venue_code"], race["race_number"]))
            if stored is None:
                issues["approved_race_not_in_internal"] += 1
            elif (stored.get("model_id"), stored["scoring"].get("score"), stored["scoring"].get("rank")) != (
                    model, scoring["score"], scoring["rank"]):
                issues["approved_race_differs_from_internal"] += 1
        report |= {"public_races": len(races), "public_ranks": dict(ranks), "public_models": dict(models),
                   "bank_points": dict(sorted(banks.items())), "bank_versions": dict(versions)}
    # Display facts the internal rows lack (shown as 欠損 on the administrator screen). Rows stored
    # before the fix keep them missing: the capture time cannot be recovered and is never guessed.
    report["internal_missing_display_fields"] = dict(sorted(missing_fields.items()))
    if missing_fields:
        issues["internal_rows_missing_display_fields"] = sum(missing_fields.values())
    report["issues"] = dict(sorted(issues.items()))
    report["ok"] = report["public_document"] and report["internal_document"] and not issues
    return report


def check_results(results, public, day):
    """Results document of the day: one row per race (no duplicate), race_keys equal the rows, and
    which approved races already have a result. Counts only."""
    if results is None:
        return {"results_document": False}
    issues = Counter()
    keys = [(r["venue_code"], r["race_number"]) for r in results["races"]]
    if len(set(keys)) != len(keys):
        issues["duplicate_result_race"] += 1
    if [(k["venue_code"], k["race_number"]) for k in results["race_keys"]] != keys:
        issues["race_keys_differ"] += 1
    if results["race_date"] != day:
        issues["race_date_differs"] += 1
    for row in results["races"]:
        places = row.get("places", [])
        cars = [p["car_number"] for p in places]
        if len(set(cars)) != len(cars):
            issues["duplicate_rider_result"] += 1
        if row["status"] == "final" and not any(p["place"] == 1 for p in places):
            issues["final_without_winner"] += 1
        placed = sorted(p["place"] for p in places if p["status"] == "placed")
        # Competition order: 1, 2, 3 ... with ties sharing a place (1, 1, 3).
        if any(place != index + 1 and (index == 0 or place != placed[index - 1]) for index, place in enumerate(placed)):
            issues["finishing_order_gap"] += 1
        kinds = [(p["kind"], tuple(p["cars"] or [])) for p in row.get("payouts", [])]
        if len(set(kinds)) != len(kinds):
            issues["duplicate_payout"] += 1
        for kind in row.get("complete_ticket_types", []):
            if not any(p["kind"] == kind and p["status"] == "ok" and p["yen"] for p in row.get("payouts", [])):
                issues["complete_ticket_without_payout"] += 1
    by_key = {(r["venue_code"], r["race_number"]): r for r in results["races"]}
    linked = Counter()
    for race in (public or {}).get("races", []):
        result = by_key.get((race["venue_code"], race["race_number"]))
        if result is None:
            continue
        for ticket in race["analysis"].get("tickets", []):
            pair = sorted(ticket.get("cars") or [])
            settled = ticket["kind"] in result.get("complete_ticket_types", [])
            hit = settled and any(p["kind"] == ticket["kind"] and p["status"] == "ok" and sorted(p["cars"] or []) == pair
                                  for p in result.get("payouts", []))
            linked[f"{ticket['kind']}:{'hit' if hit else 'miss' if settled else 'unsettled'}"] += 1
    approved = {(r["venue_code"], r["race_number"]) for r in (public or {}).get("races", [])}
    report = {"results_document": True, "result_races": len(keys),
              "result_venues": {f"{v} {venue_table().get(v)}": n for v, n in sorted(Counter(v for v, _ in keys).items())},
              "result_status": dict(Counter(r["status"] for r in results["races"])),
              "result_payout_kinds": dict(Counter(p["kind"] for r in results["races"] for p in r.get("payouts", [])
                                                  if p["status"] == "ok")),
              "approved_ticket_outcomes": dict(sorted(linked.items())),
              "approved_with_result": len(approved & set(keys)), "approved_without_result": len(approved - set(keys)),
              "result_issues": dict(sorted(issues.items()))}
    report["results_ok"] = not issues
    return report


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--day", required=True)
    args = cli.parse_args(argv)
    try:
        store = Store()
        monthly = [store.read(f"{VERSIONS}/{name}")["payload"] for name in store.names(VERSIONS)]
        public = document(store, f"kr_analytics_daily_v1/{args.day}")
        report = check(public, document(store, f"kr_admin_v1/internal_daily/days/{args.day}"), args.day, monthly)
        report |= check_results(document(store, f"kr_analytics_results_v1/{args.day}"), public, args.day)
    except Exception as error:  # noqa: BLE001  kind only, never payload or key material
        print(json.dumps({"error": type(error).__name__}))
        return 1
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] and report.get("results_ok", True) else 2


if __name__ == "__main__":
    sys.exit(main())
