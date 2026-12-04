import csv
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from bs4 import BeautifulSoup

from collection.replay import legacy_payouts, payout_comparable, raw_tables, replay, structured

CARD = """<div class="kaisai-detail_contents-header">2026年12月03日 レース詳細</div>
<div class="racecard_header"><dl class="time"><dt class="start">発走</dt><dd>13:00</dd></dl></div>
<table class="racecard_table">
<tr><th rowspan="2">枠番</th><th rowspan="2">車番</th><th rowspan="2">選手名<br>府県/年齢/期別</th>
<th rowspan="2">級班</th><th colspan="4">直近4ヶ月の成績</th></tr>
<tr><th>競走得点</th><th>逃</th><th>S</th><th>勝率</th></tr>
<tr><td rowspan="2">1</td><td class="num">1</td><td class="rider">例 一 <span class="home">京都/20/128</span></td>
<td>L1</td><td>55</td><td>0</td><td>0</td><td>0%</td></tr>
<tr><td class="num">2</td><td class="rider">例 二 <span class="home">東京/21/128（欠車）</span></td>
<td>L1</td><td>55</td><td>0</td><td>異常</td><td>―</td></tr></table>
"""
RESULT = """<table class="result_table"><tr><th>着順</th><th>車番</th></tr>
<tr><td>1</td><td>1</td></tr><tr><td>失</td><td>2</td></tr></table>
<table class="refund_table"><tr><th rowspan="2">2枠連</th><td>複</td><td><dl><dt>未発売</dt></dl></td>
<th rowspan="2">ワイド</th><td rowspan="2"><dl><dt>1=2</dt><dd>1,200円<span>(3)</span></dd></dl>
<dl><dt>2=3</dt><dd>200円</dd></dl></td></tr><tr><td>単</td><td><dl><dt>未発売</dt></dl></td></tr></table>"""


def entry(race=1, stamp="2026-12-03T12:00:00+09:00"):
    race_id = f"01202612020200{race:02}"
    return {"race_id": race_id, "source": f"https://keirin.kdreams.jp/test/racedetail/{race_id}/",
            "fetched_at": stamp}


