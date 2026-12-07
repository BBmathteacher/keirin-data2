from datetime import date
import unittest

from research_archive import identify, result_tables


class ResearchArchiveTest(unittest.TestCase):
    def test_second_day_is_not_taken_as_meeting_start_date(self):
        item = identify({"race_id": "4320261130020009",
                         "source": "https://keirin.kdreams.jp/gifu/racedetail/"}, date(2026, 12, 1))
        self.assertEqual((item["venue_code"], item["race_number"]), ("43", 9))

    def test_misdated_race_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "does not belong"):
            identify({"race_id": "4320261130020009"}, date(2026, 12, 2))

    def test_result_and_payout_use_explicit_headers(self):
        result = result_tables([
            [["車番", "選手名"], ["1", "Name"]],
            [["着 順", "車 番", "決ま り手"], ["1", "3", "差"], ["2", "2", ""]],
            [["2 車 連", "複", "2=3 140円"], ["単", "3-2 190円"]],
        ])
        self.assertEqual(result["finish"], [
            {"place": "1", "car": "3", "winning_technique": "差"},
            {"place": "2", "car": "2", "winning_technique": None},
        ])
        self.assertEqual(result["payout_table"][1][1], "3-2 190円")
