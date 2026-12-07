"""Audit archived normalized A3 snapshots and produce deterministic evidence."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path

from scoring.v22.engine import CONFIG, ROOT, load_config, score_race
from scoring.v22.independent import check_derived_ranks, discrepancies


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def fingerprint(value):
    return sha256(encode(value).encode()).hexdigest()


def write_csv(path, rows, columns):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def report(archives, bank_path, output):
    config, rules = load_config()
    banks = json.loads(bank_path.read_text(encoding="utf-8"))
    counts = Counter()
    outputs, mismatches = [], []
    seen = set()
    for archive in archives:
        for path in sorted(archive.rglob("pre_race_snapshot.json")):
            rows = json.loads(path.read_text(encoding="utf-8"))
            active = [row for row in rows if not row["withdrawn"]]
            if not active or {row["features"].get("grade", {}).get("value") for row in active} != {"A3"}:
                continue
            first = active[0]
            key = (first["race_date"], first["venue_code"], first["race_number"])
            if key in seen:
                raise ValueError(f"Multiple archived captures for {key}")
            seen.add(key)
            cutoff = first["captured_at"]
            result = score_race(rows, cutoff, banks, config, rules)
            if encode(result) == encode(score_race(list(reversed(rows)), cutoff, banks, config, rules)):
                counts["reproducible_races"] += 1
            else:
                mismatches.append(dict(race_id="/".join(map(str, key)), car_number=None, item="replay",
                                       expected=fingerprint(result), observed="different", reason="run_differs"))
            matches, differences = discrepancies(rows, result)
            for car, expected, actual in check_derived_ranks(rows):
                counts["rank_comparisons"] += 1
                if expected is not None and actual == expected:
                    counts["rank_matches"] += 1
                else:
                    differences.append(dict(race_id="/".join(map(str, key)), car_number=car,
                                            item="derived_score_rank", expected=expected, observed=actual,
                                            reason="rank_cannot_be_reproduced"))
            counts["research_item_matches"] += matches
            counts["research_races_matched"] += not differences
            counts["verified_riders"] += len(active)
            counts["formal_scored_races"] += result["score"] is not None
            counts["bank_available_races"] += result["race_items"][0]["inputs"]["availability"] == "available"
            mismatches.extend(differences)
            outputs.append(result)

    outputs.sort(key=lambda row: (row["race_date"], row["venue_code"], row["race_number"]))
    if not outputs:
        raise ValueError("No archived A3 races found")
    output.mkdir(parents=True, exist_ok=True)
    detail = []
    for race in outputs:
        key = {field: race[field] for field in
               ("race_date", "venue_code", "race_number", "capture_id", "source_url", "source_sha256",
                "captured_at", "cutoff", "scheduled_start_at")}
        groups = [(None, race["race_items"])]
        groups.extend((candidate["car_number"], candidate["items"]) for candidate in race["candidates"])
        for car, checks in groups:
            detail.extend(dict(key, car_number=car, item=row["item"], inputs=encode(row["inputs"]),
                               condition=row["condition"], points=row["points"], status=row["status"],
                               research=encode(row["research"]), research_formula=row["research_formula"])
                          for row in checks)
    write_csv(output / "race_items.csv", detail, list(detail[0]))
    write_csv(output / "discrepancies.csv", mismatches,
              ["race_id", "car_number", "item", "expected", "observed", "reason"])
    summary = dict(
        evaluation_items=len(config["items"]), formal_functional_items=0,
        unresolved_items=len(config["items"]), research_items_checked=5,
        formal_scored_races=counts["formal_scored_races"], formal_matches=0,
        formal_scoring_possible=False, formal_independent_comparison="not_run_no_approved_rules",
        races=len(outputs), differences=len(mismatches),
        research_item_comparisons=5 * counts["verified_riders"],
        research_item_matches=counts["research_item_matches"], research_races_matched=counts["research_races_matched"],
        derived_rank_comparisons=counts["rank_comparisons"], derived_rank_matches=counts["rank_matches"],
        reproducible_races=counts["reproducible_races"], verified_riders=counts["verified_riders"],
        bank_available_races=counts["bank_available_races"],
        result_sha256=fingerprint(outputs), bank_input_sha256=sha256(bank_path.read_bytes()).hexdigest(),
        configuration_sha256=sha256(CONFIG.read_bytes()).hexdigest(),
        research_rules_sha256=sha256((ROOT / config["research_rules"]).read_bytes()).hexdigest(),
        input_archive_ids=sorted(path.name.removeprefix("replay-") for path in archives),
    )
    (output / "validation.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                            encoding="utf-8")
    if mismatches or counts["formal_scored_races"]:
        raise ValueError("See discrepancies.csv for independent verification failures")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, action="append", required=True)
    cli.add_argument("--banks", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    report(args.archive, args.banks, args.out)
