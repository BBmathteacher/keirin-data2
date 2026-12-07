"""Project an approved scoring export, optionally appending to the demo Emulator."""
import argparse
import base64
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from validate_publication import instant, validate, validate_analysis

PUBLIC = "kr_analytics_daily_v1"
PROJECT = "demo-kr-analytics"
SERVER = "127.0.0.1:8793"
DB = f"projects/{PROJECT}/databases/(default)"
ARTIFACT_FORMAT = "kr_approved_scoring_export_v1"
# Approved 2026-12-07: the public projection carries SS/S/A/B only. Rank-outside races are kept
# in the admin-only internal document (internal_store.py).
PUBLIC_RANKS = ("SS", "S", "A", "B")


def utc_now():
    return datetime.now(timezone.utc)


def stamp(now):
    return now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def key(row):
    return {"venue_code": row["venue_code"], "race_number": row["race_number"]}


def daily(day, rows, updated):
    return {"schema_version": "1", "race_date": day, "publication_status": "approved_official_v1",
            "races": rows, "race_keys": [key(row) for row in rows], "updated_at": stamp(updated)}


def convert(record, approved_models, now):
    if record["eligibility"] != "verified_pre_race" or record["status"] != "accepted":
        raise ValueError("not_accepted_pre_race")
    for name in ("capture_id", "catalog_sha256"):
        if not isinstance(record[name], str) or not re.fullmatch(r"[a-f0-9]{64}", record[name]):
            raise ValueError("invalid frozen source identity")
    model = {"name": record["model_id"], "version": record["model_version"]}
    if model | {"catalog_sha256": record["catalog_sha256"]} not in approved_models:
        raise ValueError("model_not_approved")
    row = {name: record[name] for name in (
        "venue_code", "venue_name", "race_number", "grade", "period", "scheduled_start_at", "captured_at")}
    row["scheduled_start_at"] = stamp(instant(row["scheduled_start_at"]))
    if not instant(row["captured_at"]) <= instant(record["cutoff"]) <= instant(record["scored_at"]):
        raise ValueError("invalid frozen scoring order")
    row["scoring"] = {"status": "official_scored", "final_score_allowed": True,
                      **{name: record[name] for name in ("score", "rank", "scored_at")}}
    details = record["display"]
    # The complete source analysis must pass first (rider figures, missing-value reasons, lines),
    # even though only the own-analysis part is projected for invited readers.
    validate_analysis({
        **{name: details[name] for name in ("tickets", "lines", "riders", "breakdown",
                                            "bank_adjustment", "selection_reason")},
        "schema_version": "2" if any("missing" in rider for rider in details["riders"]) else "1",
        "publication_status": "approved_official_analysis_v1", "model": model})
    # Invitation-only (schema 3): own analysis only. Rider names/figures and line forecasts are
    # source detail and stay out of the invited-reader projection.
    row["analysis"] = {
        **{name: details[name] for name in ("tickets", "breakdown", "bank_adjustment", "selection_reason")},
        "riders": [{"car_number": rider["car_number"]} for rider in details["riders"]],
        "schema_version": "3", "publication_status": "approved_official_analysis_v1", "model": model,
    }
    if "score_100" in record:
        row["analysis"]["score_100"] = record["score_100"]
    day = record["race_date"]
    validate(daily(day, [row], now), extended=True)
    return day, row


