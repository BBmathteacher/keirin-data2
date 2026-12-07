"""Read real demo Emulator documents into the statistics screen."""
import os
from pathlib import Path
import unittest

from emulator_test import request
from publish_official import Emulator, PUBLIC
from publish_results import COLLECTION, ResultStore, publish
from results_test import DAY as BASE, export, fixture, previous_race, read, ui_test

DATES = ("2026-11-30", "2026-12-01")
POLICY = {"status": "approved", "id": "isolated-browser-fixture", "unit_yen": 100, "version": "test", "effective_from": DATES[0],
          "stakes": {"ワイド": 100, "2車複": 200, "2車単": 100}}


class StatisticsBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = ResultStore()
        cls.pre = Emulator()
        for day, version, wide_yen in zip(DATES, ("2.2", "2.1"), (0, 300)):
            race = previous_race(6, rank="A", version=version)
            race["analysis"].pop("private_note", None)
            for field in ("captured_at", "scheduled_start_at"):
                race[field] = race[field].replace(BASE, day)
            race["scoring"]["scored_at"] = race["scoring"]["scored_at"].replace(BASE, day)
            envelope = {"race_date": day, "schema_version": "1",
                        "publication_status": "approved_official_v1", "races": [race]}
            if request(f"{PUBLIC}/{day}", "PATCH", envelope, token="owner") != 200:
                raise RuntimeError("pre-race fixture seed failed")
            result = fixture(day=day)
            result["payout"][0]["yen"] = wide_yen
            if publish(*export(result), cls.result)["saved"] != 1:
                raise RuntimeError("result fixture save failed")
        ui_test.UI.setUpClass()

    @classmethod
    def tearDownClass(cls):
        ui_test.UI.tearDownClass()

    def load(self, collection, day):
        return read(self.result if collection == COLLECTION else self.pre, day)

    def open(self, width, policy):
        case = ui_test.UI()
        self.addCleanup(case.doCleanups)
        page = case.open_app(width=width, analysis=True, history_reader=self.load, statistics=True,
                             statistics_policy=policy)
        page.locator("#nav").get_by_role("button", name="統計データ").click()
        page.get_by_label("開始日").fill(DATES[0])
        page.get_by_label("終了日").fill("2026-12-02")
        page.get_by_role("button", name="集計", exact=True).click()
        ui_test.expect(page.get_by_text("データ未登録日 1日", exact=False)).to_be_visible()
        return page

    def test_emulator_statistics_desktop_and_mobile(self):
        for width, viewport in [(1280, "desktop"), (390, "mobile")]:
            with self.subTest(width=width):
                page = self.open(width, POLICY)
                expect = ui_test.expect
                expect(page.get_by_text("※全体回収率はB〜SSのワイド・二車複の回収率を指す。", exact=True)).to_be_visible()
                expect(page.get_by_text("150.0%", exact=True).first).to_be_visible()
                expect(page.get_by_text("データ更新日時", exact=False)).not_to_contain_text("データ更新日時 未登録")
                expect(page.locator(".stats-chart h3")).to_have_text(["2026-11-30"])
                page.get_by_label("集計単位").select_option("month")
                page.get_by_role("button", name="集計", exact=True).click()
                expect(page.locator(".stats-chart h3")).to_have_text(["2026-11", "2026-12"])
                expect(page.get_by_text("購入総額", exact=False)).to_have_count(0)
                expect(page.get_by_text("払戻総額", exact=False)).to_have_count(0)
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
                if os.environ.get("KR_UI_CAPTURES"):
                    page.screenshot(path=Path(os.environ["KR_UI_CAPTURES"]) / f"{viewport}-statistics.png",
                                    full_page=True)
                page.get_by_label("採用モデル").select_option("テストモデル")
                page.get_by_label("モデル版").select_option("2.2")
                page.get_by_role("button", name="集計", exact=True).click()
                expect(page.get_by_text("0.0%", exact=True).first).to_be_visible()

    def test_no_approval_shows_dash(self):
        page = self.open(390, None)
        ui_test.expect(page.get_by_text("承認済みの仮想購入条件・版・適用開始日を確認できない", exact=False)).to_be_visible()
        ui_test.expect(page.locator("tbody tr").first.locator("td").first).to_have_text("–")
        ui_test.expect(page.locator("tbody tr").first.locator("td").nth(1)).to_have_text("100.0%")


if __name__ == "__main__":
    unittest.main()
