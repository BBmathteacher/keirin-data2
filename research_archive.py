"""Collect a target date and preserve encrypted, content-addressed research data."""
import argparse
from datetime import date, datetime, timezone, timedelta
import gzip
import hashlib
from http import HTTPStatus
import json
import os
from pathlib import Path
import re
from time import perf_counter
from urllib.parse import urlsplit

from model_rules import load_models
from pipeline import write
from provenance import inspect
from run_pipeline import RIDER_FIELDS, analyze, collect, extract, headers, save_json
from scripts.verify_analytics import get_firestore_client

COLLECTION = "keirin_research_archive_v1"
CHUNK_BYTES = 384_000
PAYOUT_LABELS = {"2枠連", "2車連", "3連勝", "拡連複", "ワイド", "枠連", "車連", "3連単", "3連複"}


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def digest(content):
    return hashlib.sha256(content).hexdigest()


def identify(entry, target):
    match = re.fullmatch(r"(\d{2})(\d{8})(\d{2})00(\d{2})", entry["race_id"])
    if not match:
        raise ValueError(f"Unrecognised race ID: {entry['race_id']}")
    venue, first, day, number = match.groups()
    if not 1 <= int(day) or not 1 <= int(number) <= 12:
        raise ValueError("Invalid meeting day or race number")
    meeting_start = datetime.strptime(first, "%Y%m%d").date()
    if meeting_start + timedelta(days=int(day) - 1) != target:
        raise ValueError(f"Race does not belong to target date: {entry['race_id']}")
    path = urlsplit(entry["source"]).path.strip("/").split("/")
    return {"date": target.isoformat(), "venue_code": venue,
            "venue_slug": path[0] if len(path) >= 3 else None, "race_number": int(number)}


def result_tables(tables):
    finishes, payouts = [], []
    for table in tables:
        if not table:
            continue
        columns = headers(table[0])
        if {"着順", "car"}.issubset(columns):
            for cells in table[1:]:
                if len(cells) == len(columns):
                    row = dict(zip(columns, cells))
                    finishes.append({"place": row["着順"] or None, "car": row["car"] or None,
                                     "winning_technique": row.get("決まり手") or None})
        if any(label in PAYOUT_LABELS for label in columns):
            payouts.extend(table)
    return {"finish": finishes, "payout_table": payouts}


def run_date(target, output, archive=None):
    output.mkdir(parents=True, exist_ok=False)
    for name in ("raw", "converted", "audit", "analysis", "errors", "indexed"):
        (output / name).mkdir()
    timings = {}
    started = perf_counter()
    collect(output, target_date=target, archive=archive, historical=True)
    timings["collection_seconds"] = round(perf_counter() - started, 3)
    started = perf_counter()
    rows = extract(output / "raw")
    write(output / "converted" / "riders.csv",
          [{key: row.get(key) for key in RIDER_FIELDS} for row in rows], RIDER_FIELDS)
    timings["conversion_seconds"] = round(perf_counter() - started, 3)
    started = perf_counter()
    with (output / "errors" / "analysis.log").open("w", encoding="utf-8") as error_log:
        analyze(rows, output, error_log)
    timings["analysis_and_audit_seconds"] = round(perf_counter() - started, 3)

    started = perf_counter()
    raw = output / "raw" / "detail_raw"
    entries = json.loads((raw / "manifest.json").read_text(encoding="utf-8"))
    index = {}
    grouped = {}
    for row in rows:
        grouped.setdefault(row["race_id"], []).append(row)
    for entry in entries:
        race_id = entry["race_id"]
        race = indexed_race(target, entry, grouped[race_id], raw)
        key = f"{race['date']}/{race['venue_code']}/{race['race_number']:02d}"
        if key in index:
            raise ValueError(f"Ambiguous race key: {key}")
        directory = output / "indexed" / key
        directory.mkdir(parents=True)
        for kind in ("pre_race", "official_results", "observed_after_start", "metadata"):
            save_json(directory / f"{kind}.json", race[kind])
        index[key] = {"race_id": race_id, **race["counts"]}
    timings["index_seconds"] = round(perf_counter() - started, 3)
    summary = {
        "target_date": target.isoformat(), "race_count": len(index), "converted_rows": len(rows),
        "pre_race_rows": sum(item["pre_race_rows"] for item in index.values()),
        "pre_race_missing_races": sum(not item["pre_race_rows"] for item in index.values()),
        "official_result_races": sum(item["has_results"] for item in index.values()),
        "official_result_rows": sum(item["finish_rows"] for item in index.values()),
        "payout_races": sum(item["has_payouts"] for item in index.values()),
        "timings": timings,
    }
    save_json(output / "index.json", index)
    save_json(output / "metrics.json", summary)
    return summary


