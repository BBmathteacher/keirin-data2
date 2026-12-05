"""Freeze pre-race model outputs, then evaluate them against official finishes."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re

from collection.replay import verify_source
from provenance import timestamp
from scoring.formal import load_catalog, number, snapshot_context

RACE_KEY = ("race_date", "venue_code", "race_number")
KEY = (*RACE_KEY, "car_number")
MODEL_KEY = ("model_id", "model_version", "model_kind", "model_config_sha256")
SCORE_FIELDS = {*KEY, *MODEL_KEY, "capture_id", "cutoff", "score", "selected"}
OUTCOME_FIELDS = ("outcome_capture_id", "outcome_source_sha256", "outcome_captured_at",
                  "place", "place_status", "hit")
REPORT_FIELDS = (*KEY, *MODEL_KEY, "capture_id", "snapshot_sha256", "cutoff",
                 "scheduled_start_at", "score", "selected", "status", "reason", *OUTCOME_FIELDS)
MISSING = {"missing_snapshot", "missing_score", "missing_result"}
KNOWN_NON_PLACEMENTS = {"disqualified", "did_not_finish", "withdrawn", "cancelled"}
HIT_OUTCOMES = {"placed", "disqualified", "did_not_finish"}


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                       separators=(",", ":")) + "\n").encode("utf-8")


def digest(value):
    return sha256(value).hexdigest()


def is_digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def meeting_date(value):
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("dates must use YYYY-MM-DD")
    return day


def key(row):
    day, venue, race, car = (row[field] for field in KEY)
    meeting_date(day)
    if (not re.fullmatch(r"[0-9]{2}", venue) or type(race) is not int or not 1 <= race <= 12 or
            type(car) is not int or not 1 <= car <= 9):
        raise ValueError("invalid race or car key")
    return day, venue, race, car


def score_identity(row, catalog):
    if set(row) != SCORE_FIELDS:
        raise ValueError("score record must match the pre-race score schema")
    if not all(isinstance(row[field], str) and row[field].strip() for field in MODEL_KEY):
        raise ValueError("model identity is required")
    if not is_digest(row["model_config_sha256"]) or not is_digest(row["capture_id"]):
        raise ValueError("invalid model configuration digest or capture ID")
    if row["model_kind"] not in ("research", "formal") or type(row["selected"]) is not bool:
        raise ValueError("invalid model kind or selection")
    if row["score"] is not None:
        number(row["score"])
    settings = catalog["models"].get(row["model_id"])
    if settings is not None and settings["status"] == "blocked":
        return "blocked_model"
    if row["model_kind"] == "formal" and (settings is None or settings["status"] != "approved" or
                                          settings["version"] != row["model_version"] or
                                          row["model_config_sha256"] != digest(encode(settings))):
        return "formal_model_unverified"
    return None


def freeze(snapshots, scores, start, end):
    """This stage has no outcome input and does not execute scoring models."""
    if meeting_date(start) > meeting_date(end):
        raise ValueError("evaluation start follows end")
    catalog, catalog_sha = load_catalog()
    by_capture = defaultdict(list)
    for row in snapshots:
        key(row)
        if not is_digest(row["capture_id"]):
            raise ValueError("invalid snapshot capture ID")
        by_capture[row["capture_id"]].append(row)

    rows, seen, validated, race_inputs = [], set(), {}, {}
    for row in scores:
        entry_key = key(row)
        model_reason = score_identity(row, catalog)
        identifier = (*entry_key, *(row[field] for field in MODEL_KEY))
        if identifier in seen:
            raise ValueError("duplicate score for model, configuration and rider")
        seen.add(identifier)
        frozen = dict(row, status="excluded", reason=model_reason,
                      snapshot_sha256=None, scheduled_start_at=None)
        rows.append(frozen)
        if not start <= entry_key[0] <= end:
            frozen["reason"] = "outside_period"
            continue
        if model_reason:
            continue

        capture_id, cutoff = row["capture_id"], row["cutoff"]
        try:
            decision = timestamp(cutoff)
        except (ValueError, TypeError, AttributeError):
            frozen["reason"] = "invalid_snapshot_or_cutoff"
            continue
        race_model = (*entry_key[:3], *(row[field] for field in MODEL_KEY))
        if race_inputs.setdefault(race_model, (capture_id, decision)) != (capture_id, decision):
            raise ValueError("mixed captures or cutoffs for one race and model")
        group = by_capture.get(capture_id)
        if group is None:
            frozen["reason"] = "missing_snapshot"
            continue
        cache_key = capture_id, cutoff
        if cache_key not in validated:
            try:
                ordered = sorted(group, key=key)
                context = snapshot_context(ordered, cutoff)
                validated[cache_key] = (context, digest(encode(ordered)),
                                        {key(item): item["withdrawn"] for item in ordered})
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                validated[cache_key] = None
        capture = validated[cache_key]
        if capture is None:
            frozen["reason"] = "invalid_snapshot_or_cutoff"
            continue
        context, snapshot_sha, participants = capture
        frozen.update(snapshot_sha256=snapshot_sha, scheduled_start_at=context["scheduled_start_at"])
        if entry_key not in participants:
            frozen["reason"] = "missing_snapshot"
        elif participants[entry_key]:
            frozen["reason"] = "withdrawn_at_cutoff"
        elif row["score"] is None:
            frozen["reason"] = "missing_score"
        else:
            frozen.update(status="eligible", reason=None)
    rows.sort(key=lambda row: tuple(row[item] for item in (*MODEL_KEY, *KEY)))
    return {"schema_version": "1", "period": {"start": start, "end": end},
            "catalog_sha256": catalog_sha, "scores": rows}


def result_index(results):
    by_key = defaultdict(list)
    for row in results:
        if row.get("schema_version") != "1" or row.get("record_type") != "official_result":
            raise ValueError("outcome input must contain only normalized official results")
        by_key[key(row)].append(row)
    return by_key


def join_outcome(row, candidates):
    if not candidates:
        return row | {"status": "unmatched", "reason": "missing_result"}
    if len(candidates) != 1:
        return row | {"status": "unmatched", "reason": "ambiguous_result"}
    outcome = candidates[0]
    place, state = outcome.get("place"), outcome.get("place_status")
    placement = type(place) is int and 1 <= place <= 9 and state == "placed"
    non_placement = place is None and state in KNOWN_NON_PLACEMENTS
    try:
        verify_source(outcome["source_url"], (*key(row)[:2], f'{row["race_number"]:02d}'))
        captured = timestamp(outcome["captured_at"])
        valid_timing = captured >= timestamp(row["scheduled_start_at"])
    except (ValueError, KeyError, TypeError, AttributeError):
        valid_timing = False
    if not ((placement or non_placement) and valid_timing and
            is_digest(outcome.get("capture_id")) and is_digest(outcome.get("source_sha256"))):
        return row | {"status": "unmatched", "reason": "invalid_result"}
    hit = place == 1 if row["selected"] and state in HIT_OUTCOMES else None
    return row | {"status": "matched", "place": place, "place_status": state, "hit": hit,
                  "outcome_capture_id": outcome["capture_id"],
                  "outcome_source_sha256": outcome["source_sha256"],
                  "outcome_captured_at": outcome["captured_at"]}


def fraction(numerator, denominator):
    return numerator / denominator if denominator else None


def summarize(rows):
    statuses = Counter(row["status"] for row in rows)
    reasons = Counter(row["reason"] for row in rows if row["reason"])
    hits = sum(row.get("hit") is True for row in rows)
    evaluated = sum(row.get("hit") is not None for row in rows)
    matched = statuses["matched"]
    targets = matched + statuses["unmatched"]
    return {"input_count": len(rows), "target_count": targets, "excluded_count": statuses["excluded"],
            "missing_count": sum(reasons[reason] for reason in MISSING),
            "matched_count": matched, "unmatched_count": statuses["unmatched"],
            "match_rate": fraction(matched, targets),
            "selected_evaluated_count": evaluated, "selected_hit_count": hits,
            "selected_hit_rate": fraction(hits, evaluated), "reasons": dict(reasons)}


def evaluate(frozen, results, expected_sha):
    if not is_digest(expected_sha) or digest(frozen) != expected_sha:
        raise ValueError("frozen scores differ from the expected SHA-256")
    manifest = json.loads(frozen)
    if manifest.get("schema_version") != "1":
        raise ValueError("unsupported frozen score schema")
    index = result_index(results)
    rows, groups = [], defaultdict(list)
    for prediction in manifest["scores"]:
        row = (join_outcome(prediction, index.get(key(prediction), []))
               if prediction["status"] == "eligible" else prediction)
        rows.append(row)
        groups[tuple(row[field] for field in MODEL_KEY)].append(row)
    models = [dict(zip(MODEL_KEY, model)) | summarize(records) for model, records in sorted(groups.items())]
    return {"schema_version": "1", "period": manifest["period"], "frozen_sha256": expected_sha,
            "catalog_sha256": manifest["catalog_sha256"], "results_sha256": digest(encode(results)),
            "summary": summarize(rows), "models": models,
            "rows": rows}


def read_rows(path):
    rows = json.loads(path.read_bytes())
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("expected a JSON array of records")
    return rows


def save_report(output, report):
    output.mkdir(parents=True, exist_ok=False)
    (output / "report.json").write_bytes(encode(report))
    model_fields = (*MODEL_KEY, *report["summary"])
    for filename, rows, fields in (("rows.csv", report["rows"], REPORT_FIELDS),
                                   ("models.csv", report["models"], model_fields)):
        with (output / filename).open("x", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fields)
            writer.writeheader()
            for row in rows:
                writer.writerow({k: encode(v).decode().strip() if isinstance(v, dict) else v
                                 for k, v in row.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    lock = sub.add_parser("freeze")
    lock.add_argument("--snapshots", type=Path, required=True)
    lock.add_argument("--scores", type=Path, required=True)
    lock.add_argument("--start", required=True)
    lock.add_argument("--end", required=True)
    lock.add_argument("--out", type=Path, required=True)
    score = sub.add_parser("evaluate")
    score.add_argument("--frozen", type=Path, required=True)
    score.add_argument("--expected-sha256", required=True)
    score.add_argument("--results", type=Path, required=True)
    score.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "freeze":
            data = encode(freeze(read_rows(args.snapshots), read_rows(args.scores), args.start, args.end))
            with args.out.open("xb") as handle:
                handle.write(data)
            print(digest(data))
        else:
            frozen = args.frozen.read_bytes()
            if digest(frozen) != args.expected_sha256:
                raise ValueError("frozen scores differ from the expected SHA-256")
            save_report(args.out, evaluate(frozen, read_rows(args.results), args.expected_sha256))
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
