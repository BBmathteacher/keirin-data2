"""Run records for the administrator dashboard (kr_admin_v1/operations, administrator read only).

Each daily-operations run (朝 morning / 昼 noon / 夜 night, or a manual run) is summarised from the files
the run itself produced: the collector's collection_status.json, the stage records out/*/status.json,
the review draft, the approval history and the results export. Only counts, states, times and version
names are recorded: no race, rider or page content, and no log or error text.

The document keeps the latest runs (newest first). A run is added once (keyed by the workflow run id and
attempt); a stored run is never changed. The write is conditional on the stored version, so concurrent
runs cannot overwrite each other.

  python -m daily_ops.operations build --raw-dir raw --out-dir out --report operations-run.json ...
  python -m daily_ops.operations put --report operations-run.json
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import csv
import json
from pathlib import Path
import sys

PATH = "kr_admin_v1/operations"
SCHEMA = "operations_v1"
KEEP = 120
LABELS = ("morning", "noon", "night", "manual", "monthly", "backfill")
MODES = ("prerace", "results", "bank_build", "bank_backfill")
RANKS = ("SS", "S", "A", "B", "ランク外")
# Stages whose success means the production Firestore was written.
PRODUCTION_STAGES = ("publish_production", "internal_production", "source_detail_production", "results_production")


def instant(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def iso(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if value else None


def seconds(start, end):
    start, end = instant(start), instant(end)
    return round((end - start).total_seconds(), 1) if start and end and end >= start else None


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def collection(raw_dir):
    status = load(Path(raw_dir) / "collection_status.json")
    if not isinstance(status, dict):
        return None, None
    saved, failed = status.get("detail_saved", 0), status.get("detail_failed", 0) + status.get("list_failed", 0)
    summary = {"venues": status.get("venues"), "target_races": status.get("races"), "saved": saved, "failed": failed,
               "skipped_started": status.get("skipped_started"), "requests": status.get("requests"),
               "success_rate": round(saved / (saved + failed), 4) if saved + failed else None,
               "result": status.get("result")}
    stage = {"stage": "collect", "state": {"ok": "ok", "partial": "partial"}.get(status.get("result"), "failed"),
             "started_at": status.get("started_at"), "finished_at": status.get("finished_at")}
    return summary, stage


def scoring(out_dir):
    """Scored and unscored races and the proposed ranks, from the review draft (all races of the run)."""
    draft = load(Path(out_dir) / "prerace" / "review" / "review-draft.json")
    if not isinstance(draft, dict):
        return None
    races, unscored = draft.get("races") or [], draft.get("unscored") or []
    ranks = Counter(r.get("rank_proposed") for r in races)
    summary = {"scored": len(races), "unscored": len(unscored),
               "ranks": {rank: ranks.get(rank, 0) for rank in RANKS},
               "unscored_reasons": dict(sorted(Counter(str(r.get("reason") or r.get("status")) for r in unscored).items()))}
    history = load(Path(out_dir) / "auto" / "approval" / "approval-history.json")
    if isinstance(history, dict) and isinstance(history.get("counts"), dict):
        summary["approval"] = {k: history["counts"].get(k, 0) for k in ("approved", "internal_only", "rejected")}
    return summary


def bank_versions(out_dir):
    """Bank-correction versions the engine actually used (from the scored candidates' audit)."""
    path = Path(out_dir) / "prerace" / "scores" / "report" / "candidates.csv"
    used = Counter()
    try:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            for row in csv.DictReader(handle):
                try:
                    version = json.loads(row.get("item_audit") or "{}").get("bank", {}).get("inputs", {}).get("version")
                except ValueError:
                    continue
                used[version or "unavailable"] += 1
    except OSError:
        return None
    return dict(sorted(used.items()))


def results(out_dir):
    export = load(Path(out_dir) / "settle" / "results-export.json")
    if not isinstance(export, dict):
        return None
    races = export.get("races") or []
    return {"races": len(races), "final": sum(r.get("status") == "final" for r in races),
            "cancelled": sum(r.get("status") == "cancelled" for r in races)}


# Store reports of the write stages: (area, report file or stage stdout) -> counts by outcome.
STORE_REPORTS = (("approved", "auto/publish-report.json"), ("internal", "internal/internal-report.json"),
                 ("source_detail", "internal/source-detail-report.json"),
                 ("results", "settle/logs/results_production.out"), ("results", "settle/logs/results_dry_run.out"))
SAVED = {"saved", "stored", "published"}
SKIPPED = {"already_saved", "unchanged", "kept_complete", "exists",
           "already_stored", "kept_earlier_capture", "already_published", "conflicting_existing_race"}
PLANNED = {"would_save", "would_store", "would_publish"}


def storage(out_dir):
    """Rows saved, skipped by the duplicate guard, planned (dry run) and refused, per stored area."""
    found = {}
    for area, name in STORE_REPORTS:
        report = load(Path(out_dir) / name)
        if not isinstance(report, dict) or not isinstance(report.get("rows"), list):
            continue
        reasons = Counter(str(row.get("reason")) for row in report["rows"] if isinstance(row, dict))
        counts = found.setdefault(area, {"saved": 0, "skipped_duplicate": 0, "planned": 0, "other": 0})
        for reason, n in reasons.items():
            kind = ("saved" if reason in SAVED else "skipped_duplicate" if reason in SKIPPED else
                    "planned" if reason in PLANNED else "other")
            counts[kind] += n
    return found or None


def stages(out_dir, collected):
    found = [collected] if collected else []
    records = []
    for path in Path(out_dir).glob("*/status.json"):
        status = load(path)
        if isinstance(status, dict):
            records.append((status.get("started_at") or "", path.parent.name, status))
    for _, part, status in sorted(records):
        for entry in status.get("stages", []):
            found.append({"stage": part + "/" + str(entry.get("stage")), "state": entry.get("state"),
                          "started_at": entry.get("started_at"), "finished_at": entry.get("finished_at"),
                          "exit_code": entry.get("exit_code")})
    for entry in found:
        entry["seconds"] = seconds(entry.get("started_at"), entry.get("finished_at"))
    return found


def errors(found, extra):
    """Stage names and states only; a skipped stage records that its input was missing."""
    rows = [{"stage": s["stage"], "state": s["state"], "exit_code": s.get("exit_code"),
             "kind": "missing_input" if s["state"] == "skipped" else "stage_" + str(s["state"])}
            for s in found if s.get("state") not in ("ok", "awaiting_approval")]
    return rows + extra


def bank(log):
    """Monthly bank update and past-day backfill (kr-v30-bank-monthly.yml): the JSON lines the steps wrote
    (one per day: saved / skipped because stored complete / planned / failed; one per monthly build)."""
    try:
        lines = [json.loads(line) for line in Path(log).read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError, TypeError):
        return None
    days = [line for line in lines if isinstance(line, dict) and "day" in line]
    outcome = Counter(str(line.get("outcome")) for line in days)
    built = next((line for line in lines if isinstance(line, dict) and "build" in line), None)
    return {"days": len(days), "saved": outcome["saved"],
            "skipped_duplicate": outcome["skipped_stored"] + outcome["kept_complete"] + outcome["unchanged"],
            "planned": outcome["would_save"], "failed": outcome["failed"],
            "build": {k: built.get(k) for k in ("build", "month", "stored")} if built else None}


def build(args, clock=lambda: datetime.now(timezone.utc)):
    collected, collect_stage = collection(args.raw_dir)
    found = stages(args.out_dir, collect_stage)
    finished = clock()
    extra = []
    if args.bank_fetch == "unavailable":
        extra.append({"stage": "bank_versions_read", "state": "failed", "exit_code": None, "kind": "firestore_read"})
    if args.job_status and args.job_status != "success":
        extra.append({"stage": "workflow", "state": args.job_status, "exit_code": None, "kind": "workflow_" + args.job_status})
    writes = {s["stage"].split("/")[-1]: s["state"] for s in found if s["stage"].split("/")[-1] in PRODUCTION_STAGES}
    if not args.production:
        firebase = "not_attempted"
    elif args.bank_fetch == "unavailable" or any(state != "ok" for state in writes.values()):
        firebase = "failed"
    else:
        firebase = "connected" if writes or args.bank_fetch == "ok" else "not_attempted"
    states = [s["state"] for s in found] + [e["state"] for e in extra]
    banked = bank(args.bank_log) if args.mode.startswith("bank_") and args.bank_log else None
    if args.mode.startswith("bank_"):
        # The bank workflow has no stage records: its outcome lines and the job status decide.
        failed = banked is None or banked["failed"] or any(s in ("failed", "cancelled", "failure") for s in states)
        result = "failed" if failed else "ok"
        if args.production:
            firebase = "failed" if banked is None or banked["failed"] else "connected"
    else:
        result = ("failed" if not found or any(s in ("failed", "skipped", "cancelled", "failure") for s in states) else
                  "partial" if "partial" in states else "ok")
    from scoring.seven.models import CURRENT_VERSION
    return {
        "run_id": f"{args.run_id}-{args.run_attempt}", "label": args.label, "mode": args.mode,
        "target_date": args.target_date, "slot": args.slot, "venue": args.venue or None,
        "trigger": args.trigger, "production": args.production,
        "started_at": args.started_at, "finished_at": iso(finished),
        "seconds": seconds(args.started_at, iso(finished)),
        "result": result,
        "collection": collected, "scoring": scoring(args.out_dir) if args.mode == "prerace" else None,
        "results": results(args.out_dir) if args.mode == "results" else None,
        "bank": banked,
        "stages": found, "errors": errors(found, extra), "storage": storage(args.out_dir),
        "scheduled_for": args.scheduled_for or None, "actions_run": args.run_id,
        "firebase": {"status": firebase, "bank_versions_read": args.bank_fetch, "writes": writes},
        "versions": {"scoring": CURRENT_VERSION,
                     "bank_used": bank_versions(args.out_dir) if args.mode == "prerace" else None,
                     "bank_available": sorted(p.stem for p in Path(args.bank_dir).glob("*.json"))
                     if args.bank_dir and Path(args.bank_dir).is_dir() else None},
        "schedule_enabled": args.schedule_enabled,
        "schedule_variable": "KR_V30_BANK_MONTHLY_ENABLED" if args.mode.startswith("bank_") else "KR_DAILY_SCHEDULE_ENABLED",
    }


def merge(prior, run, now):
    """New document with the run added in front (once). None when the run is already stored."""
    runs = list((prior or {}).get("runs") or [])
    if any(r.get("run_id") == run["run_id"] for r in runs):
        return None
    if prior is not None and prior.get("schema") != SCHEMA:
        raise ValueError("stored operations document has another schema")
    runs = sorted([run, *runs], key=lambda r: r.get("started_at") or "", reverse=True)[:KEEP]
    return {"schema": SCHEMA, "updated_at": now, "runs": runs}


def put(store, run, now=None):
    now = now or iso(datetime.now(timezone.utc))
    for _ in range(4):
        prior = store.read(PATH)
        document = merge(prior["payload"] if prior else None, run, now)
        if document is None:
            return "unchanged"
        try:
            store.write(PATH, document, prior)
            return "saved"
        except RuntimeError as error:
            if "409" not in str(error) and "400" not in str(error):
                raise
    raise RuntimeError("write failed: conflict")


def flag(value):
    return str(value).lower() == "true"


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build")
    b.add_argument("--raw-dir", type=Path, required=True)
    b.add_argument("--out-dir", type=Path, required=True)
    b.add_argument("--bank-dir", type=Path)
    b.add_argument("--report", type=Path, required=True)
    b.add_argument("--label", choices=LABELS, required=True)
    b.add_argument("--mode", choices=MODES, required=True)
    b.add_argument("--bank-log", type=Path, help="bank workflow outcomes (JSON lines)")
    b.add_argument("--target-date", required=True)
    b.add_argument("--slot", default="all")
    b.add_argument("--venue", default="")
    b.add_argument("--trigger", choices=("schedule", "manual"), required=True)
    b.add_argument("--production", type=flag, default=False)
    b.add_argument("--schedule-enabled", type=flag, default=False)
    b.add_argument("--run-id", required=True)
    b.add_argument("--run-attempt", default="1")
    b.add_argument("--started-at", required=True)
    b.add_argument("--bank-fetch", choices=("ok", "unavailable", "not_attempted"), default="not_attempted")
    b.add_argument("--job-status", default="")
    b.add_argument("--scheduled-for", default="", help="JST time the cron of this run was set for")
    p = sub.add_parser("put")
    p.add_argument("--report", type=Path, required=True)
    args = cli.parse_args(argv)
    if args.action == "build":
        run = build(args)
        args.report.write_text(json.dumps(run, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({"result": run["result"], "stages": len(run["stages"]), "errors": len(run["errors"]),
                          "firebase": run["firebase"]["status"]}))
        return 0
    try:
        from daily_ops.bank_store import Store
        outcome = put(Store(), json.loads(args.report.read_text(encoding="utf-8")))
    except Exception as error:  # noqa: BLE001  kind only, never the message
        print(json.dumps({"operations": "failed", "error": type(error).__name__}))
        return 1
    print(json.dumps({"operations": outcome}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
