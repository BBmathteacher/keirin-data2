"""Run records for the administrator dashboard (daily_ops.operations)."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from daily_ops import operations


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def args(root, **extra):
    base = dict(raw_dir=root / "raw", out_dir=root / "out", bank_dir=root / "banks", label="morning", mode="prerace",
                target_date="2026-12-10", slot="day", venue="", trigger="schedule", production=True,
                schedule_enabled=False, run_id="42", run_attempt="1", started_at="2026-12-09T22:20:00Z",
                bank_fetch="ok", job_status="success", bank_log=None, scheduled_for="2026-12-10T06:37:00+09:00")
    return argparse.Namespace(**(base | extra))


CLOCK = lambda: datetime(2026, 12, 9, 22, 50, tzinfo=timezone.utc)


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        write(self.root / "raw" / "collection_status.json", {
            "venues": 3, "races": 20, "detail_saved": 18, "detail_failed": 1, "list_failed": 1,
            "skipped_started": 0, "requests": 25, "result": "partial",
            "started_at": "2026-12-09T22:21:00+00:00", "finished_at": "2026-12-09T22:23:30+00:00"})
        write(self.root / "out" / "prerace" / "status.json", {"started_at": "2026-12-09T22:24:00Z", "stages": [
            {"stage": "normalize", "state": "ok", "exit_code": 0,
             "started_at": "2026-12-09T22:24:00Z", "finished_at": "2026-12-09T22:24:10Z", "stdout": "secret page text"},
            {"stage": "score", "state": "failed", "exit_code": 2,
             "started_at": "2026-12-09T22:24:10Z", "finished_at": "2026-12-09T22:25:00Z"}]})
        write(self.root / "out" / "internal" / "status.json", {"started_at": "2026-12-09T22:26:00Z", "stages": [
            {"stage": "internal_production", "state": "ok", "exit_code": 0,
             "started_at": "2026-12-09T22:26:00Z", "finished_at": "2026-12-09T22:26:02Z"}]})
        write(self.root / "out" / "prerace" / "review" / "review-draft.json", {
            "races": [{"rank_proposed": "A"}, {"rank_proposed": "ランク外"}, {"rank_proposed": "ランク外"}],
            "unscored": [{"status": "unscored", "reason": "race_type_unknown"}]})
        write(self.root / "out" / "auto" / "approval" / "approval-history.json",
              {"counts": {"approved": 1, "internal_only": 2, "rejected": 0}})
        report = self.root / "out" / "prerace" / "scores" / "report"
        report.mkdir(parents=True, exist_ok=True)
        audit = lambda v: json.dumps({"bank": {"points": 1, "inputs": {"version": v}}})
        with (report / "candidates.csv").open("w", encoding="utf-8") as f:
            f.write("item_audit\n" + "\n".join('"' + audit(v).replace('"', '""') + '"' for v in ("2026-12-men", "2026-12-men", None)) + "\n")
        write(self.root / "banks" / "2026-12.json", {})

    def tearDown(self):
        self.tmp.cleanup()

    def test_measured_counts_times_and_versions(self):
        run = operations.build(args(self.root), CLOCK)
        self.assertEqual(run["collection"], {"venues": 3, "target_races": 20, "saved": 18, "failed": 2,
                                             "skipped_started": 0, "requests": 25, "success_rate": 0.9,
                                             "result": "partial"})
        self.assertEqual(run["scoring"]["scored"], 3)
        self.assertEqual(run["scoring"]["unscored"], 1)
        self.assertEqual(run["scoring"]["ranks"], {"SS": 0, "S": 0, "A": 1, "B": 0, "ランク外": 2})
        self.assertEqual(run["scoring"]["unscored_reasons"], {"race_type_unknown": 1})
        self.assertEqual(run["scoring"]["approval"], {"approved": 1, "internal_only": 2, "rejected": 0})
        self.assertEqual([s["stage"] for s in run["stages"]],
                         ["collect", "prerace/normalize", "prerace/score", "internal/internal_production"])
        self.assertEqual([s["seconds"] for s in run["stages"]], [150.0, 10.0, 50.0, 2.0])
        self.assertEqual(run["seconds"], 1800.0)
        self.assertEqual(run["result"], "failed")
        self.assertEqual(run["errors"], [
            {"stage": "collect", "state": "partial", "exit_code": None, "kind": "stage_partial"},
            {"stage": "prerace/score", "state": "failed", "exit_code": 2, "kind": "stage_failed"}])
        self.assertEqual(run["firebase"], {"status": "connected", "bank_versions_read": "ok",
                                           "writes": {"internal_production": "ok"}})
        self.assertEqual(run["versions"], {"scoring": "3.0", "bank_used": {"2026-12-men": 2, "unavailable": 1},
                                           "bank_available": ["2026-12"]})
        self.assertIs(run["schedule_enabled"], False)
        self.assertEqual(run["run_id"], "42-1")
        # Counts and states only: no stage output text reaches the record.
        self.assertNotIn("secret page text", json.dumps(run, ensure_ascii=False))

    def test_missing_files_are_recorded_as_missing_not_invented(self):
        empty = Path(self.tmp.name) / "empty"
        run = operations.build(args(empty, bank_fetch="unavailable", job_status="failure", production=True), CLOCK)
        self.assertIsNone(run["collection"])
        self.assertIsNone(run["scoring"])
        self.assertEqual(run["stages"], [])
        self.assertEqual(run["result"], "failed")
        self.assertEqual(run["firebase"]["status"], "failed")
        self.assertEqual([e["kind"] for e in run["errors"]], ["firestore_read", "workflow_failure"])
        self.assertIsNone(run["versions"]["bank_used"])

    def test_dry_run_and_results_mode(self):
        write(self.root / "out" / "settle" / "results-export.json",
              {"races": [{"status": "final"}, {"status": "final"}, {"status": "cancelled"}]})
        run = operations.build(args(self.root, mode="results", label="night", production=False), CLOCK)
        self.assertEqual(run["results"], {"races": 3, "final": 2, "cancelled": 1})
        self.assertIsNone(run["scoring"])
        self.assertEqual(run["firebase"]["status"], "not_attempted")

    def test_saved_and_duplicate_skips_come_from_the_store_reports(self):
        write(self.root / "out" / "internal" / "internal-report.json", {"rows": [
            {"reason": "saved"}, {"reason": "saved"}, {"reason": "already_saved"}, {"reason": "conflicting_existing_row"}]})
        write(self.root / "out" / "auto" / "publish-report.json", {"rows": [{"reason": "saved"}]})
        (self.root / "out" / "settle" / "logs").mkdir(parents=True)
        (self.root / "out" / "settle" / "logs" / "results_production.out").write_text(
            json.dumps({"rows": [{"reason": "already_saved"}, {"reason": "saved"}]}))
        run = operations.build(args(self.root), CLOCK)
        self.assertEqual(run["storage"], {
            "approved": {"saved": 1, "skipped_duplicate": 0, "planned": 0, "other": 0},
            "internal": {"saved": 2, "skipped_duplicate": 1, "planned": 0, "other": 1},
            "results": {"saved": 1, "skipped_duplicate": 1, "planned": 0, "other": 0}})
        self.assertEqual((run["scheduled_for"], run["actions_run"]), ("2026-12-10T06:37:00+09:00", "42"))
        self.assertEqual(run["schedule_variable"], "KR_DAILY_SCHEDULE_ENABLED")

    def test_actual_writer_outcomes_are_counted_as_saved_or_frozen(self):
        write(self.root / "out" / "internal" / "internal-report.json", {"rows": [
            {"reason": "stored"}, {"reason": "already_stored"}, {"reason": "kept_earlier_capture"},
            {"reason": "commit_rejected"}]})
        write(self.root / "out" / "internal" / "source-detail-report.json", {"rows": [
            {"reason": "stored"}, {"reason": "kept_earlier_capture"}]})
        write(self.root / "out" / "auto" / "publish-report.json", {"rows": [
            {"reason": "published"}, {"reason": "already_published"}, {"reason": "conflicting_existing_race"}]})
        self.assertEqual(operations.storage(self.root / "out"), {
            "approved": {"saved": 1, "skipped_duplicate": 2, "planned": 0, "other": 0},
            "internal": {"saved": 1, "skipped_duplicate": 2, "planned": 0, "other": 1},
            "source_detail": {"saved": 1, "skipped_duplicate": 1, "planned": 0, "other": 0}})

    def test_monthly_and_backfill_runs_are_recorded_from_their_outcome_lines(self):
        log = self.root / "bank-ops.jsonl"
        log.write_text("\n".join(json.dumps(x) for x in [
            {"day": "2026-12-09", "outcome": "saved"}, {"day": "2026-12-10", "outcome": "skipped_stored"},
            {"day": "2026-12-11", "outcome": "failed"}]))
        empty = self.root / "none"
        run = operations.build(args(empty, mode="bank_backfill", label="backfill", bank_log=log, scheduled_for=""), CLOCK)
        self.assertEqual(run["bank"], {"days": 3, "saved": 1, "skipped_duplicate": 1, "planned": 0, "failed": 1, "build": None})
        self.assertEqual((run["result"], run["firebase"]["status"]), ("failed", "failed"))
        self.assertEqual(run["schedule_variable"], "KR_V30_BANK_MONTHLY_ENABLED")
        self.assertIsNone(run["scheduled_for"])
        log.write_text(json.dumps({"build": "insufficient_coverage", "month": "2027-01", "stored": None}))
        run = operations.build(args(empty, mode="bank_build", label="monthly", bank_log=log), CLOCK)
        self.assertEqual(run["bank"]["build"], {"build": "insufficient_coverage", "month": "2027-01", "stored": None})
        self.assertEqual(run["result"], "ok")  # the latest stored version stays in use; nothing failed
        self.assertIsNone(run["collection"])


class FakeStore:
    def __init__(self, payload=None, conflicts=0):
        self.doc = {"payload": payload, "updateTime": "t0"} if payload is not None else None
        self.conflicts, self.writes = conflicts, 0

    def read(self, path):
        assert path == operations.PATH
        return self.doc

    def write(self, path, payload, prior):
        if self.conflicts:
            self.conflicts -= 1
            raise RuntimeError("write failed: 400")
        assert prior == self.doc
        self.writes += 1
        self.doc = {"payload": payload, "updateTime": "t" + str(self.writes)}


class Put(unittest.TestCase):
    def test_runs_are_added_once_newest_first_and_kept_bounded(self):
        store = FakeStore()
        self.assertEqual(operations.put(store, {"run_id": "1-1", "started_at": "2026-12-09T00:00:00Z"}, "n"), "saved")
        self.assertEqual(operations.put(store, {"run_id": "2-1", "started_at": "2026-12-10T00:00:00Z"}, "n"), "saved")
        self.assertEqual(operations.put(store, {"run_id": "1-1", "started_at": "changed"}, "n"), "unchanged")
        self.assertEqual([r["run_id"] for r in store.doc["payload"]["runs"]], ["2-1", "1-1"])
        self.assertEqual(store.doc["payload"]["runs"][1]["started_at"], "2026-12-09T00:00:00Z")
        for i in range(3, 130):
            operations.put(store, {"run_id": f"{i}-1", "started_at": f"2027-01-01T00:{i // 60:02d}:{i % 60:02d}Z"}, "n")
        self.assertEqual(len(store.doc["payload"]["runs"]), operations.KEEP)

    def test_conflict_is_retried_and_another_schema_is_not_overwritten(self):
        store = FakeStore(conflicts=1)
        self.assertEqual(operations.put(store, {"run_id": "1-1", "started_at": "x"}, "n"), "saved")
        other = FakeStore({"stages": {}})
        with self.assertRaises(ValueError):
            operations.put(other, {"run_id": "1-1", "started_at": "x"}, "n")
        self.assertEqual(other.writes, 0)


class Workflow(unittest.TestCase):
    def test_bank_workflow_records_monthly_and_backfill_runs(self):
        text = (Path(__file__).parent / ".github" / "workflows" / "kr-v30-bank-monthly.yml").read_text(encoding="utf-8")
        step = text.split("- name: Record the run for the administrator dashboard")[1].split("- name:")[0]
        self.assertIn("inputs.mode != 'verify'", step)
        self.assertIn("python -m daily_ops.operations put", step)
        self.assertIn("SCHEDULE_ENABLED: ${{ vars.KR_V30_BANK_MONTHLY_ENABLED == 'true' }}", step)
        self.assertNotIn("KR_BANK_MONTHLY_ENABLED", text.replace("KR_V30_BANK_MONTHLY_ENABLED", ""))
        self.assertIn("bank-ops.jsonl operations-run.json", text.split("Remove source data from the runner")[1])

    def test_run_record_step_is_production_only_and_counts_only(self):
        text = (Path(__file__).parent / ".github" / "workflows" / "kr-daily-ops.yml").read_text(encoding="utf-8")
        step = text.split("- name: Record the run for the administrator dashboard")[1].split("- name:")[0]
        self.assertIn("if: always()", step)
        self.assertIn('if [ "$PRODUCTION" = true ]; then python -m daily_ops.operations put', step)
        self.assertIn("SCHEDULE_ENABLED: ${{ vars.KR_DAILY_SCHEDULE_ENABLED == 'true' }}", step)
        self.assertIn("operations-run.json", text.split("- name: Remove source data from the runner")[1])


if __name__ == "__main__":
    unittest.main()
