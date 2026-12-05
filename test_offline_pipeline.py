from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

from backtest.engine import digest, encode
from collection.replay import raw_tables, structured
from operations.offline_pipeline import STAGES, TASKS, execute, read_json
from test_backtest_engine import prediction
from test_collection_replay import CARD, RESULT, entry


def saved_archive(root, source, captured):
    detail = root / "detail_raw"
    detail.mkdir(parents=True)
    item = entry() | {"fetched_at": captured}
    (detail / "manifest.json").write_bytes(encode([item]))
    (detail / (item["race_id"] + ".html")).write_text(source, encoding="utf-8")
    return item


class OfflinePipelineTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.pre = self.root / "before"
        self.results = self.root / "after"
        self.item = saved_archive(self.pre, CARD, "2026-12-03T12:00:00+09:00")
        saved_archive(self.results, CARD + RESULT, "2026-12-03T14:00:00+09:00")
        self.output = self.root / "runs"

    def test_all_stages_pair_verified_research_and_hold_formal_models(self):
        page = BeautifulSoup(CARD, "html.parser")
        data, _ = structured(self.item, ("2026-12-03", "01", "01"), CARD.encode(), page, raw_tables(page))
        rows = data["pre_race_snapshot"]
        evidence = self.root / "predictions.json"
        payload = encode([prediction(rows[0], cutoff="2026-12-03T12:04:00+09:00") |
                          {"created_at": "2026-12-03T12:05:00+09:00", "snapshot_sha256": digest(encode(rows))}])
        evidence.write_bytes(payload)
        markers = execute(self.output, "paired", sources=[self.pre, self.results],
                          predictions=evidence, prediction_sha=digest(payload))
        self.assertEqual([mark["stage"] for mark in markers], list(STAGES))
        for mark in markers:
            self.assertEqual(mark["run_id"], "paired")
            self.assertGreaterEqual(mark["finished_at"], mark["started_at"])
            self.assertGreaterEqual(mark["elapsed_seconds"], 0)
        run = self.output / "paired"
        management = read_json(run / "display/management.json")
        self.assertEqual(management["inventory"]["counts"]["pre_race_riders"], 2)
        self.assertEqual(management["inventory"]["counts"]["result_riders"], 2)
        self.assertEqual(management["reconciliation"]["paired_riders"], 2)
        self.assertEqual(management["reconciliation"]["evaluated_research_predictions"], 1)
        self.assertEqual(len(management["scoring"]["models"]), 8)
        self.assertTrue(all(row["status"] == "held" for row in management["scoring"]["models"]))
        self.assertFalse(read_json(run / "display/latest.json")["final_score_allowed"])
        results = read_json(run / "reconcile/research-evaluation/report.json")
        self.assertEqual(results["summary"]["selected_hit_count"], 1)

    def test_failure_then_resume_does_not_repeat_completed_stages(self):
        def break_validate(run, target, config):
            (target / "partial.json").write_text("partial", encoding="utf-8")
            raise RuntimeError("synthetic storage interruption")

        with patch.dict(TASKS, validate=break_validate):
            with self.assertRaisesRegex(RuntimeError, "synthetic storage interruption"):
                execute(self.output, "resume", sources=[self.pre])
        run = self.output / "resume"
        before = {stage: (run / stage / "complete.json").read_bytes() for stage in ("collect", "normalize")}
        self.assertFalse((run / "validate").exists())
        execute(self.output, "resume", stage="validate")
        execute(self.output, "resume")
        for stage, marker in before.items():
            self.assertEqual((run / stage / "complete.json").read_bytes(), marker)
        journal = (run / "events.jsonl").read_text(encoding="utf-8")
        self.assertEqual(journal.count('"stage":"collect"'), 2)
        self.assertIn('"status":"failed"', journal)
        self.assertIn("synthetic storage interruption", journal)
        self.assertEqual(journal.count('"stage":"validate"'), 4)
        execute(self.output, "resume")
        self.assertEqual((run / "events.jsonl").read_text(encoding="utf-8"), journal)

    def test_stage_dependencies_and_tampered_completion_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "requires completed stage collect"):
            execute(self.output, "guard", sources=[self.pre], stage="normalize")
        execute(self.output, "guard", stage="collect")
        run = self.output / "guard"
        copied = next((run / "collect").rglob("manifest.json"))
        copied.write_text("[]", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "stage integrity check failed"):
            execute(self.output, "guard", stage="normalize")

    def test_missing_input_is_reported_and_blocked_scores_do_not_stop_other_stages(self):
        missing = entry(2) | {"status": "error"}
        manifest = self.pre / "detail_raw/manifest.json"
        manifest.write_bytes(encode([self.item, missing]))
        markers = execute(self.output, "partial", sources=[self.pre])
        self.assertEqual(markers[1]["counts"]["archives_with_issues"], 1)
        self.assertEqual(markers[2]["counts"]["acquisition_failures"], 1)
        self.assertEqual(markers[4]["counts"]["formal_models_held"], 8)
        self.assertEqual(markers[-1]["stage"], "display")