def indexed_race(target, entry, rows, raw):
    identity = identify(entry, target)
    metadata = dict(identity, race_id=entry["race_id"], source=entry["source"],
                    captured_at=entry["fetched_at"], model_rules_version=load_models()["version"],
                    model_integration_version="0.96", scheduled_start=rows[0]["start_at"])
    validated = [row for row in rows if inspect(row)["snapshot_status"] == "verified_pre_race"]
    other = [row for row in rows if inspect(row)["snapshot_status"] != "verified_pre_race"]
    tables = json.loads((raw / f"{entry['race_id']}.json").read_text(encoding="utf-8"))
    results = result_tables(tables) if rows[0]["record_type"] == "result" else {}
    return {**identity, "metadata": metadata,
            "pre_race": {"status": "available" if validated else "missing",
                         "riders": validated,
                         "line_prediction": rows[0].get("line_prediction") if validated else None},
            "observed_after_start": {"riders": other, "line_prediction": rows[0].get("line_prediction")
                                     if other else None},
            "official_results": results or None,
            "counts": {"pre_race_rows": len(validated), "has_results": bool(results.get("finish")),
                       "finish_rows": len(results.get("finish", [])),
                       "has_payouts": bool(results.get("payout_table"))}}


def create(reference, data):
    try:
        reference.create(data, timeout=45)
        return True
    except Exception as exc:
        if getattr(exc, "code", None) != HTTPStatus.CONFLICT:
            raise
        return False


class Archive:
    def __init__(self, client, credential):
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        self.root = client.collection(COLLECTION)
        self.key = serialization.load_pem_private_key(credential["private_key"].encode(), password=None)
        self.key_id = credential["private_key_id"]
        self.aes = AESGCM
        self.padding = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                    algorithm=hashes.SHA256(), label=None)

    def put(self, data):
        sha = digest(data)
        compressed = gzip.compress(data, mtime=0)
        blocks = [compressed[offset:offset + CHUNK_BYTES]
                  for offset in range(0, len(compressed), CHUNK_BYTES)]
        reused, stored = 0, 0
        for index, block in enumerate(blocks):
            name = f"blob-{sha}-{index:05d}"
            reference = self.root.document(name)
            context = name.encode()
            key = self.aes.generate_key(bit_length=256)
            nonce = os.urandom(12)
            ciphertext = self.aes(key).encrypt(nonce, block, context)
            value = {"ciphertext": ciphertext, "nonce": nonce,
                     "wrapped_key": self.key.public_key().encrypt(key, self.padding),
                     "key_id": self.key_id}
            inserted = create(reference, value)
            snapshot = reference.get(timeout=45)
            if not snapshot.exists:
                raise RuntimeError("Archive chunk missing after create")
            saved = snapshot.to_dict()
            if saved["key_id"] != self.key_id:
                raise RuntimeError("Archive uses a different encryption key; retain the original key")
            cipher_key = self.key.decrypt(saved["wrapped_key"], self.padding)
            if self.aes(cipher_key).decrypt(saved["nonce"], saved["ciphertext"], context) != block:
                raise ValueError("Archived chunk differs from source")
            size = sum(len(saved[field]) for field in ("ciphertext", "nonce", "wrapped_key"))
            stored += size
            reused += not inserted
        return {"sha256": sha, "bytes": len(data), "stored_bytes": stored,
                "blocks": len(blocks), "reused_blocks": reused}

    def restore_blob(self, sha, count):
        if not re.fullmatch(r"[a-f0-9]{64}", sha) or type(count) is not int or count < 1:
            raise ValueError("Invalid archive block reference")
        blocks = []
        for index in range(count):
            name = f"blob-{sha}-{index:05d}"
            snapshot = self.root.document(name).get(timeout=45)
            saved = snapshot.to_dict()
            if not saved or saved["key_id"] != self.key_id:
                raise ValueError("Archived block unavailable with the supplied key")
            key = self.key.decrypt(saved["wrapped_key"], self.padding)
            blocks.append(self.aes(key).decrypt(saved["nonce"], saved["ciphertext"], name.encode()))
        content = gzip.decompress(b"".join(blocks))
        if digest(content) != sha:
            raise ValueError("Archive content checksum mismatch")
        return content


