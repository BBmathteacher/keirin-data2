"""Recompute official scores independently on archived pre-race snapshots."""
import argparse
from collections import Counter
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from scoring.v22.official.banks import load_registry
from scoring.v22.official.engine import score_race
from scoring.v22.official.oracle import reference

HERE = Path(__file__).parent


def encode(value):
    def decimal(value):
        if isinstance(value, Decimal):
            return str(value)
        raise TypeError(type(value).__name__)
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=decimal, allow_nan=False)


def compare(result, independent):
    fields = ("status", "reason", "score", "raw_sum", "selected_car_number", "bank_data_version",
              "bank_missing", "bank_overlap", "contest", "missing")
    for field in fields:
        yield None, field, independent[field], result[field]
    actual = {c["car_number"]: c for c in result["candidates"]}
    if actual.keys() != independent["candidates"].keys():
        yield None, "candidate_set", sorted(independent["candidates"]), sorted(actual)
    for car in sorted(actual.keys() & independent["candidates"].keys()):
        candidate = actual[car]
        expected = independent["candidates"][car]
        for field in ("status", "reason", "score", "second_car_number", "missing", "raw_sum"):
            yield car, field, expected.get(field), candidate.get(field)
        points = {key: value["points"] for key, value in candidate["items"].items()}
        for key in sorted(points.keys() | expected["items"].keys()):
            yield car, key, expected["items"].get(key, "missing"), points.get(key, "missing")


