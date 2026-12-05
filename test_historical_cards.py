from copy import deepcopy
import unittest

from collection.historical_cards import read_card, verify_join

RACE = {"race_date": "2026-11-29", "venue_code": "81", "race_number": "1", "venue": "小倉"}
CARD = """<title>小倉競輪 2026年11月29日 1R 出走表</title>
<table class="RaceCard_Table"><tr><th>車</th><th>選手名</th><th>競走得点</th><th>脚質</th><th>S</th><th>H</th></tr>
<tr><td>1</td><td class="Player_Info"><a class="Player01" id="name_123_202611298101">
<dt class="PlayerName">甲 一<span>icon</span></dt><dd class="bottomPlayerInfo">29歳 120期 Ａ3</dd></a></td>
<td>72.00</td><td>3 追</td><td>0</td><td>—</td></tr></table>
<div class="DeployYosoIn"><div class="DeployYosoWrap"><div class="DeployInBox">
<span class="Shaban_Num">1</span></div></div></div><p>確定着順 1</p>"""
CAPTURE = {"url": "https://keirin.netkeiba.com/race/entry/?race_id=202611298101",
           "at": "2026-12-05T14:00:00+00:00", "html": CARD}


class HistoricalCardTest(unittest.TestCase):
    def test_quality_zero_missing_and_no_result_fields(self):
        row, = read_card(CAPTURE, RACE)
        self.assertEqual((row["S"], row["H"], row["quality"]), (0, None, "B"))
        self.assertEqual((row["line"], row["line_position"], row["solo"]), (1, 1, True))
        self.assertIsNone(row["direct_contest"])
        self.assertIsNone(row["basis_at"])
        self.assertNotIn("place", row)

    def test_recent_form_title_retains_verified_racecard_table(self):
        recent = CARD.replace("1R 出走表", "1R 直近成績")
        with self.assertRaises(ValueError):
            read_card(CAPTURE | {"html": recent}, RACE)
        recent += f'<a href="{CAPTURE["url"]}">出走表</a>'
        row, = read_card(CAPTURE | {"html": recent}, RACE)
        self.assertEqual(row["quality"], "B")

    def test_content_and_source_keys_must_match(self):
        for capture in (CAPTURE | {"url": CAPTURE["url"][:-1] + "2"},
                        CAPTURE | {"html": CARD.replace("202611298101", "202611298102")},
                        CAPTURE | {"html": CARD.replace("11月29日", "11月30日")}):
            with self.assertRaises(ValueError):
                read_card(capture, RACE)

    def test_join_requires_all_names_and_unique_cars(self):
        rows = read_card(CAPTURE, RACE)
        correct = [{"car_number": "1", "name": "甲　 一"}]
        self.assertTrue(verify_join(rows, correct))
        self.assertFalse(verify_join(rows, correct + deepcopy(correct)))
        self.assertFalse(verify_join(rows, [{"car_number": "1", "name": "甲 二"}]))
