from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from backtest.archive_reuse import read_receipt, reuse, verify_restored
from backtest.engine import digest, encode
from research_archive import COLLECTION, encode as archive_encode
from test_collection_replay import CARD, RESULT, entry


class ResearchArchiveReuseTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.early = self.root / "early"
        self.late = self.root / "restored"
        self.receipt = self.root / "receipt.json"
        self.write_capture(self.early, CARD, "2026-12-03T12:00:00+09:00")
        self.write_capture(self.late / "raw", CARD + RESULT, "2026-12-03T14:00:00+09:00")
        self.write_receipt()

    def write_capture(self, root, html, fetched_at):
        detail = root / "detail_raw"
        detail.mkdir(parents=True)
        row = entry() | {"fetched_at": fetched_at}
        (detail / "manifest.json").write_bytes(encode([row]))
        (detail / (row["race_id"] + ".html")).write_text(html, encoding="utf-8")

    def write_receipt(self, **changes):
        files = {p.relative_to(self.late).as_posix(): p.read_bytes() for p in self.late.rglob("*") if p.is_file()}
        archive_id = "2026-12-03-" + digest(archive_encode({name: digest(data) for name, data in files.items()}))
        self.receipt.write_bytes(encode({
            "target_date": "2026-12-03", "archive_id": archive_id, "collection": COLLECTION,
            "file_count": len(files), "logical_bytes": sum(map(len, files.values())),
            "race_count": 1, "official_result_races": 1, "official_result_rows": 2,
        } | changes))

    def test_pair_restored_results_with_pre_race_without_mixing_old_result(self):
        obsolete = self.root / "obsolete"
        self.write_capture(obsolete, CARD + RESULT, "2026-12-03T13:30:00+09:00")
        out = self.root / "out"
        result = reuse([self.early, obsolete], self.late, self.receipt, out)
        self.assertEqual((result["matched_races"], result["matched_riders"]), (1, 2))
        self.assertEqual(result["eligible_research_predictions"], 0)
        self.assertFalse((out / "backtest-input").exists())
        result_rows = json.loads((out / "paired_results.json").read_bytes())
        self.assertEqual({row["captured_at"] for row in result_rows}, {"2026-12-03T14:00:00+09:00"})
        self.assertEqual(result, json.loads((out / "archive-verification.json").read_bytes()))

    def test_tampered_original_and_count_drift_fail_without_output(self):
        original = self.late / "raw/detail_raw" / (entry()["race_id"] + ".html")
        data = original.read_bytes()
        original.write_bytes(data + b" ")
        out = self.root / "out"
        with self.assertRaisesRegex(ValueError, "does not match receipt"):
            reuse([self.early], self.late, self.receipt, out)
        self.assertFalse(out.exists())
        original.write_bytes(data)
        self.write_receipt(official_result_rows=3)
        with self.assertRaisesRegex(ValueError, "differ from receipt counts"):
            reuse([self.early], self.late, self.receipt, out)
        self.assertFalse(out.exists())

    def test_restored_tree_and_source_are_preserved(self):
        original = read_receipt(self.receipt)
        self.assertEqual(verify_restored(self.late, original), original["archive_id"])
        with self.assertRaisesRegex(ValueError, "outside all inputs"):
            reuse([self.early], self.late, self.receipt, self.late / "out")
        out = self.root / "out"
        reuse([self.early], self.late, self.receipt, out)
        self.assertEqual(verify_restored(self.late, original), original["archive_id"])
        with self.assertRaisesRegex(ValueError, "new directory"):
            reuse([self.early], self.late, self.receipt, out)
