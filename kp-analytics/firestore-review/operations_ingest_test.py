import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from operations_ingest import project
from operations_ingest import emulator_request, races, read_journal, save_local, store_emulator
from operations_metrics import estimate


def event(stage, status, start=0, **values):
    base = {"run_id": "local-test", "stage": stage, "status": status,
            "started_at": f"2026-12-04T01:{start:02}:00+00:00"}
    if status != "running":
        base["finished_at"] = f"2026-12-04T01:{start:02}:01+00:00"
    return base | values


class OpsTest(unittest.TestCase):
    def test_torn_tail_keeps_latest_observed_stages_and_retry(self):
        records = [event("collect", "success", counts={"manifest_entries": 2}),
                   event("validate", "failed", 1, error_type="TimeoutError", error="password=secret")]
        with tempfile.TemporaryDirectory() as temp:
            journal = Path(temp) / "events.jsonl"
            journal.write_text("".join(json.dumps(row) + "\n" for row in records) + '{"torn":')
            result = project(read_journal(journal))
        self.assertEqual(result["stages"]["collect"], {"status": "success", "processed": 2})
        self.assertEqual(result["stages"]["validate"]["status"], "failed")
        self.assertTrue(result["errors"][0]["retry"])
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn("results", result["stages"])

    def test_retry_succeeds_and_retains_history_without_retry_flag(self):
        failure = event("validate", "failed", 1, error_type="TimeoutError")
        success = event("validate", "success", 2, counts={"races": 5, "matched": 4})
        result = project([failure, success, success])
        self.assertEqual(result["stages"]["validate"],
                         {"status": "success", "processed": 5, "success": 4, "failed": 1})
        self.assertEqual(len(result["errors"]), 1)
        self.assertFalse(result["errors"][0]["retry"])
        with self.assertRaises(ValueError):
            project([success, success | {"counts": {"races": 1, "matched": 0}}])

    def test_blocked_and_quality_with_safe_telemetry(self):
        with tempfile.TemporaryDirectory() as temp:
            diagnostics = Path(temp) / "races.csv"
            diagnostics.write_text("race_date,venue_code,race_number,status,duplicate_records\n"
                                   "2026-12-04,59,1,missing,1\n", encoding="utf-8")
            report = project(
                [event("score", "success", counts={"scores_generated": 0, "formal_models_held": 8})],
                races(diagnostics),
                {"updated_at": "2026-12-04T01:10:00+00:00",
                 "stages": {"results": {"status": "success", "processed": 0, "success": 0, "secret": "x"}},
                 "unscored": ["2026-12-04/59/01"],
                 "storage": [{"area": "saved", "basis": "estimated", "bytes": 128, "growth_bytes": -5}]},
            )
        self.assertEqual(report["stages"]["score"], {"status": "blocked", "success": 0})
        self.assertEqual(report["stages"]["results"], {"status": "success", "processed": 0, "success": 0})
        self.assertEqual({row["kind"] for row in report["issues"]}, {"missing", "duplicate", "unscored"})
        self.assertEqual(report["storage"][0]["growth_bytes"], -5)

    def test_atomic_local_replace_preserves_old_state_on_failure_then_recovers(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "report.json"
            save_local(path, {"state": "before"})
            with patch("operations_ingest.os.replace", side_effect=OSError("injected")):
                with self.assertRaises(OSError):
                    save_local(path, {"state": "after"})
            self.assertEqual(json.loads(path.read_text()), {"state": "before"})
            self.assertEqual(list(path.parent.iterdir()), [path])
            save_local(path, {"state": "after"})
            self.assertEqual(json.loads(path.read_text()), {"state": "after"})

    def test_emulator_does_not_overwrite_on_conflict_or_stale_input(self):
        proposal = {"updated_at": "2026-12-04T01:01:00+00:00"}
        prior = {"updateTime": "revision", "fields": {
            "updated_at": {"stringValue": "2026-12-04T01:02:00+00:00"},
        }}
        with patch("operations_ingest.emulator_request", return_value=(200, prior)) as call:
            with self.assertRaises(ValueError):
                store_emulator(proposal)
            self.assertEqual(call.call_count, 1)
        with patch("operations_ingest.emulator_request", side_effect=[(404, {}), (409, {})]) as call:
            with self.assertRaises(RuntimeError):
                store_emulator(proposal)
            self.assertEqual(call.call_args.args[1]["writes"][0]["currentDocument"], {"exists": False})
        with patch.dict("operations_ingest.os.environ", {"FIRESTORE_EMULATOR_HOST": "example.org:8793"}):
            with self.assertRaises(ValueError):
                emulator_request("/anything")

    def test_price_scenario_arithmetic(self):
        usage = {"reads": 200_000, "writes": 100_000, "stored_bytes": 2**30, "egress_bytes": 2**31}
        rates = {"per_100k_reads": "0.06", "per_100k_writes": "0.18",
                 "per_gib_month": "0.18", "per_gib_egress": "0.12"}
        self.assertEqual(estimate(usage, rates)["total"], "0.720000")


if __name__ == "__main__":
    unittest.main()
