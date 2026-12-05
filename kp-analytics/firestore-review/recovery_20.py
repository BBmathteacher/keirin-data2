"""Read-only recovery audit of separately saved pre-race and result captures."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re

from publish_results import project
from seven_public_adapter import race
from validate_publication import instant

TYPES = ("pre_race_snapshot", "official_result", "payout")
SHA256 = re.compile(r"[a-f0-9]{64}")


def key_of(row):
    day, venue, number = race(row)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or not re.fullmatch(r"\d{2}", venue) or not 1 <= number <= 12:
        raise ValueError("invalid race key")
    return day, venue, number


def ingest(roots, types):
    # The same row copied between archives is harmless. Divergent copies are retained for review.
    indexed = defaultdict(lambda: defaultdict(dict))
    reasons = Counter()
    for root in roots:
        if not root.is_dir():
            raise ValueError("replay directory does not exist")
        for kind in types:
            for path in sorted(root.rglob(kind + ".json")):
                try:
                    rows = json.loads(path.read_bytes())
                    if not isinstance(rows, list):
                        raise ValueError("invalid replay file")
                except (OSError, ValueError):
                    reasons["invalid_replay_file"] += 1
                    continue
                for item in rows:
                    try:
                        if item["record_type"] != kind:
                            raise ValueError("wrong record type")
                        key = key_of(item)
                    except (KeyError, TypeError, ValueError):
                        reasons["invalid_replay_row"] += 1
                        continue
                    encoded = json.dumps(item, ensure_ascii=False, sort_keys=True)
                    indexed[key][kind][encoded] = item
    return indexed, reasons


def provenance(row):
    capture = row["capture_id"]
    digest = row["source_sha256"]
    if not all(isinstance(x, str) and SHA256.fullmatch(x) for x in (capture, digest)):
        raise ValueError("invalid capture evidence")
    return capture, digest, instant(row["captured_at"])


def pre_evidence(rows):
    identities = {(provenance(row), instant(row["scheduled_start_at"])) for row in rows}
    if len(identities) != 1 or any(row["eligibility"] != "verified_pre_race" for row in rows):
        raise ValueError("conflicting verified pre-race evidence")
    (capture, digest, captured), start = identities.pop()
    cars = {row["car_number"] for row in rows}
    if len(cars) != len(rows) or any(type(car) is not int or not 1 <= car <= 9 for car in cars):
        raise ValueError("invalid pre-race car keys")
    if captured >= start:
        raise ValueError("pre-race capture is not before race start")
    return capture, digest, start, cars


def pair(pre, result, payouts, key):
    try:
        capture, pre_digest, start, cars = pre_evidence(pre)
        identities = {provenance(row) for row in result}
        if len(identities) != 1:
            return "conflicting_result_captures", capture, False
        identity = identities.pop()
        result_capture, source, result_at = identity
        if result_capture == capture or source == pre_digest or result_at < start:
            return "result_chronology_conflict", capture, False
        result_cars = {row["car_number"] for row in result}
        if result_cars != cars or len(result_cars) != len(result):
            return "different_car_keys", capture, False
        basis = dict(zip(("race_date", "venue_code", "race_number"), key))
        basis.update(capture_id=result_capture, source_sha256=source,
                     captured_at=result_at.isoformat(), status="final", official_result=result,
                     payout=[], complete_ticket_types=[])
        project(basis, result_at)
        if not payouts:
            return "joined_without_payout", capture, False
        if {provenance(row) for row in payouts} != {identity}:
            return "joined_payout_capture_conflict", capture, False
        try:
            # The replay archive does not certify completeness. Do not infer a losing ticket.
            project(basis | {"payout": payouts}, result_at)
        except (KeyError, TypeError, ValueError):
            return "joined_payout_invalid", capture, False
        return "joined_with_payout", capture, True
    except (KeyError, TypeError, ValueError):
        return "invalid_result_or_pre_race_evidence", None, False


def adopted_captures(final):
    if final is None:
        return set()
    with final.open(encoding="utf-8-sig", newline="") as file:
        result = Counter((key_of(r), r["capture_id"]) for r in csv.DictReader(file)
                         if r["group"] == "all_final" and r["status"] == "scored")
        return {key for key, count in result.items() if count == 1}


def audit(base_root, result_roots, final=None):
    base, audit_errors = ingest([base_root], (*TYPES, "observed_racecard"))
    supplements, additional_errors = ingest(result_roots, TYPES[1:])
    audit_errors.update(additional_errors)
    adopted = adopted_captures(final)
    stages = Counter(dict.fromkeys(("priority_missing_result", "paired_result", "newly_recovered_priority_results",
                                    "paired_with_payout_evidence", "paired_adopted_scores",
                                    "paired_adopted_scores_with_payout_evidence"), 0))
    rows = []
    for key in sorted(base):
        pre = list(base[key][TYPES[0]].values())
        original_result = bool(base[key][TYPES[1]])
        result = list((base[key][TYPES[1]] | supplements[key][TYPES[1]]).values())
        payouts = list((base[key][TYPES[2]] | supplements[key][TYPES[2]]).values())
        if pre and not original_result:
            stages["priority_missing_result"] += 1
        if not pre:
            reason = "missing_verified_pre_race" if result else "missing_both"
            capture, valid_payout = None, False
        elif not result:
            reason, capture, valid_payout = "missing_official_result", None, False
        else:
            reason, capture, valid_payout = pair(pre, result, payouts, key)
        if reason.startswith("joined_"):
            stages["paired_result"] += 1
            stages["newly_recovered_priority_results"] += not original_result
            stages["paired_with_payout_evidence"] += valid_payout
            stages["paired_adopted_scores"] += (key, capture) in adopted
            stages["paired_adopted_scores_with_payout_evidence"] += valid_payout and (key, capture) in adopted
        rows.append({"race": dict(zip(("date", "venue", "race_number"), key)), "status": reason,
                     "pre_riders": len(pre), "result_rows": len(result), "payout_rows": len(payouts),
                     "adopted_score": capture is not None and (key, capture) in adopted})
    stages["base_races"] = len(base)
    return {"stages": dict(stages), "reasons": dict(Counter(r["status"] for r in rows)),
            "input_errors": dict(audit_errors), "races": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_replay", type=Path)
    parser.add_argument("--result-replay", type=Path, action="append", default=[])
    parser.add_argument("--formal-final", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.base_replay, args.result_replay, args.formal_final), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