def restore(archive_id, output, archive):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}-[a-f0-9]{64}", archive_id):
        raise ValueError("Invalid archive ID")
    record = archive.root.document("run-" + archive_id).get(timeout=45).to_dict()
    if not record:
        raise FileNotFoundError(archive_id)
    manifest = json.loads(archive.restore_blob(record["manifest_sha256"], record["manifest_blocks"]))
    output.mkdir(parents=True, exist_ok=False)
    for name, entry in manifest["files"].items():
        path = output / name
        if not path.resolve().is_relative_to(output.resolve()):
            raise ValueError("Unsafe filename in archive")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as handle:
            handle.write(archive.restore_blob(entry["sha256"], entry["blocks"]))


def persist(output, summary, archive):
    started = perf_counter()
    files = {}
    for path in sorted(output.rglob("*")):
        if path.is_file():
            files[path.relative_to(output).as_posix()] = archive.put(path.read_bytes())
    archive_name = f"{summary['target_date']}-{digest(encode({k: v['sha256'] for k, v in files.items()}))}"
    # The manifest is encrypted as well; its Firestore catalog entry is written only after block verification.
    manifest = archive.put(encode({"files": files, "target_date": summary["target_date"]}))
    record = {"manifest_sha256": manifest["sha256"], "manifest_blocks": manifest["blocks"],
              "target_date": summary["target_date"]}
    reference = archive.root.document("run-" + archive_name)
    create(reference, record)
    if reference.get(timeout=45).to_dict() != record:
        raise ValueError("Archive catalog readback mismatch")
    unique = {item["sha256"]: item for item in files.values()}
    receipt = {**summary, "archive_id": archive_name, "collection": COLLECTION,
            "file_count": len(files), "logical_bytes": sum(item["bytes"] for item in files.values()),
            "stored_bytes_excluding_firestore_overhead": sum(item["stored_bytes"]
                                                             for item in unique.values()) + manifest["stored_bytes"],
            "archive_seconds": round(perf_counter() - started, 3)}
    receipt["reused_blocks"] = sum(item["reused_blocks"] for item in unique.values())
    create(archive.root.document("receipt-" + archive_name), receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--date", type=date.fromisoformat)
    action.add_argument("--restore")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--raw-dir", type=Path)
    parser.add_argument("--store", action="store_true")
    args = parser.parse_args()
    output = args.out.resolve()
    if args.raw_dir and output.is_relative_to(args.raw_dir.resolve()):
        parser.error("--out must be outside --raw-dir")
    if args.store or args.restore:
        credential = json.loads(os.environ["FIREBASE_SERVICE_ACCOUNT_JSON"])
        archive = Archive(get_firestore_client(), credential)
    if args.restore:
        restore(args.restore, output, archive)
        return
    summary = run_date(args.date, output, args.raw_dir)
    if args.store:
        summary = persist(output, summary, archive)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
