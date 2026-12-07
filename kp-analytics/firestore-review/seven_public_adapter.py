"""Validate and adapt approved seven-model CSVs, without opening a Firestore connection."""
import argparse
from collections import Counter
import csv
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import sys

from publish_official import ARTIFACT_FORMAT, convert, stamp, utc_now
from validate_publication import MISSING_REASONS, STATS, instant

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scoring.seven.ranks import rank_of  # noqa: E402  provisional rank policy shared with scoring

MODELS = {"challenge": ("2.2", 120)}
MODELS.update({f"{division}_{style}": ("1.0", 115) for division in ("a12", "s")
               for style in ("escape", "makuri", "sashi")})
FEATURE_STATES = {"ok", "derived"}


def race(row):
    return (row["race_date"], row["venue_code"], int(row["race_number"]))


def identity(row):
    return (*race(row), row["capture_id"], row["model_id"], row["model_version"])


def verified_csv(raw, expected):
    if sha256(raw).hexdigest() != expected:
        raise ValueError("CSV digest differs from reviewed export")
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))


def numeric(text):
    value = Decimal(str(text))
    if not value.is_finite():
        raise ValueError("non-finite score")
    return value


def score_fields(final, normalized):
    model = final["model_id"]
    version, maximum = MODELS[model]
    if (final["model_version"], normalized["model_maximum"], normalized["conversion_version"]) != (
            version, str(maximum), "1.0"):
        raise ValueError("unrecognized formal model or conversion version")
    if normalized["status"] != "scored" or normalized["group"] != model:
        raise ValueError("missing scored model row")
    if any(final[name] != normalized[name] for name in (
            "score", "lead", "partner", "cutoff", "scheduled_start_at")):
        raise ValueError("final and normalized evidence differ")
    raw = numeric(final["score"])
    if not 0 <= raw <= maximum:
        raise ValueError("raw score out of bounds")
    exact = Fraction(raw) * 100 / maximum
    with localcontext() as context:
        context.prec = 40
        rounded = (Decimal(exact.numerator) / Decimal(exact.denominator)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
    if Fraction(normalized["normalized_exact"]) != exact or numeric(normalized["normalized_display"]) != rounded:
        raise ValueError("normalized score verification failed")
    return float(raw), float(rounded)


def snapshot_evidence(rows, final, source_digest):
    if not rows or not re.fullmatch(r"[a-f0-9]{64}", source_digest):
        raise ValueError("missing verified pre-race snapshot")
    first = rows[0]
    captured = instant(first["captured_at"])
    start = instant(final["scheduled_start_at"])
    if not captured <= instant(final["cutoff"]) < start:
        raise ValueError("pre-race capture is outside frozen cutoff")
    cars = set()
    for row in rows:
        if (row["record_type"], row["eligibility"], row["source_sha256"]) != (
                "pre_race_snapshot", "verified_pre_race", source_digest) or (
                race(row), row["capture_id"], instant(row["captured_at"]), instant(row["scheduled_start_at"])
        ) != (race(final), final["capture_id"], captured, start):
            raise ValueError("pre-race snapshot evidence differs")
        car = row["car_number"]
        if type(car) is not int or not 1 <= car <= 9 or car in cars:
            raise ValueError("duplicate or invalid racer")
        cars.add(car)
    return captured


def check_riders(rows, display):
    riders = display["riders"]
    by_car = {row["car_number"]: row["features"] for row in rows}
    if len(riders) != len(rows) or {rider["car_number"] for rider in riders} != set(by_car):
        raise ValueError("publication racers differ from capture")
    for rider in riders:
        features = by_car[rider["car_number"]]
        missing = rider.get("missing", {})
        for name, expected in (("name", rider["name"]), ("grade", rider["grade"]),
                               *((name, rider["stats"][name]) for name in sorted(STATS))):
            feature = features.get(name, {})
            if name in STATS and feature.get("status") in MISSING_REASONS:
                # A gap is published only as null with the capture's own reason.
                if expected is not None or missing.get(name) != feature["status"]:
                    raise ValueError(f"missing value differs from capture:{name}")
                continue
            if name in missing:
                raise ValueError(f"missing value differs from capture:{name}")
            if feature.get("status") not in FEATURE_STATES or feature.get("value") is None:
                raise ValueError(f"missing pre-race feature:{name}")
            observed = feature["value"]
            if name in STATS:
                observed, expected = numeric(observed), numeric(expected)
            if observed != expected:
                raise ValueError(f"approved display differs from capture:{name}")


def adapt(final_csv, normalized_csv, reviewed, snapshots, now):
    if reviewed.get("source_mode") != "strict":
        raise ValueError("approval must select the strict timeline export")
    finals = verified_csv(final_csv, reviewed["final_sha256"])
    normalization = verified_csv(normalized_csv, reviewed["normalized_sha256"])
    normalized = {}
    for row in normalization:
        key = identity(row)
        if key in normalized:
            raise ValueError("ambiguous normalized model evidence")
        normalized[key] = row
    approved = {}
    for row in reviewed["races"]:
        key = identity(row)
        if key in approved:
            raise ValueError("ambiguous race approval")
        approved[key] = row
    by_capture = {}
    for row in snapshots:
        by_capture.setdefault((*race(row), row["capture_id"]), []).append(row)
    entries, excluded, identified = [], Counter(), []
    for final in finals:
        try:
            identified.append((race(final), final))
        except (KeyError, TypeError, ValueError):
            excluded["invalid final race key"] += 1
    occurrences = Counter(key for key, _ in identified)
    for race_key, final in identified:
        try:
            if occurrences[race_key] != 1:
                raise ValueError("ambiguous final race")
            if final["group"] != "all_final" or final["status"] != "scored":
                raise ValueError("not a finalized adopted score")
            adopted = json.loads(final["adopted_models"])
            if not isinstance(adopted, list) or final["model_id"] not in adopted or any(
                    type(model) is not str or model not in MODELS for model in adopted):
                raise ValueError("unrecognized adopted model")
            key = identity(final)
            if key not in approved:
                raise ValueError("missing publication approval")
            evidence = approved[key]
            score, converted = score_fields(final, normalized[key])
            if evidence["rank"] != rank_of(normalized[key]["normalized_exact"]):
                raise ValueError("approved rank differs from rank policy")
            rows = by_capture.get(key[:4], [])
            captured = snapshot_evidence(rows, final, evidence["source_sha256"])
            check_riders(rows, evidence["display"])
            record = {name: evidence[name] for name in (
                "catalog_sha256", "venue_name", "grade", "period", "rank", "scored_at", "display")}
            record.update({name: final[name] for name in ("race_date", "venue_code", "capture_id", "model_id",
                                                          "model_version", "scheduled_start_at", "cutoff")})
            record.update(race_number=int(final["race_number"]), captured_at=stamp(captured), score=score,
                          score_100=converted, eligibility="verified_pre_race", status="accepted")
            convert(record, reviewed["approved_models"], now)
            entries.append(record)
        except KeyError as error:
            excluded[f"missing approved field or evidence:{error.args[0]}"] += 1
        except (ValueError, TypeError, ArithmeticError) as error:
            excluded[str(error)] += 1
    bundle = {"format": ARTIFACT_FORMAT, "records": entries}
    audit = {"input_races": len(finals), "converted": len(entries), "excluded": dict(sorted(excluded.items()))}
    return bundle, audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("final", "normalized", "reviewed", "snapshots", "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    snapshots = [item for path in sorted(args.snapshots.rglob("pre_race_snapshot.json"))
                 for item in json.loads(path.read_bytes())]
    bundle, audit = adapt(args.final.read_bytes(), args.normalized.read_bytes(),
                          json.loads(args.reviewed.read_bytes()), snapshots, utc_now())
    with args.out.open("x", encoding="utf-8") as out:
        json.dump(bundle, out, ensure_ascii=False, allow_nan=False, indent=2)
    print(json.dumps(audit, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
