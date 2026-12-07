"""Build a redacted dashboard report from saved runs; optionally seed the demo Emulator."""
import argparse
from datetime import date, datetime
import csv
import json
import math
import os
from pathlib import Path
import re
import tempfile
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from publish_official import DB, SERVER, unwire, wire

STAGES = {"collect", "validate", "score", "publish", "results", "statistics"}
STATES = {"pending", "running", "success", "failed", "blocked"}
CONNECTIONS = STATES | {"connected", "disconnected"}
ERRORS = {
    "TimeoutError": ("timeout", True),
    "PermissionError": ("permission", False),
    "ValueError": ("invalid", False),
    "ConnectionError": ("unavailable", True),
    "OSError": ("unavailable", True),
}
OPS = "kr_admin_v1/operations"


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("timestamp missing or invalid")
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("timestamp must include timezone")
    return parsed


def count(value):
    return type(value) is int and value >= 0


def safe_stage(stage):
    result = {}
    if stage.get("status") not in STATES:
        raise ValueError("invalid telemetry status")
    result["status"] = stage["status"]
    for field in ("processed", "success", "failed"):
        if field in stage:
            if not count(stage[field]):
                raise ValueError("invalid operation counter")
            result[field] = stage[field]
    seconds = stage.get("seconds")
    if seconds is not None:
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
            raise ValueError("invalid elapsed time")
        result["seconds"] = seconds
    if "processed" in result and result.get("success", 0) + result.get("failed", 0) > result["processed"]:
        raise ValueError("operation counters exceed processed")
    return result


def read_journal(path):
    data = path.read_bytes()
    records = data.splitlines(keepends=True)
    if records and not records[-1].endswith(b"\n"):
        records.pop()  # Ignore only the unterminated tail from an interrupted append.
    return [json.loads(line) for line in records]


