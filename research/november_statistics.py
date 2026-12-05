"""Build an isolated Statistics presentation candidate from frozen STEP 8 data."""
import argparse
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

from research.november_backtest import (
    KEY, MODES, RELEASE, key, load_reference, read_csv, save_csv, settle_race,
)


def package(frozen, digest, outcomes, output):
    from scoring.seven.metrics import MODELS, TICKETS, band, normalize_score, wilson

    payload = frozen.read_bytes()
    if sha256(payload).hexdigest() != digest:
        raise ValueError("frozen digest mismatch")
    data = json.loads(payload)
    if data["reference"] != RELEASE:
        raise ValueError("unexpected scoring release")
    integrated = data["races"]
    models = data["model_races"]
    indices = [defaultdict(list), defaultdict(list)]
    for index, name in zip(indices, ("results.csv", "payouts.csv"), strict=True):
        for row in read_csv(outcomes / name):
            index[key(row)].append(row)

    report = {"series": "research_backtest", "quality": "B", "period": "2026-11",
              "frozen_sha256": digest, "model_commit": RELEASE, "policy": "research_100_yen",
              "official_statistics_eligible": False, "conditions": {}}
    flat, audits = [], []
    for mode in MODES:
        sections = {}
        for model in (*MODELS, "integrated"):
            pool = integrated if model == "integrated" else models
            rows = [r for r in pool if r["mode"] == mode and (model == "integrated" or r["model_id"] == model)]
            if len({key(r) for r in rows}) != len(rows):
                raise ValueError(f"duplicate race in {mode}/{model}")
            counts = Counter(r["status"] for r in rows)
            bins = defaultdict(list)
            for row in rows:
                if row["status"] != "scored":
                    continue
                normalized = normalize_score(row["model_id"], row["score"])
                independent = min(19, row["score"] * 20 // MODELS[row["model_id"]])
                if band(normalized) != row["score_band"] or row["score_band"] != independent:
                    raise ValueError("score band discrepancy")
                found = [index[key(row)] for index in indices]
                settlement = settle_race(row, *found)
                bins[independent].append((normalized, settlement))
                audits.extend(dict(zip(KEY, key(row))) | dict(condition=mode, model=model, ticket=ticket,
                              status=state, yen=yen) for ticket, (state, yen) in settlement.items())
            ticket_rows = []
            for slot in range(20):
                items = bins[slot]
                for ticket in TICKETS:
                    outcomes_by_ticket = [settlement[ticket] for _, settlement in items]
                    valid = [(state, yen) for state, yen in outcomes_by_ticket if state in ("hit", "miss")]
                    hits = sum(state == "hit" for state, _ in valid)
                    payout = sum(yen for _, yen in valid)
                    size = len(valid)
                    average = sum((score for score, settled in items if settled[ticket][0] in ("hit", "miss")),
                                  Fraction()) / size if size else None
                    interval = wilson(hits, size)
                    row = dict(label=f"{5*slot}〜{5*slot+5}" + ("" if slot == 19 else "未満"),
                               ticket=ticket, scored=len(items), eligible=size, hits=hits,
                               unresolved=len(items)-size, returnRate=float(Fraction(payout,size)) if size else None,
                               hitRate=float(Fraction(hits*100,size)) if size else None,
                               averageScore=float(average) if average is not None else None,
                               ci95_low=interval[0], ci95_high=interval[1], payout_yen=payout,
                               stake_yen=100*size)
                    ticket_rows.append(row)
                    flat.append(dict(condition=mode, model=model, **row))
            if sum(len(items) for items in bins.values()) != counts["scored"]:
                raise ValueError("band counts differ from scored race counts")
            for ticket in TICKETS:
                lines = [r for r in ticket_rows if r["ticket"] == ticket]
                source = [a for a in audits if a["condition"] == mode and a["model"] == model and a["ticket"] == ticket]
                valid = [a for a in source if a["status"] in ("hit", "miss")]
                if (sum(r["eligible"] for r in lines), sum(r["hits"] for r in lines), sum(r["payout_yen"] for r in lines)) != (
                        len(valid), sum(a["status"] == "hit" for a in valid), sum(a["yen"] for a in valid)):
                    raise ValueError("presentation totals differ from race-level settlement")
            audit_rows = [a for a in audits if a["condition"] == mode and a["model"] == model]
            unlinked = {key(a) for a in audit_rows if a["status"] in
                        ("result_missing", "roster_mismatch", "outcome_provenance_mismatch")}
            sections[model] = {"counts": dict(counts), "unlinked_races": len(unlinked),
                               "settlement_statuses": dict(Counter(a["status"] for a in audit_rows)),
                               "rows": ticket_rows}
        report["conditions"][mode] = sections
    output.mkdir(parents=True, exist_ok=False)
    save_csv(output / "seven_model_bands.csv", flat)
    save_csv(output / "settlement_audit.csv", audits, (*KEY, "condition", "model", "ticket", "status", "yen"))
    (output / "statistics-candidate.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                                      encoding="utf-8")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("reference", "frozen", "outcomes", "out"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--digest", required=True)
    args = cli.parse_args()
    load_reference(args.reference)
    package(args.frozen, args.digest, args.outcomes, args.out)


if __name__ == "__main__":
    main()
