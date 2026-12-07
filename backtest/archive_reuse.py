"""Verify an already-restored research archive and pair only its official results."""
import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from backtest.engine import digest, encode, key
from backtest.parallel import report
from collection.replay import replay
from research_archive import COLLECTION, encode as archive_encode


def read_receipt(path):
    receipt = json.loads(path.read_bytes())
    if not isinstance(receipt, dict):
        raise ValueError("invalid research archive receipt")
    archive_id = receipt.get("archive_id", "")
    if (not isinstance(archive_id, str) or
            not re.fullmatch(r"\d{4}-\d{2}-\d{2}-[a-f0-9]{64}", archive_id)
            or receipt.get("target_date") != archive_id[:10]
            or receipt.get("collection") != COLLECTION):
        raise ValueError("invalid research archive receipt")
    for field in ("file_count", "logical_bytes", "race_count", "official_result_races", "official_result_rows"):
        if type(receipt.get(field)) is not int or receipt[field] <= 0:
            raise ValueError(f"invalid research receipt field: {field}")
    if receipt["official_result_races"] > receipt["race_count"]:
        raise ValueError("result race count exceeds archive race count")
    return receipt


def verify_restored(root, receipt):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("restored archive must be a local directory")
    hashes = {}
    size = 0
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("unsupported filesystem entry in restored archive")
        if path.is_file():
            payload = path.read_bytes()
            hashes[path.relative_to(root).as_posix()] = digest(payload)
            size += len(payload)
    archive_id = receipt["target_date"] + "-" + digest(archive_encode(hashes))
    if (archive_id != receipt["archive_id"] or size != receipt["logical_bytes"] or
            len(hashes) != receipt["file_count"]):
        raise ValueError("restored archive does not match receipt content, count or size")
    if "raw/detail_raw/manifest.json" not in hashes:
        raise ValueError("restored research archive has no original race manifest")
    return archive_id


def verify_result_counts(normalized, receipt):
    files = sorted(normalized.glob("*/*/*/official_result.json"))
    counts = {"race_count": len(files), "official_result_races": 0, "official_result_rows": 0}
    for file in files:
        if file.relative_to(normalized).parts[0] != receipt["target_date"]:
            raise ValueError("normalized archive contains an unexpected race date")
        rows = json.loads(file.read_bytes())
        unique = {key(row) for row in rows}
        if len(unique) != len(rows):
            raise ValueError("duplicate normalized result key")
        counts["official_result_races"] += bool(rows)
        counts["official_result_rows"] += len(rows)
    if any(receipt[field] != value for field, value in counts.items()):
        raise ValueError(f"normalized official results differ from receipt counts: {counts}")
    return counts


def reuse(earlier, restored, receipt_file, output, predictions=(), prediction_sha=None):
    if not earlier:
        raise ValueError("provide at least one earlier raw capture")
    if output.exists() or any(output.resolve().is_relative_to(path.resolve())
                              for path in [*earlier, restored]):
        raise ValueError("output must be a new directory outside all inputs")
    receipt = read_receipt(receipt_file)
    archive_id = verify_restored(restored, receipt)
    with TemporaryDirectory() as tmp:
        temp = Path(tmp)
        result_source = temp / "results"
        if replay(restored, result_source):
            raise ValueError("restored archive replay reported errors")
        counts = verify_result_counts(result_source, receipt)
        sources = []
        for index, path in enumerate(earlier):
            earlier_source = temp / f"pre-{index}"
            replay(path, earlier_source)
            sources.append(earlier_source)
        stats = report([*sources, result_source], output, predictions,
                       prediction_digest=prediction_sha, result_source=result_source)
    meta = {"archive_id": archive_id, "target_date": receipt["target_date"],
            "receipt_sha256": digest(receipt_file.read_bytes()), **counts,
            "matched_races": stats["counts"]["matched"], "matched_riders": stats["counts"]["matched_riders"],
            "eligible_research_predictions": stats["eligible_research_predictions"]}
    with (output / "archive-verification.json").open("xb") as handle:
        handle.write(encode(meta))
    return meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pre-raw-dir", type=Path, action="append", required=True)
    parser.add_argument("--restored-dir", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--predictions", type=Path)
    parser.add_argument("--prediction-sha256")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if bool(args.predictions) != bool(args.prediction_sha256):
        parser.error("predictions require a previously recorded SHA-256")
    try:
        predictions = []
        if args.predictions:
            data = args.predictions.read_bytes()
            if digest(data) != args.prediction_sha256:
                raise ValueError("prediction input differs from the expected SHA-256")
            predictions = json.loads(data)
            if not isinstance(predictions, list) or any(not isinstance(row, dict) for row in predictions):
                raise ValueError("expected a JSON array of prediction records")
        meta = reuse(args.pre_raw_dir, args.restored_dir, args.receipt, args.out,
                     predictions, args.prediction_sha256)
        print(encode(meta).decode(), end="")
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