def races(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            day = row["race_date"]
            venue = row["venue_code"]
            number = row["race_number"]
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or not re.fullmatch(r"[0-9]{2}", venue) or (
                    not re.fullmatch(r"0?[1-9]|1[0-2]", number)):
                raise ValueError("invalid diagnostics race key")
            date.fromisoformat(day)
            key = f"{day}/{venue}/{int(number):02}"
            kinds = []
            if row["status"] == "missing":
                kinds.append("missing")
            elif row["status"] in {"mismatch", "time_unknown"}:
                kinds.append("unlinked")
            duplicates = row.get("duplicate_records")
            if duplicates and int(duplicates) > 0:
                kinds.append("duplicate")
            for kind in kinds:
                # Historical data is never reacquired by this adapter.
                yield {"kind": kind, "stage": "validate", "ref": key, "retry": False}


def journal_view(events):
    latest, history, attempts = {}, [], {}
    run_ids = {event["run_id"] for event in events}
    if len(run_ids) > 1:
        raise ValueError("journal contains multiple runs")
    for event in events:
        stage, status = event["stage"], event["status"]
        if stage not in {"collect", "validate", "score"}:
            continue
        if status not in {"running", "success", "failed"}:
            raise ValueError("invalid journal status")
        started = timestamp(event["started_at"])
        finished_value = event.get("finished_at")
        finished = timestamp(finished_value) if finished_value else started
        if finished < started or (status != "running" and finished_value is None):
            raise ValueError("invalid journal time order")
        key = (stage, started)
        if latest.get(stage, (None,))[0] is not None and started < latest[stage][0]:
            raise ValueError("journal attempts out of order")
        if key in attempts and attempts[key] == event:
            continue
        if key in attempts and (attempts[key]["status"] != "running" or status == "running"):
            raise ValueError("conflicting terminal record for attempt")
        attempts[key] = event
        counts = event.get("counts") or {}
        panel = {"status": status, "seconds": event.get("elapsed_seconds")}
        if stage == "collect":
            total = counts.get("manifest_entries")
            if count(total):
                panel["processed"] = total
        elif stage == "validate":
            total = counts.get("races")
            matched = counts.get("matched")
            if count(total):
                panel["processed"] = total
                if count(matched):
                    panel["success"] = matched
                    panel["failed"] = total - matched
        elif stage == "score" and count(counts.get("scores_generated")):
            panel["success"] = counts["scores_generated"]
            if not counts["scores_generated"] and counts.get("formal_models_held", 0) > 0:
                panel["status"] = "blocked"
        latest[stage] = (started, finished, safe_stage(panel))
        if status == "failed":
            code, retry = ERRORS.get(event.get("error_type"), ("unavailable", False))
            # Never include upstream exception text, local paths or run identifiers.
            history.append((started, {"stage": stage, "code": code, "at": finished_value,
                                      "ref": f"{stage}-{len(history) + 1}", "retry": retry}))
    errors = [row | {"retry": row["retry"] and latest[row["stage"]][0] == at and
                    latest[row["stage"]][2]["status"] == "failed"} for at, row in history]
    return latest, errors


def project(events, diagnostics=(), telemetry=None):
    latest, errors = journal_view(events)
    stages = {key: value[2] for key, value in latest.items()}
    dates = [value[1] for value in latest.values()]
    issues = list(diagnostics)
    report = {"stages": stages, "issues": issues, "errors": errors, "storage": [], "connections": {}}
    if telemetry is not None:
        telemetry_at = timestamp(telemetry["updated_at"])
        dates.append(telemetry_at)
        for key, stage in telemetry.get("stages", {}).items():
            if key not in STAGES:
                raise ValueError("unknown telemetry stage")
            if key in latest and telemetry_at < latest[key][1]:
                raise ValueError("telemetry cannot overwrite a newer observation")
            stages[key] = safe_stage(stage)
        for key, value in telemetry.get("connections", {}).items():
            if key in {"scoring", "publication"} and value in CONNECTIONS:
                report["connections"][key] = value
        for row in telemetry.get("storage", []):
            area = row.get("area", "")
            if not re.fullmatch(r"[a-z0-9_-]{1,40}", area) or row.get("basis") not in {"measured", "estimated"}:
                raise ValueError("invalid storage telemetry")
            values = {key: row[key] for key in ("count", "bytes", "growth_bytes") if key in row}
            if any(not count(value) for key, value in values.items() if key != "growth_bytes") or (
                    "growth_bytes" in values and type(values["growth_bytes"]) is not int):
                raise ValueError("invalid storage telemetry number")
            report["storage"].append({"area": area, "basis": row["basis"], **values})
        for row in telemetry.get("unscored", []):
            if not isinstance(row, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}/[0-9]{2}/(?:0[1-9]|1[0-2])", row):
                raise ValueError("invalid unscored race key")
            issues.append({"kind": "unscored", "stage": "score", "ref": row, "retry": False})
    issues = list({(row["kind"], row["stage"], row["ref"]): row for row in issues}.values())
    report["issues"] = sorted(issues, key=lambda row: (row["kind"], row["ref"]))
    if not dates:
        raise ValueError("no observed operation timestamps")
    report["updated_at"] = max(dates).isoformat()
    return report


def save_local(path, report):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as handle:
            tmp = Path(handle.name)
            json.dump(report, handle, indent=2, ensure_ascii=False, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def emulator_request(suffix, body=None):
    if os.environ.get("FIRESTORE_EMULATOR_HOST") != SERVER:
        raise ValueError("only the configured loopback demo Emulator is supported")
    request = Request(f"http://{SERVER}/v1/{DB}/documents{suffix}",
                      data=None if body is None else json.dumps(body, allow_nan=False).encode(),
                      headers={"Authorization": "Bearer owner", "Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=8) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


def store_emulator(report):
    if len(json.dumps(report, ensure_ascii=False, allow_nan=False).encode()) > 800_000:
        raise ValueError("operations report requires smaller source window")
    code, prior = emulator_request(f"/{OPS}")
    if code not in (200, 404):
        raise RuntimeError(f"Emulator read refused ({code})")
    if code == 200:
        previous = unwire({"mapValue": {"fields": prior["fields"]}})
        if previous == report:
            return "unchanged"
        if timestamp(previous.get("updated_at")) >= timestamp(report["updated_at"]):
            raise ValueError("report is older or conflicts at the same timestamp")
        condition = {"updateTime": prior["updateTime"]}
    else:
        condition = {"exists": False}
    code, _ = emulator_request(":commit", {"writes": [{
        "update": {"name": f"{DB}/documents/{OPS}", "fields": wire(report)["mapValue"]["fields"]},
        "currentDocument": condition,
    }]})
    if code != 200:
        raise RuntimeError(f"Emulator write refused ({code}); compare the current report before retrying")
    return "stored"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--diagnostics", type=Path)
    parser.add_argument("--telemetry", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--write-emulator", action="store_true")
    cli = parser.parse_args()
    telemetry = json.loads(cli.telemetry.read_bytes()) if cli.telemetry else None
    report = project(read_journal(cli.journal), races(cli.diagnostics) if cli.diagnostics else (), telemetry)
    save_local(cli.out, report)
    if cli.write_emulator:
        print(store_emulator(report))


if __name__ == "__main__":
    main()
