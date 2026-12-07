"""Compare strict, no-bank and December retrospective scoring on saved captures."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from provenance import timestamp
from scoring.a12.replay import encoded, read
from scoring.seven.metrics import display, normalize_score
from scoring.seven.replay import EVIDENCE, HERE, entries, evaluate, freeze, table
from scoring.s_official.engine import HERE as S_HOME
from scoring.v22.official.banks import load_registry

MONTH = "2026-12"
BANK_PATHS = (HERE.parent / "v22/official/banks", HERE.parent / "a12/banks", S_HOME / "banks")


def key(row):
    return row["race_date"], row["venue_code"], row["race_number"], row["group"]


def annotations(record):
    """Report the bank component of the selected candidate, including missing zeroes."""
    division, audit = record["division"], record["audit"]
    if division == "challenge":
        bank = audit.get("shared_items", {}).get("bank")
        groups = dict.fromkeys(("challenge", "all_final"), bank if audit["status"] == "scored" else None)
    else:
        groups = {f"{division}_{model}": (result["winner"] or {}).get("items", {}).get("bank")
                  for model, result in audit["models"].items()}
        representative = audit["integrated"].get("representative")
        bank = groups.get(f"{division}_{representative}")
        groups.update({f"{division}_integrated": bank, "all_final": bank})
    for row in entries(record):
        bank = groups[row["group"]]
        yield row | {
            "bank_points": bank["points"] if bank else None,
            "bank_version": bank["inputs"]["version"] if bank else None,
            "bank_missing": bank["inputs"]["missing"] if bank else None,
        }


def run(archives, output):
    registries = [load_registry([path]) for path in BANK_PATHS]
    december = [[row for row in registry if row["version"] == MONTH] for registry in registries]
    if any(len(registry) != 1 for registry in december):
        raise ValueError("December bank version is required for each division")
    research_cutoff = max((registry[0]["available_at"] for registry in december), key=timestamp)

    def replay(banks, **options):
        challenge, a12, s = banks
        return freeze(archives, read(EVIDENCE / "s-annotations.json"), s,
                      a_banks=a12, challenge_banks=challenge, **options)

    no_bank = replay([[], [], []])
    strict = replay(registries)
    retrospective = replay(december, research_bank_cutoff=research_cutoff)
    if any(not r["audit"]["race_date"].startswith(MONTH + "-") for r in retrospective):
        raise ValueError("retrospective cohort must consist of December races")

    cohorts = {"no_bank": no_bank, "strict": strict, "retrospective": retrospective}
    # Read outcomes only after all predictions have been calculated and fingerprinted.
    digests = {mode: sha256("".join(encoded(r) + "\n" for r in records).encode()).hexdigest()
               for mode, records in cohorts.items()}
    output.mkdir(parents=True, exist_ok=True)
    outcomes = [[row for root in archives for path in sorted(root.rglob(name)) for row in read(path)]
                for name in ("official_result.json", "payout.json")]
    for mode, records in cohorts.items():
        directory = output / mode
        evaluate(records, *outcomes, directory)
        (directory / "frozen.sha256").write_text(digests[mode] + "\n", encoding="utf-8")

    indexed = {mode: {key(row): row for record in records for row in annotations(record)}
               for mode, records in cohorts.items()}
    comparisons = []
    changes = Counter()
    for identity, baseline in sorted(indexed["no_bank"].items()):
        row = dict(zip(("race_date", "venue_code", "race_number", "group"), identity, strict=True))
        for mode, values in indexed.items():
            result = values[identity]
            for field in ("score", "raw_sum", "model_id", "adopted_models", "lead", "partner", "status", "reason",
                          "bank_points", "bank_version", "bank_missing"):
                row[f"{mode}_{field}"] = result[field]
            points = normalize_score(result["model_id"], result["score"]) if result["score"] is not None else None
            row[f"{mode}_100_exact"] = str(points) if points is not None else None
            row[f"{mode}_100_display"] = display(points)
            if mode != "no_bank":
                for field in ("score", "model_id", "adopted_models", "lead", "partner", "status"):
                    if result[field] != baseline[field]:
                        changes[f"{mode}:{row['group']}:{field}"] += 1
        comparisons.append(row)
    table(output, "comparison", comparisons)
    if digests["strict"] != (EVIDENCE / "frozen.sha256").read_text(encoding="utf-8").strip():
        raise ValueError("historical strict results changed for the fixed December archive")
    (output / "summary.json").write_text(json.dumps(
        {"independent_matches_per_mode": len(strict), "retrospective_bank_cutoff": research_cutoff,
         "version": MONTH, "digests": digests, "changed_fields": changes}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", action="append", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    run(args.archive, args.out)
