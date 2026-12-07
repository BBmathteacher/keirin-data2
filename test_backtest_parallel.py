import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backtest.engine import digest, encode, evaluate
from backtest.parallel import report
from test_backtest_engine import outcome, prediction, rider


class ParallelBacktestTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.pre, self.result = self.root / "pre", self.root / "result"
        self.pre.mkdir()
        self.result.mkdir()

    def write(self, root, kind, rows):
        path = root / "2026-12-03/01/01" / (kind + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encode(rows))

    def test_pair_with_proven_research_predictions_preserves_zero_and_missing(self):
        rows = [rider(1, win=0), rider(2)]
        rows[1]["features"]["H"] = {"value": None, "status": "not_published"}
        self.write(self.pre, "pre_race_snapshot", rows)
        self.write(self.result, "official_result", [outcome(rows[0]), outcome(rows[1], 2)])
        extra = dict(created_at="2026-12-03T11:35:00+09:00", snapshot_sha256=digest(encode(rows)))
        predicts = [prediction(rows[0]) | extra, prediction(rows[1], score=None) | extra,
                    prediction(rows[0], model_id="formal") | extra | {"model_kind": "formal"}]
        dest = self.root / "out"
        stats = report([self.pre, self.result], dest, predicts)
        self.assertEqual(stats["counts"]["matched_riders"], 2)
        self.assertEqual(stats["eligible_research_predictions"], 1)
        self.assertEqual(stats["prediction_exclusions"], {"missing_score": 1, "research_predictions_only": 1})
        paired = json.loads((dest / "paired_snapshots.json").read_bytes())
        self.assertEqual(paired[0]["features"]["win"], {"value": 0, "status": "ok"})
        self.assertIsNone(paired[1]["features"]["H"]["value"])
        converted = dest / "backtest-input"
        frozen = (converted / "frozen.json").read_bytes()
        result = evaluate(frozen, json.loads((converted / "official_results.json").read_bytes()),
                          (converted / "frozen.sha256").read_text().strip())
        self.assertEqual(result["summary"]["selected_hit_count"], 1)
        with (dest / "races.csv").open(encoding="utf-8-sig", newline="") as handle:
            row, = csv.DictReader(handle)
        self.assertEqual((row["venue_code"], row["status"]), ("01", "matched"))

    def test_prediction_missing_time_after_start_or_wrong_input_never_exports(self):
        a = rider(1)
        self.write(self.pre, "pre_race_snapshot", [a])
        self.write(self.result, "official_result", [outcome(a)])
        evidence = {"created_at": "2026-12-03T11:35:00+09:00", "snapshot_sha256": digest(encode([a]))}
        predictions = [
            prediction(a, version="1") | evidence | {"created_at": None},
            prediction(a, version="2") | evidence | {"created_at": a["scheduled_start_at"]},
            prediction(a, version="3") | evidence | {"snapshot_sha256": "3" * 64},
            prediction(a, model_id="challenge_a_v22") | evidence,
        ]
        dest = self.root / "out"
        data = report([self.pre, self.result], dest, predictions)
        self.assertEqual(data["eligible_research_predictions"], 0)
        self.assertEqual(data["prediction_exclusions"], {
            "prediction_time_unverified": 1, "prediction_created_outside_pre_race_window": 1,
            "prediction_snapshot_digest_mismatch": 1, "blocked_model": 1,
        })
        self.assertTrue((dest / "paired_snapshots.json").is_file())
        self.assertFalse((dest / "backtest-input").exists())

    def test_missing_and_time_unknown_are_different(self):
        a = rider(1)
        self.write(self.pre, "observed_racecard", [a | {
            "record_type": "observed_racecard", "captured_at": None,
        }])
        self.write(self.result, "official_result", [outcome(a)])
        dest = self.root / "out"
        stats = report([self.pre, self.result], dest)
        self.assertEqual(stats["counts"]["time_unknown"], 1)
        self.assertEqual(stats["counts"]["unknown_time_riders"], 1)
        self.assertFalse((dest / "paired_snapshots.json").exists())

    def test_explicit_correction_is_ambiguous_and_repeated_identical_archive_is_counted(self):
        a = rider(1)
        self.write(self.pre, "pre_race_snapshot", [a])
        published = outcome(a)
        self.write(self.result, "official_result", [published])
        dest = self.root / "out"
        stats = report([self.pre, self.result, self.result], dest)
        self.assertEqual(stats["counts"]["matched"], 1)
        self.assertEqual(stats["counts"]["duplicate_records"], 1)
        corrected = self.root / "corrected"
        self.write(corrected, "official_result", [outcome(a, 2, capture_id="1" * 64)])
        dest = self.root / "another"
        stats = report([self.pre, self.result, corrected], dest)
        self.assertEqual(stats["counts"]["mismatch"], 1)
        row, = json.loads((dest / "report.json").read_bytes())["races"]
        self.assertEqual(row["reason"], "multiple_result_captures_review_required")

    def test_duplicate_car_and_wrong_path_key_are_mismatches(self):
        a = rider(1)
        self.write(self.pre, "pre_race_snapshot", [a, a])
        self.write(self.result, "official_result", [outcome(a) | {"venue_code": "02"}])
        result = report([self.pre, self.result], self.root / "out")
        self.assertEqual(result["counts"]["mismatch"], 1)
        self.assertEqual(result["counts"]["matched_riders"], 0)

    def test_failed_acquisition_and_expected_race_without_documents_are_retained(self):
        (self.pre / "races.jsonl").write_text(
            '{"race_id":"0120261203010001","error":"archived acquisition failed"}\n', encoding="utf-8")
        expected = [{"race_date": "2026-12-03", "venue_code": "01", "race_number": 2}]
        dest = self.root / "out"
        result = report([self.pre], dest, expected=expected)
        self.assertEqual(result["counts"]["missing"], 2)
        self.assertEqual(result["counts"]["acquisition_failures"], 1)
        reasons = {row["reason"] for row in json.loads((dest / "report.json").read_bytes())["races"]}
        self.assertEqual(reasons, {"archive_acquisition_failed", "both_captures_missing"})

    def test_wrong_car_and_result_before_start_are_not_paired(self):
        a, b = rider(1), rider(2)
        self.write(self.pre, "pre_race_snapshot", [a])
        self.write(self.result, "official_result", [outcome(b)])
        stats = report([self.pre, self.result], self.root / "out")
        self.assertEqual((stats["counts"]["mismatched_riders"], stats["counts"]["missing_result_riders"]), (1, 1))
        self.write(self.result, "official_result", [outcome(a, captured_at="2026-12-03T11:40:00+09:00")])
        stats = report([self.pre, self.result], self.root / "wrong-time")
        self.assertEqual(stats["counts"]["mismatch"], 1)
        self.assertEqual(stats["counts"]["matched_riders"], 0)
