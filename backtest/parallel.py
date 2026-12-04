"""Audit and pair already-saved race captures without accessing production."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from backtest.engine import (KEY, MODEL_KEY, RACE_KEY, SCORE_FIELDS, digest, encode, freeze,
                             is_digest, join_outcome, key, read_rows)
from collection.kdreams import identity
from collection.replay import replay, verify_source
from provenance import timestamp
from scoring.formal import snapshot_context

KINDS = ("pre_race_snapshot", "observed_racecard", "official_result")
STATUS = ("matched", "mismatch", "missing", "time_unknown")
COUNT_FIELDS = ("pre_race_riders", "result_riders", "matched_riders", "mismatched_riders",
                "missing_result_riders", "missing_pre_race_riders", "observed_riders",
                "unknown_time_riders", "duplicate_records", "acquisition_failures")
FIELDS = (*RACE_KEY, "status", "reason", *COUNT_FIELDS, "scheduled_start_at",
          "pre_race_captured_at", "observed_captured_at", "result_captured_at",
          "required_record", "required_timing")
TIMING = {"pre_race": "before_scheduled_start", "official_result": "after_official_confirmation",
          "pre_race_and_result": "before_scheduled_start_and_after_official_confirmation",
          "timestamped_original": "use_original_timestamps_without_imputation"}


def time_or_none(value):
    try:
        return timestamp(value)
    except (ValueError, TypeError, AttributeError):
        return None


def race_key_from_path(path, root):
    day, venue, race = path.relative_to(root).parts[:3]
    if len(race) != 2 or not race.isascii() or not race.isdecimal():
        raise ValueError("invalid race directory")
    return key(dict(zip(KEY, (day, venue, int(race), 1))))[:3]


def normalized_sources(roots, result_source=None):
    buckets = defaultdict(lambda: defaultdict(list))
    counters = defaultdict(Counter)
    for root in roots:
        if not root.is_dir():
            raise ValueError(f"normalized directory missing: {root}")
        journal = root / "races.jsonl"
        if journal.is_file():
            for line in journal.read_text(encoding="utf-8").splitlines():
                event = json.loads(line)
                if not event.get("error") and not event.get("issues"):
                    continue
                try:
                    if "race_key" in event and "race_id" not in event:
                        race = key(dict(zip(KEY, (*event["race_key"], 1))))[:3]
                    else:
                        date, venue, number = identity(event["race_id"]).values()
                        race = (date, venue, int(number))
                except (TypeError, ValueError, KeyError):
                    counters[None]["unkeyed_errors"] += 1
                    continue
                if event.get("error"):
                    if "duplicate" in event["error"].lower():
                        counters[race]["structural_errors"] += 1
                    else:
                        counters[race]["acquisition_failures"] += 1
                elif set(event["issues"]) - {"legacy"}:
                    counters[race]["structural_errors"] += 1
        found = False
        kinds = KINDS
        if result_source is not None:
            kinds = ("official_result",) if root == result_source else KINDS[:2]
        for kind in kinds:
            for path in sorted(root.glob(f"*/*/*/{kind}.json")):
                found = True
                race = race_key_from_path(path, root)
                seen = set()
                for row in read_rows(path):
                    try:
                        row_key = key(row)
                        if row_key[:3] != race or row["record_type"] != kind:
                            raise ValueError("record/path race or type mismatch")
                        capture = row["capture_id"]
                        if not is_digest(capture):
                            raise ValueError("invalid capture ID")
                    except (ValueError, KeyError, TypeError):
                        counters[race]["key_errors"] += 1
                        continue
                    identifier = (capture, row_key[-1])
                    if identifier in seen:
                        counters[race]["structural_errors"] += 1
                    seen.add(identifier)
                    buckets[race][kind].append(row)
        if not found and not journal.is_file():
            raise ValueError(f"no normalized records or acquisition journal: {root}")
    return buckets, counters


def captures(rows):
    groups = defaultdict(dict)
    duplicates, conflicts = 0, 0
    for row in rows:
        group = groups[row["capture_id"]]
        car = row["car_number"]
        if car in group:
            duplicates += 1
            conflicts += group[car] != row
        else:
            group[car] = row
    return {capture: [by_car[car] for car in sorted(by_car)] for capture, by_car in groups.items()}, duplicates, conflicts


def pre_candidates(rows):
    valid, unknown, invalid = {}, 0, 0
    groups, duplicates, conflicts = captures(rows)
    for capture, group in groups.items():
        if any(not time_or_none(row.get("captured_at")) or not time_or_none(row.get("scheduled_start_at"))
               for row in group):
            unknown += len(group)
            continue
        try:
            context = snapshot_context(group, group[0]["captured_at"])
        except (ValueError, TypeError, KeyError, AttributeError):
            invalid += len(group)
        else:
            valid[capture] = (context, group, digest(encode(group)))
    return valid, unknown, invalid + conflicts, duplicates


def capture_times(rows, field):
    times = {value for row in rows if (value := time_or_none(row.get(field))) is not None}
    return [value.isoformat() for value in sorted(times)]


def diagnose(race, rows, issues):
    pre, observed, result = (rows.get(kind, []) for kind in KINDS)
    candidates, unknown_pre, invalid, pre_duplicates = pre_candidates(pre)
    results, result_duplicates, result_conflicts = captures(result)
    unknown_observed = sum(not time_or_none(row.get("captured_at")) or
                           not time_or_none(row.get("scheduled_start_at")) for row in observed)
    unknown_result = sum(not time_or_none(row.get("captured_at")) for row in result)
    unknown = unknown_pre + unknown_observed + unknown_result
    starts = capture_times(pre + observed, "scheduled_start_at")
    for row in result:
        try:
            verify_source(row["source_url"], (*race[:2], f"{race[2]:02d}"))
        except (ValueError, KeyError, TypeError):
            invalid += 1
        if len(starts) == 1:
            captured = time_or_none(row.get("captured_at"))
            if captured and captured < timestamp(starts[0]):
                invalid += 1
    report = dict(zip(RACE_KEY, race)) | {
        "pre_race_riders": len({key(row) for _, group, _ in candidates.values() for row in group}),
        "result_riders": len({key(row) for row in result}),
        "observed_riders": len({key(row) for row in observed}),
        "matched_riders": 0, "mismatched_riders": 0, "missing_pre_race_riders": 0,
        "missing_result_riders": 0, "unknown_time_riders": unknown,
        "duplicate_records": pre_duplicates + result_duplicates,
        "acquisition_failures": issues["acquisition_failures"],
        "scheduled_start_at": starts,
        "pre_race_captured_at": capture_times(pre, "captured_at"),
        "observed_captured_at": capture_times(observed, "captured_at"),
        "result_captured_at": capture_times(result, "captured_at"),
        "required_record": None,
    }
    if issues["key_errors"] or issues["structural_errors"] or invalid or result_conflicts or len(starts) > 1:
        report.update(status="mismatch", reason="invalid_key_capture_or_schedule")
    elif len(results) > 1:
        report.update(status="mismatch", reason="multiple_result_captures_review_required",
                      required_record="verified_result_revision")
    elif unknown and (not candidates or not result or unknown_result):
        report.update(status="time_unknown", reason="capture_or_start_time_unverified",
                      required_record="timestamped_original")
    elif not candidates and not result:
        if issues["acquisition_failures"]:
            reason = "archive_acquisition_failed"
        else:
            reason = "observed_without_result" if observed else "both_captures_missing"
        report.update(status="missing", reason=reason, required_record="pre_race_and_result")
    elif not candidates:
        report.update(status="missing", reason="result_capture_without_pre_race",
                      missing_pre_race_riders=report["result_riders"], required_record="pre_race")
    elif not result:
        report.update(status="missing", reason="pre_race_capture_without_result",
                      missing_result_riders=report["pre_race_riders"], required_record="official_result")
    else:
        # Pair a daily diagnostic against the most recent intact snapshot. Each
        # prediction is still validated against its own declared capture below.
        ranked = sorted(candidates.values(), key=lambda value: timestamp(value[0]["captured_at"]), reverse=True)
        if len(ranked) > 1 and timestamp(ranked[0][0]["captured_at"]) == timestamp(ranked[1][0]["captured_at"]):
            return (report | {"status": "mismatch", "reason": "ambiguous_pre_race_capture",
                              "required_record": "verified_snapshot_selection"}), {}, {}
        context, group, _ = ranked[0]
        res = {key(row): row for row in next(iter(results.values()))}
        pre_keys = {key(row) for row in group}
        common = pre_keys & res.keys()
        valid_keys = {entry for entry in common if join_outcome(
            dict(zip(KEY, entry)) | {"scheduled_start_at": context["scheduled_start_at"], "selected": False}, [res[entry]]
        )["status"] == "matched"}
        missing = len(pre_keys - res.keys())
        differing = len(res.keys() - pre_keys) + len(common - valid_keys)
        report.update(matched_riders=len(valid_keys), missing_result_riders=missing,
                      mismatched_riders=differing)
        if missing or differing:
            report.update(status="mismatch", reason="car_set_or_result_metadata_mismatch",
                          required_record="complete_verified_result")
            return report, {}, {}
        paired = {
            capture: entry for capture, entry in candidates.items()
            if {key(row) for row in entry[1]} == res.keys()
        }
        return report | {"status": "matched", "reason": "paired_captures"}, paired, res
    return report, {}, {}


def research_inputs(predictions, pairs):
    accepted = []
    reasons = Counter()
    occurrences = Counter()
    for row in predictions:
        try:
            occurrences[(*key(row), *(row[field] for field in MODEL_KEY))] += 1
        except (ValueError, TypeError, KeyError):
            continue
    for row in predictions:
        try:
            if set(row) != SCORE_FIELDS | {"created_at", "snapshot_sha256"}:
                raise ValueError("invalid_prediction_record")
            entry = key(row)
            if occurrences[(*entry, *(row[field] for field in MODEL_KEY))] > 1:
                raise ValueError("duplicate_prediction")
            if row["model_kind"] != "research":
                raise ValueError("research_predictions_only")
            candidates, outcomes = pairs.get(entry[:3], ({}, {}))
            capture = candidates.get(row["capture_id"])
            if not capture or entry not in outcomes:
                raise ValueError("prediction_has_no_paired_capture")
            context, group, snapshot_sha = capture
            created, cutoff = time_or_none(row["created_at"]), time_or_none(row["cutoff"])
            if not created or not cutoff:
                raise ValueError("prediction_time_unverified")
            captured, start = timestamp(context["captured_at"]), timestamp(context["scheduled_start_at"])
            if not captured <= cutoff <= created < start:
                raise ValueError("prediction_created_outside_pre_race_window")
            if row["snapshot_sha256"] != snapshot_sha:
                raise ValueError("prediction_snapshot_digest_mismatch")
            if {key(rider) for rider in group} != outcomes.keys() or any(
                join_outcome(dict(zip(KEY, address)) | {"scheduled_start_at": context["scheduled_start_at"], "selected": False},
                             [outcome])["status"] != "matched" for address, outcome in outcomes.items()
            ):
                raise ValueError("prediction_has_no_paired_capture")
            accepted.append(({field: row[field] for field in SCORE_FIELDS}, group, entry, outcomes[entry],
                             {"created_at": created.isoformat(), "snapshot_sha256": snapshot_sha}))
        except (ValueError, TypeError, KeyError) as exc:
            reasons[str(exc)] += 1
    return accepted, reasons


def convert_research(accepted, reasons):
    groups = defaultdict(list)
    for item in accepted:
        prediction, _, entry, _, _ = item
        groups[(*entry[:3], *(prediction[field] for field in MODEL_KEY))].append(item)
    frozen_scores, prediction_evidence, outcome_index, evidence = [], [], {}, set()
    period = None
    if groups:
        dates = sorted(group[0] for group in groups)
        period = {"start": dates[0], "end": dates[-1]}
    for group_key, items in sorted(groups.items()):
        snapshots = {group[0]["capture_id"]: group for _, group, _, _, _ in items}
        try:
            bundle = freeze([row for group in snapshots.values() for row in group],
                            [prediction for prediction, _, _, _, _ in items],
                            period["start"], period["end"])
        except (ValueError, KeyError, TypeError) as exc:
            reasons[str(exc)] += len(items)
            continue
        outcomes = {entry: (outcome, proof) for _, _, entry, outcome, proof in items}
        for row in bundle["scores"]:
            if row["status"] != "eligible":
                reasons[row["reason"]] += 1
                continue
            frozen_scores.append(row)
            outcome, proof = outcomes[key(row)]
            outcome_index[key(row)] = outcome
            prediction_evidence.append({field: row[field] for field in (*KEY, *MODEL_KEY)} | proof)
            evidence.add(bundle["catalog_sha256"])
    if not frozen_scores:
        return None, []
    if len(evidence) != 1:
        raise ValueError("catalog changed during parallel evaluation")
    return {"schema_version": "1", "period": period, "catalog_sha256": evidence.pop(),
            "scores": frozen_scores, "prediction_evidence": prediction_evidence}, [outcome_index[entry] for entry in sorted(outcome_index)]


def report(roots, output, predictions=(), expected=(), prediction_digest=None, *, result_source=None):
    buckets, counters = normalized_sources(roots, result_source)
    expected_keys = {key({**race, "car_number": 1})[:3] for race in expected}
    races = sorted(set(buckets) | (set(counters) - {None}) | expected_keys)
    diagnostics, pairs = [], {}
    totals, daily, venues = Counter(), defaultdict(Counter), defaultdict(Counter)
    for race in races:
        row, candidates, outcomes = diagnose(race, buckets.get(race, {}), counters[race])
        row["required_timing"] = TIMING.get(row["required_record"])
        diagnostics.append(row)
        if row["status"] == "matched":
            pairs[race] = candidates, outcomes
        for counts in (totals, daily[race[0]], venues["/".join(race[:2])]):
            counts[row["status"]] += 1
            for field in COUNT_FIELDS:
                counts[field] += row[field]
    accepted, reasons = research_inputs(predictions, pairs)
    frozen, outcomes = convert_research(accepted, reasons)
    total = {"race_count": len(races), "counts": {**dict.fromkeys(STATUS, 0), **totals},
             "by_date": daily, "by_date_and_venue": venues,
             "unkeyed_input_errors": counters[None]["unkeyed_errors"],
             "research_prediction_count": len(predictions),
             "eligible_research_predictions": len(frozen["scores"]) if frozen else 0,
             "prediction_exclusions": reasons}
    output.mkdir(parents=True, exist_ok=False)
    (output / "report.json").write_bytes(encode(total | {"races": diagnostics}))
    with (output / "races.csv").open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, FIELDS)
        writer.writeheader()
        writer.writerows({field: " ".join(value) if isinstance(value, list) else value
                          for field, value in row.items()} for row in diagnostics)
    if pairs:
        (output / "paired_snapshots.json").write_bytes(encode([
            row for candidates, _ in pairs.values() for _, group, _ in candidates.values() for row in group
        ]))
        (output / "paired_results.json").write_bytes(encode([
            row for _, outcomes in pairs.values() for row in outcomes.values()
        ]))
    if frozen:
        stage = output / "backtest-input"
        stage.mkdir()
        data = encode(frozen | {"source_prediction_sha256": prediction_digest})
        (stage / "frozen.json").write_bytes(data)
        (stage / "frozen.sha256").write_text(digest(data) + "\n", encoding="utf-8")
        (stage / "official_results.json").write_bytes(encode(outcomes))
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path, action="append", default=[])
    parser.add_argument("--normalized-dir", type=Path, action="append", default=[])
    parser.add_argument("--expected-races", type=Path)
    parser.add_argument("--predictions", type=Path)
    parser.add_argument("--prediction-sha256")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    inputs = [*args.raw_dir, *args.normalized_dir]
    if not inputs or any(args.out.resolve().is_relative_to(path.resolve()) for path in inputs):
        parser.error("provide an input directory and a new output path outside all input directories")
    if bool(args.predictions) != bool(args.prediction_sha256):
        parser.error("predictions and their previously recorded SHA-256 must be supplied together")
    try:
        predictions = []
        if args.predictions:
            data = args.predictions.read_bytes()
            if digest(data) != args.prediction_sha256:
                raise ValueError("prediction input differs from the expected SHA-256")
            predictions = json.loads(data)
            if not isinstance(predictions, list) or any(not isinstance(row, dict) for row in predictions):
                raise ValueError("expected a JSON array of prediction records")
        expected = read_rows(args.expected_races) if args.expected_races else []
        with TemporaryDirectory() as tmp:
            normalized = list(args.normalized_dir)
            for index, path in enumerate(args.raw_dir):
                target = Path(tmp) / str(index)
                replay(path, target)
                normalized.append(target)
            result = report(normalized, args.out, predictions, expected, args.prediction_sha256)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
