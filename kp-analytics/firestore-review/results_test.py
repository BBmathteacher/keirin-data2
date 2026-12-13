"""Official result storage and browser tests against the demo Emulator."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sys
import unittest

from emulator_test import request
from publish_official import Emulator, PUBLIC, unwire
from publish_results import COLLECTION, ResultStore, project, publish
from validate_publication import instant

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ui_test

DAY = "2026-11-28"


def fixture(race_number=6, *, day=DAY, venue="28"):
    meta = {"race_date": day, "venue_code": venue, "race_number": race_number,
            "captured_at": day + "T12:00:00+09:00", "capture_id": "a" * 64, "source_sha256": "b" * 64}
    placements = [(1, 1, "placed", "捲り"), (2, 1, "placed", "差し"), (3, None, "disqualified", None)]
    payouts = [("ワイド", "1=2", 0, "ok"), ("2車複", "2=3", 100, "refund"), ("2車単", "2-1", 600, "ok")]
    return meta | {"status": "final", "complete_ticket_types": ["ワイド", "2車単"],
                   "official_result": [meta | {"record_type": "official_result", "car_number": car, "place": place,
                                               "place_status": status, "winning_technique": tech}
                                       for car, place, status, tech in placements],
                   "payout": [meta | {"record_type": "payout", "ticket_type": kind,
                                       "combination": combo, "yen": yen, "status": status}
                              for kind, combo, yen, status in payouts]}


def export(*rows):
    raw = json.dumps({"format": "kr_approved_results_export_v1", "races": rows}).encode()
    return raw, hashlib.sha256(raw).hexdigest()


def read(store, day):
    status, doc = store.get(day, anonymous=True)
    if status == 404:
        return None
    if status != 200:
        raise AssertionError(f"Unexpected status {status}")
    return unwire({"mapValue": {"fields": doc["fields"]}})


def previous_race(number, grade="A3", rank="A", version="2.2"):
    analyses = ui_test.ANALYSIS | {
        "lines": [{"cars": [1, 2, 3]}], "model": {"name": "テストモデル", "version": version},
        "riders": [{"car_number": car} for car in (1, 2, 3)],
        "tickets": [{"kind": "ワイド", "cars": [2, 1]}, {"kind": "2車複", "cars": [2, 3]},
                    {"kind": "2車単", "cars": [1, 2]}],
        "score_100": 0,
    }
    return ui_test.CARD | {"race_number": number, "grade": grade, "analysis": analyses,
                           "scheduled_start_at": DAY + "T10:40:00+09:00", "captured_at": DAY + "T09:00:00+09:00",
                           "scoring": ui_test.FORMAL["scoring"] | {"rank": rank, "scored_at": DAY + "T09:05:00+09:00"}}


class Results(unittest.TestCase):
    def test_projection_keeps_dead_heat_disqualification_refunds_and_zero(self):
        _, row = project(fixture(), instant(DAY + "T13:00:00+09:00"))
        self.assertEqual([place["place"] for place in row["places"]], [1, 1, None])
        self.assertEqual(row["places"][2]["status"], "disqualified")
        self.assertEqual(row["places"][0]["technique"], "捲り")
        self.assertIn({"kind": "ワイド", "status": "ok", "cars": [1, 2], "yen": 0}, row["payouts"])
        self.assertNotIn("source_sha256", row)

    def test_rejects_missing_mixed_duplicates_and_unproven_completeness(self):
        original = fixture(day="2026-11-29")
        for change in (
            {"payout": original["payout"] + original["payout"][:1]},
            {"complete_ticket_types": ["2車複"]},
            {"official_result": original["official_result"][:2] + [
                original["official_result"][2] | {"capture_id": "f" * 64}]},
            {"payout": [original["payout"][0] | {"yen": None}]},
            {"status": "pending"},
        ):
            with self.subTest(change=list(change)), self.assertRaises(ValueError):
                project(original | change, instant("2026-11-29T13:00:00+09:00"))

    def test_emulator_prevents_duplicate_overwrite_and_cross_write(self):
        source = fixture(day="2026-11-27")
        day = source["race_date"]
        store = ResultStore()
        self.assertEqual(publish(*export(source, source), store)["counts_by_reason"], {"duplicate_input_result": 2})
        self.assertEqual(publish(*export(source), store)["saved"], 1)
        saved = read(store, day)
        self.assertEqual(publish(*export(source), store)["counts_by_reason"], {"already_saved": 1})
        modified = deepcopy(source)
        modified["payout"][0]["yen"] = 100
        self.assertEqual(publish(*export(modified), store)["counts_by_reason"], {"conflicting_existing_result": 1})
        _, prior = store.get(day)
        self.assertEqual(store.commit(day, saved | {"races": saved["races"] * 2,
                                                   "race_keys": saved["race_keys"] * 2}, prior)[0], 403)
        self.assertEqual(read(store, day), saved)
        store.collection = PUBLIC
        self.assertEqual(store.commit(day, saved, None)[0], 403)
        self.assertEqual(request(f"{COLLECTION}/{day}", "DELETE"), 403)
        self.assertEqual(request(COLLECTION), 403)

    def test_emulator_history_filters_and_rendering_pc_mobile(self):
        pre = {"schema_version": "1", "race_date": DAY, "publication_status": "approved_official_v1",
               "races": [previous_race(6), previous_race(7, "S1", "SS", "2.1"), previous_race(8, "A3", "B")]}
        for row in pre["races"]:
            row["analysis"].pop("private_note", None)
        self.assertEqual(request(f"{PUBLIC}/{DAY}", "PATCH", pre, token="owner"), 200)
        before = read(Emulator(), DAY)
        source = fixture()
        cancelled = fixture(7) | {"status": "cancelled", "official_result": [], "payout": [], "complete_ticket_types": []}
        store = ResultStore()
        self.assertEqual(publish(*export(source, cancelled, fixture(9)), store)["saved"], 3)
        self.assertEqual(read(Emulator(), DAY), before)

        def load(collection, day):
            return read(store if collection == COLLECTION else Emulator(), day)

        ui_test.UI.setUpClass()
        try:
            for width, name in [(1280, "desktop"), (390, "mobile")]:
                with self.subTest(width=width):
                    case = ui_test.UI()
                    try:
                        page = case.open_app(analysis=True, width=width, history_reader=load, user="test-admin",
                                             production_admin=lambda path, body: None)
                        page.locator("#nav").get_by_role("button", name="管理", exact=True).click()
                        page.locator("#content").get_by_role("button", name="個別レース検証").click()
                        page.get_by_label("開催日").fill(DAY)
                        page.get_by_role("button", name="検索", exact=True).click()
                        rows = page.locator(".history-race")
                        ui_test.expect(rows).to_have_count(4)
                        self.assertEqual(rows.locator("summary .history-status").all_text_contents(),
                                         ["結果確定", "開催中止", "未確定", "照合不能"])
                        rows.first.locator("summary").click()
                        ui_test.expect(rows.first.get_by_text("ワイド 1－2 0円", exact=True)).to_be_visible()
                        ui_test.expect(rows.first.get_by_text("失格")).to_be_visible()
                        ui_test.expect(rows.first.get_by_text("1着", exact=True)).to_have_count(2)
                        ui_test.expect(rows.first.get_by_text("捲り")).to_be_visible()
                        ui_test.expect(rows.first.get_by_text("不的中", exact=True)).to_be_visible()
                        ui_test.expect(rows.first.get_by_text("返還", exact=True)).to_be_visible()
                        self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
                        if os.environ.get("KR_UI_CAPTURES"):
                            page.screenshot(path=Path(os.environ["KR_UI_CAPTURES"]) / f"{name}-history.png",
                                            full_page=True)
                        rows.first.get_by_role("button", name="詳細分析").click()
                        ui_test.expect(page.locator(".race-detail")).to_contain_text("配点内訳")
                        page.locator("[data-race-back]").click()
                        ui_test.expect(rows).to_have_count(4)
                        for label, value in [("開催場", "28"), ("級班", "A3"), ("ランク", "A"),
                                             ("採用モデル", "テストモデル · 2.2")]:
                            page.get_by_label(label).select_option(value)
                        page.get_by_role("button", name="検索", exact=True).click()
                        ui_test.expect(rows).to_have_count(1)
                        ui_test.expect(rows.first.locator("summary")).to_contain_text("6R")
                        page.get_by_label("開催日").fill("2026-11-26")
                        page.get_by_role("button", name="検索", exact=True).click()
                        ui_test.expect(page.get_by_text("この日の登録データはありません。")).to_be_visible()
                    finally:
                        case.doCleanups()
        finally:
            ui_test.UI.tearDownClass()


if __name__ == "__main__":
    unittest.main()
