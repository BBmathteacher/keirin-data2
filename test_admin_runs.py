import json
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from admin_runs import Conflict, Runs
from serve_analytics import create_server


class AdminRunsTest(unittest.TestCase):
    def setUp(self):
        storage = TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.directory = storage.name
        self.calls = []

    def execute(self, stage, output, earlier, target, run_id, *, lock_fd):
        self.calls.append((stage, tuple(earlier), target))
        return {"collect": 5, "analyze": 30, "publish": 1}[stage]

    def finish(self, runs):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            history = runs.history()
            if not history["busy"]:
                return history["runs"][0]
            sleep(.01)
        self.fail("Run did not finish")

    def test_all_runs_in_sequence_and_history_survives_reopen(self):
        runs = Runs(self.directory, self.execute)
        run_id = runs.start("all", "2026-12-03")
        self.finish(runs)
        self.assertEqual(self.calls, [
            ("collect", (), "2026-12-03"), ("analyze", ("collect",), "2026-12-03"),
            ("publish", ("collect", "analyze"), "2026-12-03"),
        ])
        recorded = Runs(self.directory).history()["runs"][0]
        self.assertEqual(recorded["id"], run_id)
        self.assertEqual([event["count"] for event in recorded["events"]], [5, 30, 1])
        self.assertTrue(all(event["finished"] for event in recorded["events"]))

    def test_previous_stage_required_across_individual_operations(self):
        runs = Runs(self.directory, self.execute)
        run_id = runs.start("collect", "2026-12-03")
        self.finish(runs)
        with self.assertRaises(Conflict):
            runs.start("publish", run_id=run_id)
        runs.start("analyze", run_id=run_id)
        self.finish(runs)
        runs.start("publish", run_id=run_id)
        self.finish(runs)
        with self.assertRaises(Conflict):
            runs.start("publish", run_id=run_id)

    def test_failure_stops_batch_and_retry_preserves_attempt_history(self):
        def fail_once(stage, *args, **kwargs):
            if stage == "analyze" and len(self.calls) == 1:
                self.calls.append(("failed",))
                raise RuntimeError("sensitive")
            return self.execute(stage, *args, **kwargs)

        runs = Runs(self.directory, fail_once)
        run_id = runs.start("all", "2026-12-03")
        failed = self.finish(runs)["events"]
        self.assertEqual([event["status"] for event in failed], ["succeeded", "failed"])
        self.assertNotIn("sensitive", failed[-1]["error"])
        runs.start("retry", run_id=run_id)
        events = self.finish(runs)["events"]
        self.assertEqual([event["status"] for event in events], ["succeeded", "failed", "succeeded"])

    def test_lock_is_shared_by_runner_instances(self):
        release = Event()

        def wait_then_finish(*args, **kwargs):
            if not release.wait(5):
                raise TimeoutError
            return self.execute(*args, **kwargs)

        first = Runs(self.directory, wait_then_finish)
        second = Runs(self.directory, self.execute)
        first.start("collect")
        try:
            with self.assertRaises(Conflict):
                second.start("all")
        finally:
            release.set()
            self.finish(first)

    def test_recovery_marks_interruption_without_losing_history(self):
        runs = Runs(self.directory, self.execute)
        with sqlite3.connect(runs.root / "history.sqlite3") as db:
            db.execute("INSERT INTO runs VALUES('orphan','2026-12-03','time')")
            runs.begin(db, "orphan", "collect")
        event = runs.history()["runs"][0]["events"][0]
        self.assertEqual(event["status"], "failed")
        self.assertIn("中断", event["error"])

    def test_admin_endpoint_enforces_token_on_reads_and_writes(self):
        secret = "T" * 40
        runs = Runs(self.directory, self.execute)
        with create_server("127.0.0.1", 0, lambda: None, runs=runs, admin_token=secret) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            endpoint = f"http://127.0.0.1:{server.server_port}/api/admin/runs"
            try:
                for body in (None, b'{"action":"all"}'):
                    with self.assertRaises(HTTPError) as failed:
                        urlopen(Request(endpoint, data=body), timeout=3)
                    self.assertEqual(failed.exception.code, 401)
                    failed.exception.close()
                with urlopen(Request(endpoint, data=b'{"action":"all"}', headers={
                    "Authorization": f"Bearer {secret}", "Content-Type": "application/json"
                }), timeout=3) as response:
                    self.assertEqual(response.status, 202)
                    run_id = json.load(response)["run_id"]
                self.assertEqual(self.finish(runs)["id"], run_id)
            finally:
                server.shutdown()
                thread.join()