def save(path, rows, fields):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fields.split(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def compare_revision(baseline, races, output):
    fields = ("status", "score", "selected_car", "reason")
    with baseline.open(encoding="utf-8-sig", newline="") as handle:
        before = list(csv.DictReader(handle))
    old = {(row["race"], row["capture_id"], row["cutoff"]): row for row in before}
    if len(old) != len(before) or set(old) != {(r["race"], r["capture_id"], r["cutoff"]) for r in races}:
        raise ValueError("baseline must contain exactly the same race captures and cutoffs")
    changes = Counter()
    rows = []
    for after in races:
        key = (after["race"], after["capture_id"], after["cutoff"])
        previous = old[key]
        row = {field: after[field] for field in ("race", "capture_id", "cutoff")}
        for field in fields:
            value = "" if after[field] is None else str(after[field])
            different = previous[field] != value
            row.update({f"{field}_before": previous[field], f"{field}_after": value,
                        f"{field}_changed": different})
            changes[field] += different
        rows.append(row)
    save(output / "revision_comparison.csv", rows, " ".join(rows[0]))
    return {"races": len(rows), **{f"{key}_changes": changes[key] for key in fields}}


def report(archives, registry, annotations, output, baseline=None):
    counts = Counter()
    race_rows, items, gaps, differences = [], [], [], []
    used = set()
    scored_digests = []
    seen = set()
    for archive in sorted(archives):
        for path in sorted(archive.rglob("pre_race_snapshot.json")):
            rows = json.loads(path.read_text(encoding="utf-8"))
            active = [row for row in rows if not row["withdrawn"]]
            if not active or {r["features"]["grade"]["value"] for r in active} != {"A3"}:
                continue
            first = active[0]
            race = "/".join(str(first[field]) for field in ("race_date", "venue_code", "race_number"))
            if race in seen:
                raise ValueError(f"multiple captures for {race}")
            seen.add(race)
            capture = first["capture_id"]
            annotation = annotations.get(capture, {})
            if annotation:
                used.add(capture)
            cutoff = first["captured_at"]
            result = score_race(rows, cutoff, registry, annotation)
            independent = reference(rows, cutoff, registry, annotation)
            counts[result["status"]] += 1
            counts["bank_fallback"] += result["bank_missing"] is True
            same_replay = encode(result) == encode(score_race(rows[::-1], cutoff, registry, annotation))
            counts["reproducible"] += same_replay
            checks = list(compare(result, independent))
            diff = [dict(race=race, car=car, item=key, expected=encode(expected), actual=encode(actual),
                         reason="independent_implementation_differs")
                    for car, key, expected, actual in checks if expected != actual]
            if not same_replay:
                diff.append(dict(race=race, car=None, item="replay", expected="identical", actual="different",
                                 reason="input_order_changed_result"))
            differences.extend(diff)
            counts["comparisons"] += len(checks)
            counts["comparison_matches"] += sum(expected == actual for _, _, expected, actual in checks)
            counts["races_matched"] += not diff
            if result["status"] == "scored":
                counts["scored_races_matched"] += not diff
            scored_digests.append((race, sha256(encode(result).encode()).hexdigest()))
            race_rows.append(dict(race=race, capture_id=capture, cutoff=cutoff,
                                  status=result["status"], reason=result["reason"],
                                  score=result["score"], independent_score=independent["score"],
                                  raw_sum=result["raw_sum"], independent_raw_sum=independent["raw_sum"],
                                  selected_car=result["selected_car_number"],
                                  independent_car=independent["selected_car_number"],
                                  bank_version=result["bank_data_version"], bank_missing=result["bank_missing"],
                                  bank_overlap=result["bank_overlap"], contest=result["contest"],
                                  agreement=not diff, reproducible=same_replay))
            for candidate in result["candidates"]:
                car = candidate["car_number"]
                for key, item in candidate["items"].items():
                    items.append(dict(race=race, capture_id=capture, car=car, second=candidate["second_car_number"],
                                      item=key, points=item["points"], inputs=encode(item["inputs"]),
                                      condition=item["condition"], candidate_score=candidate["score"],
                                      candidate_raw_sum=candidate["raw_sum"],
                                      independent_points=independent["candidates"].get(car, {}).get("items", {}).get(key)))
                if candidate["status"] != "scored":
                    gaps.append(dict(race=race, car=car, status=candidate["status"], reason=candidate["reason"],
                                     missing=encode(candidate["missing"])))
            if result["status"] != "scored":
                gaps.append(dict(race=race, car=None, status=result["status"],
                                 reason=result["reason"], missing=encode(result["missing"])))
            if result["bank_missing"]:
                gaps.append(dict(race=race, car=None, status="fallback", reason="bank_unavailable_as_of",
                                 missing='["bank"]'))
    if not seen or set(annotations) - used:
        raise ValueError("missing input archive or annotation capture")
    output.mkdir(exist_ok=True, parents=True)
    save(output / "races.csv", race_rows,
         "race capture_id cutoff status reason score independent_score raw_sum independent_raw_sum "
         "selected_car independent_car bank_version bank_missing bank_overlap contest agreement reproducible")
    save(output / "race_items.csv", sorted(items, key=lambda item: (item["race"], item["car"], item["item"])),
         "race capture_id car second item points inputs condition candidate_score candidate_raw_sum independent_points")
    save(output / "unscored_missing.csv", gaps, "race car status reason missing")
    save(output / "discrepancies.csv", differences, "race car item expected actual reason")
    summary = {
        "model_version": "2.2", "races_examined": len(seen),
        "scored_races": counts["scored"], "unscored_races": counts["unscored"],
        "excluded_races": counts["excluded"], "bank_zero_fallback_races": counts["bank_fallback"],
        "all_races_matching": counts["races_matched"], "scored_races_matching": counts["scored_races_matched"],
        "scored_race_agreement_pct": 100 * counts["scored_races_matched"] / counts["scored"] if counts["scored"] else None,
        "scored_item_comparisons": len(items),
        "scored_item_matches": sum(row["points"] == row["independent_points"] for row in items),
        "comparisons": counts["comparisons"], "comparison_matches": counts["comparison_matches"],
        "discrepancies": len(differences), "reproducible_races": counts["reproducible"],
        "official_output_sha256": sha256(encode(sorted(scored_digests)).encode()).hexdigest(),
        "rules_sha256": sha256((HERE / "rules.json").read_bytes()).hexdigest(),
        "bank_registry_sha256": sha256(encode(registry).encode()).hexdigest(),
        "annotations_sha256": sha256(encode(annotations).encode()).hexdigest(),
    }
    if baseline is not None:
        summary["revision_comparison"] = compare_revision(baseline, race_rows, output)
    (output / "validation.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if differences:
        raise ValueError("independent comparison failed; see discrepancies.csv")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, action="append", required=True)
    cli.add_argument("--bank-dir", type=Path, action="append", default=[])
    cli.add_argument("--annotations", type=Path, required=True)
    cli.add_argument("--baseline", type=Path, help="pre-change races.csv for the same captures")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    report(args.archive, load_registry([HERE / "banks", *args.bank_dir]),
           json.loads(args.annotations.read_text(encoding="utf-8")), args.out, args.baseline)


if __name__ == "__main__":
    main()