def wire(value, timestamp=False):
    if timestamp:
        return {"timestampValue": value}
    if isinstance(value, dict):
        return {"mapValue": {"fields": {k: wire(v, k == "scheduled_start_at") for k, v in value.items()}}}
    if isinstance(value, list):
        return {"arrayValue": {"values": [wire(v) for v in value]}}
    if value is None:
        return {"nullValue": None}
    if isinstance(value, bool):
        return {"booleanValue": value}
    if isinstance(value, int):
        return {"integerValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    return {"stringValue": value}


def unwire(value):
    kind, data = next(iter(value.items()))
    if kind == "mapValue":
        return {k: unwire(v) for k, v in data.get("fields", {}).items()}
    if kind == "arrayValue":
        return [unwire(v) for v in data.get("values", [])]
    if kind == "integerValue":
        return int(data)
    return data


class Emulator:
    collection = PUBLIC
    writer_claim = "kr_emulator_publisher"

    def __init__(self):
        if os.environ.get("FIRESTORE_EMULATOR_HOST") != SERVER:
            raise ValueError("only the configured demo Emulator is supported")

    def token(self):
        now = int(utc_now().timestamp())
        payload = {"iss": f"https://securetoken.google.com/{PROJECT}", "aud": PROJECT,
                   "sub": "kr-demo-publisher", "iat": now, "exp": now + 3600,
                   self.writer_claim: True, "firebase": {"sign_in_provider": "custom"}}
        parts = ({"alg": "none", "typ": "JWT"}, payload)
        return ".".join(base64.urlsafe_b64encode(json.dumps(p).encode()).decode().rstrip("=") for p in parts) + "."

    def request(self, suffix, payload=None, *, anonymous=False):
        headers = {"Content-Type": "application/json"}
        if not anonymous:
            headers["Authorization"] = "Bearer " + self.token()
        request = Request(f"http://{SERVER}/v1/{DB}/documents{suffix}",
                          data=None if payload is None else json.dumps(payload, allow_nan=False).encode(),
                          headers=headers)
        try:
            with urlopen(request, timeout=8) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            return error.code, json.load(error)
        except (URLError, TimeoutError):
            return 503, {}

    def get(self, day, *, anonymous=False):
        return self.request(f"/{self.collection}/{day}", anonymous=anonymous)

    def commit(self, day, document, prior):
        fields = wire({k: v for k, v in document.items() if k != "updated_at"})["mapValue"]["fields"]
        update = {"name": f"{DB}/documents/{self.collection}/{day}", "fields": fields}
        precondition = {"updateTime": prior["updateTime"]} if prior else {"exists": False}
        return self.request(":commit", {"writes": [{
            "update": update, "currentDocument": precondition,
            "updateTransforms": [{"fieldPath": "updated_at", "setToServerValue": "REQUEST_TIME"}],
        }]})

    def append(self, day, row):
        for _ in range(4):
            code, prior = self.get(day)
            if code not in (200, 404):
                return "read_failed"
            existing = unwire({"mapValue": {"fields": prior["fields"]}}) if code == 200 else None
            if existing:
                try:
                    validate(existing, extended=True)
                except (ValueError, TypeError, OverflowError):
                    return "existing_document_incompatible"
                previous = next((r for r in existing["races"] if key(r) == key(row)), None)
                if previous is not None:
                    previous["scheduled_start_at"] = stamp(instant(previous["scheduled_start_at"]))
                    return "already_published" if previous == row else "conflicting_existing_race"
            now = utc_now()
            if now >= instant(row["scheduled_start_at"]):
                return "race_already_started"
            document = daily(day, (existing["races"] if existing else []) + [row], now)
            code, response = self.commit(day, document, prior if existing else None)
            if code == 200:
                return "published", response["commitTime"]
            if response.get("error", {}).get("status") in ("ABORTED", "FAILED_PRECONDITION", "ALREADY_EXISTS", "UNAVAILABLE") or code == 503:
                continue
            return "commit_rejected"
        return "retry_exhausted"


def run(artifact, approval, store=None, clock=utc_now):
    started = stamp(clock())
    if hashlib.sha256(artifact).hexdigest() != approval.get("artifact_sha256"):
        raise ValueError("artifact digest differs from approval")
    exported = json.loads(artifact)
    if exported.get("format") != ARTIFACT_FORMAT or not isinstance(exported.get("records"), list):
        raise ValueError("invalid official export manifest")
    if not isinstance(approval.get("approved_models"), list) or not approval["approved_models"]:
        raise ValueError("missing approved models")
    rows, entries = [], []
    for position, record in enumerate(exported["records"], 1):
        try:
            day, row = convert(record, approval["approved_models"], clock())
        except KeyError as error:
            entries.append({"row": position, "reason": f"missing_field:{error.args[0]}"})
        except (ValueError, TypeError, OverflowError) as error:
            entries.append({"row": position, "reason": str(error)})
        else:
            race = (day, row["venue_code"], row["race_number"])
            rows.append((position, race, row))
    duplicates = Counter(race for _, race, _ in rows)
    for position, race, row in rows:
        if duplicates[race] > 1:
            reason = "duplicate_input_race"
        elif row["scoring"]["rank"] not in PUBLIC_RANKS:
            reason = "internal_only_rank"
        elif store is None and clock() >= instant(row["scheduled_start_at"]):
            reason = "race_already_started"
        elif store is None:
            reason = "would_publish"
        else:
            reason = store.append(race[0], row)
        entry = {"row": position, "race_key": list(race), "reason": reason}
        if isinstance(reason, tuple):
            entry["reason"], entry["updated_at"] = reason
        entries.append(entry)
    totals = Counter(entry["reason"] for entry in entries)
    return {"started_at": started, "finished_at": stamp(clock()), "mode": "emulator" if store else "dry_run",
            "processed": len(entries), "published": totals["published"],
            "counts_by_reason": totals, "rows": sorted(entries, key=lambda entry: entry["row"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--approval", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--write-emulator", action="store_true")
    parser.add_argument("--write-production", action="store_true", help="kr-publisher, administrator-only data")
    args = parser.parse_args()
    if args.write_production:
        from production_store import production
        store = production(Emulator)()
    else:
        store = Emulator() if args.write_emulator else None
    with args.report.open("x", encoding="utf-8") as report:
        try:
            result = run(args.artifact.read_bytes(), json.loads(args.approval.read_bytes()), store)
        except (ValueError, TypeError, AttributeError, OSError) as error:
            result = {"finished_at": stamp(utc_now()), "processed": 0, "published": 0,
                      "failure": str(error)}
            json.dump(result, report, ensure_ascii=False, indent=2)
            parser.exit(1, "Publication manifest rejected; see report.\n")
        json.dump(result, report, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
