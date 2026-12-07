"""Fixture-only validations for the real-result salvage helper."""
import json
from pathlib import Path
import tempfile
import unittest

from recovery_20 import audit

DAY = "2026-12-03"
KEY = dict(race_date=DAY, venue_code="01", race_number=1)
START = DAY + "T04:00:00Z"
PRE = dict(captured_at=DAY + "T02:00:00Z", scheduled_start_at=START, capture_id="a" * 64,
           source_sha256="c" * 64, eligibility="verified_pre_race", record_type="pre_race_snapshot")
RESULT = dict(captured_at=DAY + "T05:00:00Z", capture_id="b" * 64, source_sha256="d" * 64)


def write(root, kind, rows):
    (root / (kind + ".json")).write_text(json.dumps(rows), encoding="utf-8")


class RaceRecovery(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.base = Path(home.name) / "base"
        self.extra = Path(home.name) / "extra"
        self.base.mkdir()
        self.extra.mkdir()
        self.pre = [KEY | PRE | {"car_number": number} for number in (1, 2)]
        self.result = [KEY | RESULT | dict(car_number=number, place=number,
                       place_status="placed", record_type="official_result") for number in (1, 2)]
        self.payout = KEY | RESULT | dict(record_type="payout", ticket_type="ワイド",
                                          status="ok", yen=300, combination="1-2")
        write(self.base, "pre_race_snapshot", self.pre)
        write(self.base, "observed_racecard", [KEY | PRE | {"race_number": 2, "record_type": "observed_racecard"}])

    def test_recovery_requires_separate_valid_post_race_result_and_exact_car_set(self):
        write(self.extra, "official_result", self.result)
        write(self.extra, "payout", [self.payout])
        stats = audit(self.base, [self.extra])
        self.assertEqual(stats["stages"]["base_races"], 2)
        self.assertEqual(stats["stages"]["newly_recovered_priority_results"], 1)
        self.assertEqual(stats["reasons"], {"joined_with_payout": 1, "missing_both": 1})
        write(self.extra, "official_result", self.result[:1])
        self.assertIn("different_car_keys", audit(self.base, [self.extra])["reasons"])

    def test_payout_from_another_capture_cannot_be_combined(self):
        write(self.extra, "official_result", self.result)
        write(self.extra, "payout", [self.payout | {"source_sha256": "e" * 64}])
        stats = audit(self.base, [self.extra])
        self.assertIn("joined_payout_capture_conflict", stats["reasons"])
        self.assertEqual(stats["stages"]["paired_with_payout_evidence"], 0)

    def test_conflicting_captures_or_early_results_are_quarantined(self):
        write(self.extra, "official_result", self.result + [self.result[1] | {"capture_id": "g" * 64}])
        self.assertIn("invalid_result_or_pre_race_evidence", audit(self.base, [self.extra])["reasons"])
        write(self.extra, "official_result", [row | {"capture_id": PRE["capture_id"]} for row in self.result])
        self.assertIn("result_chronology_conflict", audit(self.base, [self.extra])["reasons"])
        write(self.extra, "official_result", [row | {"source_sha256": PRE["source_sha256"]} for row in self.result])
        self.assertIn("result_chronology_conflict", audit(self.base, [self.extra])["reasons"])

    def test_adopted_score_is_keyed_by_verified_capture(self):
        write(self.extra, "official_result", self.result)
        write(self.extra, "payout", [self.payout])
        final = self.base / "final_races.csv"
        final.write_text("race_date,venue_code,race_number,capture_id,status,group\n" +
                         f"{DAY},01,1,{PRE['capture_id']},scored,all_final\n")
        self.assertEqual(audit(self.base, [self.extra], final)["stages"]["paired_adopted_scores_with_payout_evidence"], 1)
        final.write_text(final.read_text().replace(PRE["capture_id"], RESULT["capture_id"]))
        self.assertEqual(audit(self.base, [self.extra], final)["stages"]["paired_adopted_scores_with_payout_evidence"], 0)


if __name__ == "__main__":
    unittest.main()
