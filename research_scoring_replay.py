"""Read an archived snapshot and replay only its verified pre-race records."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from provenance import inspect
from research_archive import Archive, restore
from rule_validation import validate_models
from run_pipeline import analyze, extract, save_json
from scripts.verify_analytics import get_firestore_client


def replay(restored, output):
    restored = Path(restored)
    raw = restored / "raw"
    index = json.loads((restored / "index.json").read_text(encoding="utf-8"))
    rows = extract(raw)
    statuses = Counter(inspect(row)["snapshot_status"] for row in rows)
    pre_race = [row for row in rows if inspect(row)["snapshot_status"] == "verified_pre_race"]
    archived_counts = {entry["race_id"]: entry["pre_race_rows"] for entry in index.values()}
    replay_counts = Counter(row["race_id"] for row in pre_race)
    if (len(index) != len(archived_counts) or
            set(archived_counts) != {row["race_id"] for row in rows} or
            +Counter(archived_counts) != replay_counts):
        raise ValueError("Archive index and source snapshot provenance disagree")

    predictions = {}
    for key, entry in index.items():
        if entry["pre_race_rows"]:
            path = restored / "indexed" / key / "pre_race.json"
            snapshot = json.loads(path.read_text(encoding="utf-8"))
            if snapshot["status"] != "available" or len(snapshot["riders"]) != entry["pre_race_rows"]:
                raise ValueError("Archived pre-race snapshot disagrees with its index")
            predictions[entry["race_id"]] = snapshot["line_prediction"]
    if any(row["line_prediction"] != (predictions[row["race_id"]] or []) for row in pre_race):
        raise ValueError("Archived and replayed line predictions differ")

    output.mkdir(parents=True, exist_ok=False)
    for directory in ("analysis", "audit"):
        (output / directory).mkdir()
    with (output / "analysis.log").open("w", encoding="utf-8") as log:
        analyze(pre_race, output, log)
    evidence = json.loads((output / "analysis" / "evidence.json").read_text(encoding="utf-8"))
    by_race = {row["race_id"]: row["line"] for row in evidence}
    model_counts = Counter(name for row in evidence for name in row["models"])
    roles = Counter(member["role"] for line in by_race.values() for group in line["groups"]
                    for member in group["members"])
    report = {
        "source_status_counts": dict(statuses), "pre_race_races": len(replay_counts),
        "pre_race_riders": len(pre_race),
        "prediction_membership_by_race": dict(Counter(
            line["reason"] or "valid" for line in by_race.values())),
        "predicted_roles": dict(roles),
        "rank_checks_passed": sum(
            field["rank_check"] is not None for row in evidence for field in row["race_fields"].values()),
        "rank_unavailable_reasons": dict(Counter(
            field["reason"] for row in evidence for field in row["race_fields"].values() if field["reason"])),
        "subtotal_checks_passed": sum(len(row["models"]) for row in evidence),
        "rider_status_counts": dict(Counter(row["status"] for row in evidence)),
        "models": [
            {**rule, "riders_evaluated": model_counts[rule["model"]],
             "decision_statuses": dict(Counter(
                 decision["status"] for row in evidence
                 for decision in row["models"].get(rule["model"], {}).get("checks", {}).values()))}
            for rule in validate_models()
        ],
    }
    save_json(output / "summary.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--restored", type=Path)
    source.add_argument("--archive-id")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.restored:
        if args.out.resolve().is_relative_to(args.restored.resolve()):
            parser.error("--out must be outside --restored")
        report = replay(args.restored, args.out)
    else:
        credential = json.loads(os.environ["FIREBASE_SERVICE_ACCOUNT_JSON"])
        with TemporaryDirectory() as temporary:
            restored = Path(temporary) / "restored"
            restore(args.archive_id, restored, Archive(get_firestore_client(), credential))
            report = replay(restored, args.out)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
