"""Read real demo Emulator documents into the statistics screen."""
import os
from pathlib import Path
import unittest

from emulator_test import request
from publish_official import Emulator, PUBLIC
from publish_results import COLLECTION, ResultStore, publish
from results_test import DAY as BASE, export, fixture, previous_race, read, ui_test

DATES = ("2025-03-31", "2025-04-01")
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
            race["analysis"]["model"]["name"] = "a12_escape"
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
                             statistics_policy=policy, day="2025-04-05")
        page.locator("#nav").get_by_role("button", name="BACK DATA").click()
        ui_test.expect(page.locator(".back-card")).to_have_count(1)
        return page

    def test_emulator_statistics_desktop_and_mobile(self):
        for width, viewport in [(1280, "desktop"), (768, "tablet"), (390, "mobile")]:
            with self.subTest(width=width):
                page = self.open(width, POLICY)
                expect = ui_test.expect
                rank = page.locator(".back-card.rank-a")
                expect(rank.get_by_text("100.0%", exact=True)).to_be_visible()
                expect(rank.get_by_text("0.0%", exact=True)).to_be_visible()
                page.locator("[data-back-meta] summary").click()
                page.get_by_label("採点バージョン").select_option("2.1")
                expect(rank.get_by_text("300.0%", exact=True)).to_be_visible()
                rank.get_by_text("集計内訳").click()
                expect(rank.get_by_text("300円", exact=True)).to_be_visible()
                expect(page.get_by_role("rowheader", name="A級1・2班 逃げ")).to_be_visible()
                expect(page.get_by_text("二車単")).to_have_count(0)
                rank.get_by_text("券種別成績").click()
                expect(rank.get_by_text("二車複", exact=True)).to_be_visible()
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
                if os.environ.get("KR_UI_CAPTURES"):
                    page.evaluate("window.scrollTo(0, 0)")
                    page.screenshot(path=Path(os.environ["KR_UI_CAPTURES"]) / f"{viewport}-statistics.png",
                                    full_page=True)
                page.locator('[data-back-period="month"]').click()
                expect(page.get_by_text("2025-04-01 〜 2025-04-30")).to_be_visible()
                expect(rank.get_by_text("300.0%", exact=True)).to_be_visible()
                page.locator('[data-back-move="-1"]').click()
                expect(page.get_by_text("2025-03-01 〜 2025-03-31")).to_be_visible()
                expect(rank.get_by_text("前月比", exact=False)).to_be_visible()
                expect(page.get_by_label("採点バージョン")).to_have_value("2.2")
                expect(rank.get_by_text("0.0%", exact=True)).to_be_visible()

    def test_no_approval_shows_dash(self):
        page = self.open(390, None)
        ui_test.expect(page.get_by_text("承認済みの仮想購入条件・版・適用開始日を確認できない", exact=False)).to_be_visible()
        ui_test.expect(page.locator(".back-card.rank-a .back-rates strong")).to_have_text(["100.0%", "—"])


if __name__ == "__main__":
    unittest.main()