class CollectionReplayTest(unittest.TestCase):
    def parse(self, text=CARD, archived=None):
        html = text.encode()
        page = BeautifulSoup(html, "html.parser", from_encoding="utf-8")
        return structured(archived or entry(), ("2026-12-03", "01", "01"), html, page, raw_tables(page))

    def test_typed_zero_missing_states_and_provenance(self):
        records, issues = self.parse()
        first, second = records["pre_race_snapshot"]
        self.assertEqual(issues, {})
        self.assertEqual(first["features"]["S"], {"value": 0, "status": "ok"})
        self.assertEqual(first["features"]["line"], {"value": None, "status": "not_applicable"})
        self.assertEqual(second["features"]["S"], {"value": None, "status": "failed"})
        self.assertEqual(second["features"]["win"], {"value": None, "status": "not_published"})
        self.assertEqual(second["features"]["term"]["value"], 128)
        self.assertEqual(first["features"]["score_rank"]["status"], "derived")
        self.assertEqual(first["source_sha256"], hashlib.sha256(CARD.encode()).hexdigest())
        self.assertEqual(first["capture_id"], second["capture_id"])
        self.assertEqual((first["race_date"], first["venue_code"], first["race_number"], first["car_number"]),
                         ("2026-12-03", "01", 1, 1))

    def test_result_separation_even_when_capture_timestamp_is_early(self):
        records, _ = self.parse(CARD + RESULT)
        self.assertEqual(records["pre_race_snapshot"], [])
        self.assertEqual(records["observed_racecard"][0]["eligibility"], "result_page")
        self.assertEqual([row["place"] for row in records["official_result"]], [1, None])
        self.assertEqual(records["official_result"][1]["place_status"], "disqualified")
        amounts = [(row["status"], row["yen"]) for row in records["payout"]]
        self.assertEqual(amounts, [("not_applicable", None), ("ok", 1200), ("ok", 200),
                                   ("not_applicable", None)])

    def test_published_payout_without_finish_table(self):
        records, _ = self.parse(CARD + RESULT[RESULT.index('<table class="refund_table">'):])
        self.assertFalse(records["pre_race_snapshot"])
        self.assertFalse(records["official_result"])
        self.assertEqual([row["yen"] for row in records["payout"]], [None, 1200, 200, None])

    def test_explicit_refund_is_not_an_unpublished_or_inferred_amount(self):
        text = CARD + RESULT.replace("1=2</dt><dd>1,200円<span>(3)</span>", "1=2</dt><dd>返還 100円")
        text = text.replace("2=3</dt><dd>200円", "2=3</dt><dd>返還")
        records, _ = self.parse(text)
        refunds = [row for row in records["payout"] if row["status"] == "refund"]
        self.assertEqual([row["yen"] for row in refunds], [100, None])
        self.assertEqual([row["combination"] for row in refunds], ["1=2", "2=3"])

    def test_legacy_flat_payouts_compare_every_detail(self):
        table = [
            ["2 枠 連", "複", "未発売", "2 車 連", "複", "1=2 90円 (1)",
             "3 連 勝", "複", "1=2=3 300円", "ワ イ ド", "1=2 120円 (1) 1=3 220円 (2)"],
            ["単", "未発売", "単", "1-2 200円", "単", "1-2-3 1,000円"],
        ]
        rows = legacy_payouts(table)
        self.assertEqual(sum(rows.values()), 8)
        self.assertEqual(rows["ワイド", "1=3", 220, 2, "ok"], 1)
        self.assertEqual(rows["2枠単", None, None, None, "not_applicable"], 1)
        self.assertEqual(payout_comparable([{
            "ticket_type": "ワイド", "combination": "1=3", "yen": 220, "popularity": 2, "status": "ok",
        }])["ワイド", "1=3", 220, 2, "ok"], 1)
        table[1][-1] = "読めない旧形式"
        self.assertIsNone(legacy_payouts(table))

    def test_late_unknown_and_result_url_cannot_enter_pre_race(self):
        for item, reason in (
            (entry(stamp="2026-12-03T13:00:00+09:00"), "observed_after_start"),
            (entry(stamp="2026-12-03T12:00:00"), "capture_time_unverified"),
            (entry() | {"source": entry()["source"] + "?pageType=result"}, "result_page"),
        ):
            with self.subTest(reason=reason):
                records, _ = self.parse(archived=item)
                self.assertFalse(records["pre_race_snapshot"])
                self.assertEqual(records["observed_racecard"][0]["eligibility"], reason)

    def test_duplicate_rider_quarantines_capture_and_duplicate_result_is_reported(self):
        text = CARD.replace('class="num">2', 'class="num">1')
        records, issues = self.parse(text)
        self.assertFalse(records["pre_race_snapshot"])
        self.assertEqual(len(records["observed_racecard"]), 1)
        self.assertIn("duplicate car", issues["racecard_rows"][0])
        records, issues = self.parse(CARD + RESULT.replace("<td>失</td><td>2", "<td>失</td><td>1"))
        self.assertEqual(len(records["official_result"]), 1)
        self.assertIn("duplicate result car", issues["result_rows"][0])

    def test_replay_keeps_successes_and_is_byte_reproducible(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "archive"
            detail = source / "raw" / "detail_raw"
            detail.mkdir(parents=True)
            manifest = [entry(3) | {"status": "error"}, entry(), entry(), entry(2)]
            (detail / "manifest.json").write_text(json.dumps(manifest))
            for item in (entry(), entry(2)):
                (detail / (item["race_id"] + ".html")).write_text(CARD, encoding="utf-8")
            first, second = root / "first", root / "second"
            self.assertEqual(replay(source, first), 1)
            self.assertEqual(replay(source, second), 1)
            files = sorted(path.relative_to(first) for path in first.rglob("*") if path.is_file())
            self.assertTrue(files)
            for path in files:
                self.assertEqual((first / path).read_bytes(), (second / path).read_bytes(), path)
            summary = json.loads((first / "summary.json").read_text())
            self.assertEqual(summary["totals"]["saved_races"], 2)
            self.assertEqual(summary["totals"]["failed_entries"], 2)
            log = (first / "races.jsonl").read_text()
            self.assertIn("duplicate manifest race key", log)
            self.assertIn("archived acquisition failed", log)
            with (first / "2026-12-03/01/01/pre_race_snapshot.csv").open(encoding="utf-8-sig") as handle:
                cards = list(csv.DictReader(handle))
            self.assertEqual((cards[0]["S"], cards[0]["H"], cards[0]["H_status"]),
                             ("0", "", "not_published"))
            self.assertNotIn("structured_derivation", (first / "differences.jsonl").read_text())
            coverage = json.loads((first / "coverage.json").read_text())["all"]["all"]
            self.assertEqual(coverage["derived"], {"score_rank": 4})
            self.assertEqual(coverage["rates"]["eligible_riders"], 1.0)
            self.assertGreater(coverage["comparison"]["fields_matched"], 0)
            with self.assertRaises(FileExistsError):
                replay(source, first)
