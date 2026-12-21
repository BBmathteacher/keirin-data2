"""KR Analytics daily operations: connect existing collection, scoring and publication tools.

Each stage calls the existing approved CLI unchanged and records its outcome in status.json
after every stage, so a failed stage never hides the evidence of earlier stages.

  prerace  normalize collector output -> freeze seven official scores -> scoring report
           -> unapproved review draft (rank/display stay empty: they come from approval only)
  auto     automatic approval of races passing every quality check -> projection -> signed ledger
           -> dry run (or demo Emulator)
  publish  approved review + approval ledger -> public projection -> dry run (or demo Emulator)
  results  normalize result capture -> evaluate frozen pre-race scores (hit/return statistics)

Production Firestore writes are not implemented here (approval gate, STEP 6).
"""
import argparse
import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from scoring.seven.ranks import POLICY as RANK_POLICY, rank_of

ROOT = Path(__file__).resolve().parent.parent
REVIEW = ROOT / "kp-analytics" / "firestore-review"
# Fields the approved contract (DATA-1.6.1) takes from the approval side, never from the engine.
APPROVAL_ONLY = ("catalog_sha256", "venue_name", "grade", "period", "rank", "scored_at", "display")


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class Run:
    def __init__(self, out, kind, runner=subprocess.run):
        self.out, self.runner = out, runner
        out.mkdir(parents=True, exist_ok=False)
        self.status = {"kind": kind, "started_at": now(), "stages": []}
        self.save()

    def save(self):
        tmp = self.out / "status.json.tmp"
        tmp.write_text(json.dumps(self.status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.out / "status.json")

    def stage(self, name, command, *, cwd=ROOT, partial_codes=(), needs=(), storage_report=None):

        """Run one CLI. Exit codes in partial_codes mean usable output with recorded issues."""
        log = self.out / "logs"
        log.mkdir(exist_ok=True)
        entry = {"stage": name, "started_at": now()}
        missing = [str(p) for p in needs if not Path(p).exists()]
        if missing:
            entry.update(state="skipped", reason="missing input: " + ", ".join(missing))
        else:
            done = self.runner([sys.executable, *command], cwd=cwd, capture_output=True, text=True)
            (log / f"{name}.out").write_text(done.stdout or "", encoding="utf-8")
            (log / f"{name}.err").write_text(done.stderr or "", encoding="utf-8")
            entry["exit_code"] = done.returncode
            entry["state"] = ("ok" if done.returncode == 0 else
                              "partial" if done.returncode in partial_codes else "failed")
            entry["stdout"] = (done.stdout or "").strip()[-2000:]
            # A writer may exit zero after a per-row Firestore rejection. Only count
            # expected saved/frozen/skipped results as successful, never silently
            # report a rejected write as a successful production stage.
            if entry["state"] == "ok" and storage_report is not None:
                report_path, accepted = storage_report
                try:
                    report = json.loads(Path(report_path).read_text(encoding="utf-8"))
                    rows = report["rows"]
                    if not isinstance(rows, list) or report.get("failure"):
                        raise ValueError("invalid report")
                    failures = sum(not isinstance(row, dict) or row.get("reason") not in accepted
                                   for row in rows)
                    if failures:
                        entry.update(state="failed", reason="storage_rows_rejected", failed_rows=failures)
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    entry.update(state="failed", reason="storage_report_missing_or_invalid")
        entry["finished_at"] = now()
        self.status["stages"].append(entry)
        self.save()
        return entry

    def finish(self):
        states = [s["state"] for s in self.status["stages"]]
        self.status["result"] = ("failed" if "failed" in states or "skipped" in states else
                                 "awaiting_approval" if "awaiting_approval" in states else
                                 "partial" if "partial" in states else "ok")
        self.status["finished_at"] = now()
        self.save()
        return 0 if self.status["result"] != "failed" else 1


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def review_draft(report, normalized_dir, out):
    """List scored races awaiting approval. Approval-only fields stay null; nothing is inferred."""
    finals = read_csv(report / "final_races.csv")
    normalized = {(r["race_date"], r["venue_code"], r["race_number"], r["capture_id"], r["model_id"]): r
                  for r in read_csv(report / "normalized.csv")}
    sources = {}
    for path in sorted(Path(normalized_dir).rglob("pre_race_snapshot.json")):
        for row in json.loads(path.read_bytes()):
            sources.setdefault(row["capture_id"], row["source_sha256"])
    races = []
    for row in finals:
        if row["group"] != "all_final" or row["status"] != "scored":
            continue
        norm = normalized.get((row["race_date"], row["venue_code"], row["race_number"],
                               row["capture_id"], row["model_id"]), {})
        races.append({**{k: row[k] for k in ("race_date", "venue_code", "capture_id", "model_id",
                                             "model_version", "scheduled_start_at", "cutoff", "score")},
                      "race_number": int(row["race_number"]),
                      "adopted_models": json.loads(row["adopted_models"] or "[]"),
                      "score_100_display": norm.get("normalized_display"),
                      # Proposed by the provisional rank policy; the approver confirms it.
                      "rank_proposed": rank_of(norm.get("normalized_exact")),
                      "rank_policy": RANK_POLICY["version"],
                      "source_sha256": sources.get(row["capture_id"]),
                      **{name: None for name in APPROVAL_ONLY}})
    # Unscored and excluded races are listed too: they go to the admin-only internal document.
    unscored = []
    if (report / "audit.csv").exists():
        seen = set()
        for row in read_csv(report / "audit.csv"):
            key = (row.get("race_date"), row.get("venue_code"), row.get("race_number"))
            if row.get("group") != "all_final" or row.get("status") == "scored" or key in seen:
                continue
            seen.add(key)
            unscored.append({**{k: row.get(k) for k in ("race_date", "venue_code", "capture_id", "model_id",
                                                        "scheduled_start_at", "cutoff", "status", "reason")},
                             "race_number": int(row["race_number"])})
    draft = {"approval_state": "unapproved_draft", "source_mode": "strict", "unscored": unscored,
             "final_sha256": digest(report / "final_races.csv"),
             "normalized_sha256": digest(report / "normalized.csv"),
             "approved_models": None, "races": races,
             "note": "Approval-only fields must be filled by the approver. This draft is not an approval."}
    out.mkdir(parents=True, exist_ok=True)
    (out / "review-draft.json").write_text(json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return len(races)


def prerace(args, runner=subprocess.run):
    run = Run(args.out, "prerace", runner)
    norm, scores = args.out / "normalized", args.out / "scores"
    # collection.replay exits 1 when some races failed or had issues; the rest stays usable.
    run.stage("normalize", ["-m", "collection.replay", "--raw-dir", str(args.raw_dir), "--out", str(norm)],
              partial_codes=(1,), needs=[args.raw_dir])
    scores.mkdir(exist_ok=True)
    frozen = scores / "frozen.jsonl"
    # Annotations (meeting, race type, ジカ競り). Approved 2026-12-07: extracted automatically from the
    # pre-race racecard (daily_ops.annotate); ジカ競り only from explicit wording, otherwise unconfirmed
    # and held until an administrator confirms it (--annotation-overrides). Files given explicitly win.
    notes = args.out / "annotations"
    command = ["-m", "daily_ops.annotate", "--raw-dir", str(args.raw_dir), "--normalized", str(norm),
               "--out", str(notes)]
    if getattr(args, "annotation_overrides", None):
        command += ["--overrides", str(args.annotation_overrides)]
    run.stage("annotate", command, needs=[norm])
    notes.mkdir(exist_ok=True)
    options, supplied = [], {}
    for group in ("s", "a12", "challenge"):
        given = getattr(args, f"{group}_annotations", None)
        path = given or notes / f"{group}.json"
        if not given and not path.exists():
            path.write_text("{}\n", encoding="utf-8")
        supplied[group] = "file" if given else "auto"
        options += [f"--{group}-annotations", str(path)]
    unconfirmed = notes / "unconfirmed.json"
    run.status["annotations_unconfirmed"] = (len(json.loads(unconfirmed.read_text(encoding="utf-8")))
                                             if unconfirmed.exists() else None)
    run.status["annotations_supplied"] = supplied
    bank_dir = getattr(args, "v30_bank_dir", None)
    if bank_dir and bank_dir.is_dir():
        options += ["--v30-bank-dir", str(bank_dir)]
        run.status["v30_bank_versions"] = len(list(bank_dir.glob("*.json")))
    entry = run.stage("freeze", ["-m", "scoring.seven.replay", "freeze", "--archive", str(norm),
                                 *options, "--out", str(frozen)], needs=[norm])
    if entry["state"] == "ok":
        (scores / "frozen.sha256").write_text(entry["stdout"].splitlines()[-1] + "\n")
    empty = scores / "no-outcome"
    empty.mkdir(exist_ok=True)
    sha = (scores / "frozen.sha256").read_text().strip() if (scores / "frozen.sha256").exists() else ""
    run.stage("score", ["-m", "scoring.seven.replay", "evaluate", "--frozen", str(frozen), "--sha256", sha,
                        "--outcome", str(empty), "--out", str(scores / "report")],
              needs=[scores / "frozen.sha256"])
    entry = {"stage": "review_draft", "started_at": now()}
    try:
        entry.update(state="ok", races=review_draft(scores / "report", norm, args.out / "review"))
    except (OSError, KeyError, ValueError) as error:
        entry.update(state="skipped" if isinstance(error, FileNotFoundError) else "failed", reason=str(error))
    entry["finished_at"] = now()
    run.status["stages"].append(entry)
    return run.finish()


def internal(args, runner=subprocess.run):
    """Store every race of the draft in the admin-only internal document (Emulator or dry run)."""
    run = Run(args.out, "internal", runner)
    draft = args.draft
    if getattr(args, "prerace", None) and getattr(args, "raw_dir", None):
        # Venue name, grade, period and capture time of every race (scored, rank-outside and unscored):
        # the draft leaves the approval-only fields empty, so they are added here from the capture.
        from daily_ops.approve import internal_scoring, race_facts, source_details
        facts = race_facts(args.prerace, args.raw_dir)
        analysis, missing = internal_scoring(args.prerace)
        details = source_details(args.prerace, args.raw_dir)
        data = json.loads(Path(args.draft).read_text(encoding="utf-8"))
        sources = []
        for race in data["races"] + data.get("unscored", []):
            key = (race["venue_code"], int(race["race_number"]), race.get("capture_id"))
            found = facts.get(key, {})
            for name in ("venue_name", "grade", "period", "captured_at"):
                race[name] = found.get(name)
            if race in data["races"]:
                # Engine evidence of a scored race (rank-outside included); never made up for others.
                race["internal_analysis"] = analysis.get((*key, race.get("model_id")))
            else:
                race["missing_items"] = missing.get(key, [])
            if key in details:
                sources.append({"venue_code": race["venue_code"], "race_number": int(race["race_number"]),
                                "capture_id": race["capture_id"], "scheduled_start_at": race["scheduled_start_at"],
                                **details[key]})
        args.out.mkdir(parents=True, exist_ok=True)
        draft = args.out / "internal-draft.json"
        draft.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        detail_file = args.out / "source-detail.json"
        detail_file.write_text(json.dumps({"races": sources}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    command = [str(REVIEW / "internal_store.py"), "--draft", str(draft),
               "--report", str(args.out / "internal-report.json")]
    if getattr(args, "production", False):
        command.append("--write-production")
    elif args.emulator:
        command.append("--write-emulator")
    name = "internal_production" if getattr(args, "production", False) else (
        "internal_emulator" if args.emulator else "internal_dry_run")
    expected = {"stored", "already_stored", "kept_earlier_capture"}
    run.stage(name, command, cwd=REVIEW, needs=[draft],
              storage_report=(args.out / "internal-report.json", expected)
              if getattr(args, "production", False) else None)
    if getattr(args, "prerace", None) and getattr(args, "raw_dir", None):
        # Administrator-only rider figures and line forecasts (kr_admin_v1/source_detail/days).
        detail_command = [str(REVIEW / "source_detail_store.py"), "--detail", str(detail_file),
                          "--report", str(args.out / "source-detail-report.json")]
        if getattr(args, "production", False):
            detail_command.append("--write-production")
        elif args.emulator:
            detail_command.append("--write-emulator")
        run.stage(name.replace("internal", "source_detail"), detail_command, cwd=REVIEW, needs=[detail_file],
                  storage_report=(args.out / "source-detail-report.json", expected)
                  if getattr(args, "production", False) else None)
    return run.finish()


def publish(args, runner=subprocess.run):
    run = Run(args.out, "publish", runner)
    export = args.out / "public-export.json"
    report = args.scores
    run.stage("adapt", [str(REVIEW / "seven_public_adapter.py"), "--final", str(report / "final_races.csv"),
                        "--normalized", str(report / "normalized.csv"), "--reviewed", str(args.reviewed),
                        "--snapshots", str(args.snapshots), "--out", str(export)],
              cwd=REVIEW, needs=[args.reviewed, report / "final_races.csv"])
    if export.exists():
        # The approver signs this exact file: approval.json carries its SHA-256.
        run.status["public_export_sha256"] = digest(export)
        run.save()
    if args.approval is None:
        run.status["stages"].append({"stage": "publish", "state": "awaiting_approval", "finished_at": now(),
                                     "reason": "approval ledger for public-export.json not supplied"})
        run.save()
        return run.finish()
    command = [str(REVIEW / "publish_official.py"), "--artifact", str(export), "--approval", str(args.approval),
               "--report", str(args.out / "publish-report.json")]
    if args.emulator:
        command.append("--write-emulator")
    run.stage("publish_dry_run" if not args.emulator else "publish_emulator", command, cwd=REVIEW,
              needs=[export, args.approval])
    return run.finish()


def auto(args, runner=subprocess.run):
    """Automatic approval (approved 2026-12-07): races passing every quality check are approved, the
    public projection is built, and the ledger signs it only when it holds exactly those races."""
    run = Run(args.out, "auto", runner)
    decided = args.out / "approval"
    command = ["-m", "daily_ops.approve", "--prerace", str(args.prerace), "--raw-dir", str(args.raw_dir),
               "--out", str(decided)]
    if args.now:
        command += ["--now", args.now]
    run.stage("auto_approve", command, needs=[args.prerace / "review" / "review-draft.json"])
    reviewed, report = decided / "approved-review.json", args.prerace / "scores" / "report"
    export = args.out / "public-export.json"
    run.stage("adapt", [str(REVIEW / "seven_public_adapter.py"), "--final", str(report / "final_races.csv"),
                        "--normalized", str(report / "normalized.csv"), "--reviewed", str(reviewed),
                        "--snapshots", str(args.prerace / "normalized"), "--out", str(export)],
              cwd=REVIEW, needs=[reviewed, report / "final_races.csv"])
    entry = {"stage": "sign", "started_at": now()}
    if export.exists():
        approval = json.loads(reviewed.read_text(encoding="utf-8"))
        ident = lambda r: (r["race_date"], r["venue_code"], int(r["race_number"]), r["capture_id"], r["model_id"])
        wanted = {ident(r) for r in approval["races"]}
        built = {ident(r) for r in json.loads(export.read_text(encoding="utf-8"))["records"]}
        if built == wanted:
            ledger = {"artifact_sha256": digest(export), "approved_models": approval["approved_models"],
                      "approved_by": approval["approved_by"], "approved_at": approval["approved_at"],
                      "races": len(built)}
            (args.out / "approval.json").write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n",
                                                    encoding="utf-8")
            entry.update(state="ok", races=len(built))
        else:
            entry.update(state="failed", reason="projection differs from the automatic approval",
                         missing=len(wanted - built), unexpected=len(built - wanted))
    else:
        entry.update(state="skipped", reason="no projection")
    entry["finished_at"] = now()
    run.status["stages"].append(entry)
    run.save()
    command = [str(REVIEW / "publish_official.py"), "--artifact", str(export), "--approval",
               str(args.out / "approval.json"), "--report", str(args.out / "publish-report.json")]
    if getattr(args, "production", False):
        command.append("--write-production")
    elif args.emulator:
        command.append("--write-emulator")
    name = "publish_production" if getattr(args, "production", False) else (
        "publish_emulator" if args.emulator else "publish_dry_run")
    expected = {"published", "already_published", "conflicting_existing_race",
                "internal_only_rank", "race_already_started"}
    run.stage(name, command, cwd=REVIEW, needs=[export, args.out / "approval.json"],
              storage_report=(args.out / "publish-report.json", expected)
              if getattr(args, "production", False) else None)
    return run.finish()


def settle(args, runner=subprocess.run):
    """Confirmed results and payouts of a day -> administrator-only results document (or dry run).
    Hit rate and return rate are computed on the site from the analysis and results documents."""
    run = Run(args.out, "settle", runner)
    norm, export = args.out / "normalized", args.out / "results-export.json"
    run.stage("normalize", ["-m", "collection.replay", "--raw-dir", str(args.raw_dir), "--out", str(norm)],
              partial_codes=(1,), needs=[args.raw_dir])
    run.stage("export", ["-m", "daily_ops.results_export", "--normalized", str(norm), "--out", str(export)],
              needs=[norm])
    if export.exists():
        command = [str(REVIEW / "publish_results.py"), "--artifact", str(export),
                   "--approved-sha256", digest(export)]
        if args.production:
            command.append("--write-production")
        run.stage("results_production" if args.production else "results_dry_run", command, cwd=REVIEW,
                  needs=[export])
    return run.finish()


def results(args, runner=subprocess.run):
    run = Run(args.out, "results", runner)
    norm = args.out / "normalized"
    run.stage("normalize", ["-m", "collection.replay", "--raw-dir", str(args.raw_dir), "--out", str(norm)],
              partial_codes=(1,), needs=[args.raw_dir])
    run.stage("evaluate", ["-m", "scoring.seven.replay", "evaluate", "--frozen", str(args.frozen),
                           "--sha256", args.sha256, "--outcome", str(norm), "--out", str(args.out / "statistics")],
              needs=[args.frozen, norm])
    return run.finish()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("prerace")
    p.add_argument("--raw-dir", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    for group in ("s", "a12", "challenge"):
        p.add_argument(f"--{group}-annotations", type=Path, help="Confirmed annotations for this day's captures")
    p.add_argument("--annotation-overrides", type=Path,
                   help="Administrator confirmations of auto-annotations, keyed by capture_id")
    p.add_argument("--v30-bank-dir", type=Path, help="Additional Ver.3.0 bank versions (monthly, from Firestore)")
    p = sub.add_parser("publish")
    for name in ("scores", "snapshots", "reviewed", "out"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--approval", type=Path, help="Approval ledger; without it the run stops after the projection")
    p.add_argument("--emulator", action="store_true", help="Write to the demo Emulator only")
    p = sub.add_parser("internal")
    p.add_argument("--draft", type=Path, required=True)
    p.add_argument("--prerace", type=Path, help="Prerace output: adds venue name, grade, period, capture time")
    p.add_argument("--raw-dir", type=Path, help="Collector output of the same run (with --prerace)")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--emulator", action="store_true", help="Write to the demo Emulator only")
    p.add_argument("--production", action="store_true", help="Write the administrator-only production document")
    p = sub.add_parser("auto")
    p.add_argument("--prerace", type=Path, required=True, help="Output folder of a prerace run")
    p.add_argument("--raw-dir", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--now", help="Decision time for replays of saved originals (ISO 8601)")
    p.add_argument("--emulator", action="store_true", help="Write to the demo Emulator only")
    p.add_argument("--production", action="store_true", help="Write the administrator-only production document")
    p = sub.add_parser("settle")
    p.add_argument("--raw-dir", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--production", action="store_true", help="Write the administrator-only production document")
    p = sub.add_parser("results")
    p.add_argument("--raw-dir", type=Path, required=True)
    p.add_argument("--frozen", type=Path, required=True)
    p.add_argument("--sha256", required=True)
    p.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    for name, value in vars(args).items():  # stages run with other working directories
        if isinstance(value, Path):
            setattr(args, name, value.resolve())
    return {"prerace": prerace, "internal": internal, "publish": publish, "auto": auto,
            "settle": settle, "results": results}[args.action](args)


if __name__ == "__main__":
    raise SystemExit(main())
