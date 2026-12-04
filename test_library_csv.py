from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from collection.replay import write_records
from operations.offline_pipeline import execute, read_json
from test_backtest_engine import outcome, rider


class LibraryCsvTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.export = self.root / "export"
        self.export.mkdir()

    def exports(self, before, results):
        write_records(self.export, {"pre_race_snapshot": before, "official_result": results})
        return [self.export / (name + ".csv") for name in ("pre_race_snapshot", "official_result")]

    def test_csv_only_pipeline_pairs_results_and_reports_grade_coverage(self):
        first = rider(1, win=0)
        first["features"]["grade"] = {"value": "A1", "status": "ok"}
        first["features"]["H"] = {"value": None, "status": "not_published"}
        files = self.exports([first], [outcome(first) | {"published_place": "1", "parser_version": "test"}])
        execute(self.root / "runs", "csv", library_csv=files)
        run = self.root / "runs/csv"
        snapshot, = read_json(run / "store/source-library-0001/2026-12-03/01/01/pre_race_snapshot.json")
        self.assertEqual(snapshot["features"]["win"], {"value": 0.0, "status": "ok"})
        self.assertEqual(snapshot["features"]["H"], {"value": None, "status": "not_published"})
        self.assertEqual(snapshot["venue_code"], "01")
        report = read_json(run / "display/management.json")
        grade, = [row for row in report["coverage"]["groups"] if row["dimension"] == "grade"]
        self.assertEqual((grade["grade"], grade["match_rate"], grade["pre_race_collection_rate"]), ("A1", 1.0, 1.0))
        self.assertEqual(report["reconciliation"]["evaluated_research_predictions"], 0)
        self.assertFalse((run / "reconcile/research-evaluation").exists())

    def test_missing_or_late_source_timestamp_never_enters_pre_race(self):
        for index, stamp in enumerate((None, "2026-12-03T12:30:00+09:00")):
            folder = self.root / f"source{index}"
            folder.mkdir()
            row = rider(1) | {"captured_at": stamp}
            write_records(folder, {"pre_race_snapshot": [row]})
            markers = execute(self.root / "runs", f"no{index}", library_csv=[folder / "pre_race_snapshot.csv"])
            self.assertEqual(markers[2]["counts"]["pre_race_riders"], 0)
            self.assertEqual(markers[2]["counts"]["observed_riders"], 1)
            self.assertEqual(markers[2]["counts"]["time_unknown"], int(stamp is None))

    def test_wrong_source_and_duplicate_are_reported_without_pairing(self):
        row = rider(1)
        mismatch = rider(2) | {"source_url": row["source_url"].replace("3010001", "3010002")}
        files = self.exports([row, row, mismatch], [])
        markers = execute(self.root / "runs", "invalid", library_csv=files)
        self.assertEqual(markers[1]["counts"]["library_csv_invalid_rows"], 1)
        self.assertEqual(markers[2]["counts"]["mismatch"], 1)
        self.assertEqual(markers[2]["counts"]["duplicate_records"], 1)

    def test_rejects_unknown_export_layout_and_leaves_source_intact(self):
        file = self.root / "unknown.csv"
        file.write_text("開催日,車番\n2026-12-03,1\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "normalized v1"):
            execute(self.root / "runs", "bad", library_csv=[file])
        self.assertTrue(file.is_file())
        self.assertFalse((self.root / "runs/bad/normalize").exists())
