from pathlib import Path
from tempfile import TemporaryDirectory
import csv
import json
import subprocess
import sys
import unittest

from backtest.engine import KEY, digest, encode, evaluate, freeze, save_report
from test_formal_scoring import CUTOFF, rider


def prediction(row, version="1", **changes):
    return {name: row[name] for name in KEY} | {
        "model_id": "synthetic_research", "model_version": version, "model_kind": "research",
        "model_config_sha256": "d" * 64, "capture_id": row["capture_id"], "cutoff": CUTOFF,
        "score": 0, "selected": True,
    } | changes


def outcome(row, place=1, **changes):
    return {name: row[name] for name in KEY} | {
        "schema_version": "1", "record_type": "official_result", "place": place,
        "place_status": "placed", "capture_id": "e" * 64, "source_sha256": "f" * 64,
        "captured_at": "2026-12-03T13:00:00+09:00", "source_url": row["source_url"],
    } | changes


def lock_bytes(rows, scores, start="2026-12-03", end="2026-12-03"):
    return encode(freeze(rows, scores, start, end))


class BacktestTest(unittest.TestCase):
    def test_independent_counts_rates_and_model_partition(self):
        riders = [rider(i) for i in range(1, 7)]
        scores = [prediction(row) for row in riders[:4]] + [
            prediction(riders[4], score=None), prediction(riders[5], capture_id="c" * 64),
        ]
        # Keep one capture per model/race. The missing-snapshot score uses its own version.
        scores[-1]["model_version"] = "2"
        scores.append(prediction(riders[0], version="2", capture_id="c" * 64))
        scores.append(prediction(riders[1], version="3", selected=False))
        before = lock_bytes(riders, scores)
        actual = [outcome(riders[0]), outcome(riders[1], place=2),
                  outcome(riders[2], place=3), outcome(riders[2], place=3, capture_id="1" * 64)]
        report = evaluate(before, actual, digest(before))
        first, second, third = report["models"]
        # Hand counts: one hit, one miss, one duplicate outcome, one absent outcome, one missing score.
        self.assertEqual(first["target_count"], 4)
        self.assertEqual(first["excluded_count"], 1)
        self.assertEqual(first["missing_count"], 2)
        self.assertEqual(first["match_rate"], 2 / 4)
        self.assertEqual(first["selected_hit_rate"], 1 / 2)
        self.assertEqual(first["reasons"], {"ambiguous_result": 1, "missing_result": 1, "missing_score": 1})
        self.assertEqual((second["target_count"], second["excluded_count"], second["missing_count"]), (0, 2, 2))
        self.assertIsNone(second["match_rate"])
        self.assertEqual(third["matched_count"], 1)
        self.assertIsNone(third["selected_hit_rate"])
        self.assertEqual(report["summary"]["input_count"], 8)
        self.assertEqual(report["rows"][0]["score"], 0)
        self.assertEqual(report["rows"][0]["outcome_capture_id"], "e" * 64)

    def test_no_future_observations_or_outcome_fields_in_freeze(self):
        subject = rider(1)
        for changed in [
            subject | {"record_type": "official_result"},
            subject | {"captured_at": "2026-12-03T11:45:00+09:00"},
            subject | {"source_url": subject["source_url"] + "?pageType=result"},
            subject | {"features": dict(subject["features"], payout={"value": 500})},
        ]:
            with self.subTest(changed=changed):
                result = json.loads(lock_bytes([changed], [prediction(subject)]))
                self.assertEqual(result["scores"][0]["reason"], "invalid_snapshot_or_cutoff")
        with self.assertRaisesRegex(ValueError, "schema"):
            lock_bytes([subject], [prediction(subject, place=1)])

    def test_period_inclusive_and_invalid_range(self):
        subject = rider(1)
        result = json.loads(lock_bytes([subject], [prediction(subject)], start="2026-12-04", end="2026-12-05"))
        self.assertEqual(result["scores"][0]["reason"], "outside_period")
        with self.assertRaises(ValueError):
            lock_bytes([subject], [], start="2026-12-04")

    def test_duplicate_scores_and_mixed_cutoffs_are_rejected(self):
        a, b = rider(1), rider(2)
        with self.assertRaisesRegex(ValueError, "duplicate score"):
            lock_bytes([a, b], [prediction(a), prediction(a)])
        with self.assertRaisesRegex(ValueError, "mixed captures or cutoffs"):
            lock_bytes([a, b], [prediction(a), prediction(b, cutoff="2026-12-03T11:31:00+09:00")])

    def test_blocked_and_unverified_formal_models_are_excluded(self):
        a = rider(1)
        rows = json.loads(lock_bytes([a], [
            prediction(a, model_id="challenge_a_v22", model_kind="formal"),
            prediction(a, model_id="unverified", model_kind="formal"),
        ]))["scores"]
        self.assertEqual({row["reason"] for row in rows}, {"blocked_model", "formal_model_unverified"})

    def test_editing_lock_is_rejected_and_result_time_is_checked(self):
        a = rider(1)
        locked = lock_bytes([a], [prediction(a)])
        edited = json.loads(locked)
        edited["scores"][0]["score"] = 1
        with self.assertRaisesRegex(ValueError, "expected SHA-256"):
            evaluate(encode(edited), [outcome(a)], digest(locked))
        report = evaluate(locked, [outcome(a, captured_at="2026-12-03T11:00:00+09:00")], digest(locked))
        self.assertEqual(report["rows"][0]["reason"], "invalid_result")
        with self.assertRaisesRegex(ValueError, "official"):
            evaluate(locked, [outcome(a, record_type="payout")], digest(locked))

    def test_nonplacement_outcomes_keep_official_status_and_denominators(self):
        a, b, c = rider(1), rider(2), rider(3)
        locked = lock_bytes([a, b, c], [prediction(row) for row in (a, b, c)])
        actual = [outcome(a, None, place_status="disqualified"),
                  outcome(b, None, place_status="cancelled"),
                  outcome(c, None, place_status="withdrawn")]
        result = evaluate(locked, actual, digest(locked))
        self.assertEqual(result["summary"]["match_rate"], 1)
        self.assertEqual(result["summary"]["selected_evaluated_count"], 1)
        self.assertEqual(result["summary"]["selected_hit_rate"], 0)
        self.assertEqual([row["hit"] for row in result["rows"]], [False, None, None])
        self.assertEqual(result["results_sha256"], digest(encode(actual)))

    def test_cli_round_trip_and_exclusive_outputs(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            a = rider(1)
            snapshots, scores, results = (root / name for name in ("snapshots.json", "scores.json", "results.json"))
            for path, value in ((snapshots, [a]), (scores, [prediction(a)]), (results, [outcome(a)])):
                path.write_bytes(encode(value))
            locked, output = root / "frozen.json", root / "report"
            command = [sys.executable, "-m", "backtest.engine"]
            completed = subprocess.run(command + ["freeze", "--snapshots", str(snapshots), "--scores", str(scores),
                "--start", "2026-12-03", "--end", "2026-12-03", "--out", str(locked)],
                check=True, capture_output=True, text=True)
            subprocess.run(command + ["evaluate", "--frozen", str(locked), "--expected-sha256",
                completed.stdout.strip(), "--results", str(results), "--out", str(output)],
                check=True, capture_output=True)
            report = json.loads((output / "report.json").read_bytes())
            self.assertEqual(report["summary"]["selected_hit_count"], 1)
            with (output / "rows.csv").open(encoding="utf-8-sig", newline="") as handle:
                row, = csv.DictReader(handle)
            self.assertEqual((row["venue_code"], row["score"], row["place"]), ("01", "0", "1"))
            with self.assertRaises(FileExistsError):
                save_report(output, report)
