"""netkeirin parser and collector (synthetic HTML only: no source pages are kept in the repository)."""
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from bs4 import BeautifulSoup
import requests

from collection import netkeirin
from collection.netkeirin_collect import Fetcher, collect, races, venues
from daily_ops import results_export

HEAD = ['枠', '車', '', '本紙', '選手名 府県 年齢 期別 級班', '競走 得点', '脚質', 'S', 'H', 'B', '逃げ', 'まくり',
        '差し', 'マーク', '1着', '2着', '3着', '着外', '勝率', '2連対率', '3連対率', 'ギヤ 倍数', '選手コメント']


def rider(car, name, grade, score, values, comment, withdrawn=False):
    cells = [str(car), str(car), '', '1',
             f'<dl><dt class="PlayerName">{name}<span>お気に入り選手</span></dt><dd class="PlayerFrom">'
             f'<span>兵庫</span> 34歳</dd><dd class="PlayerClass">109期 {grade}</dd></dl>',
             score, '<span style="display: none;">1</span>逃', *values, '3.92']
    tds = ''.join(f'<td class="Player_Info">{c}</td>' if i == 4 else f'<td>{c}</td>' for i, c in enumerate(cells))
    note = ('欠車' if withdrawn else '') + comment
    return f'<tr class="PlayerList">{tds}<td class="RaceCardCell01__comment">{note}</td></tr>'


def card(*, scores=("95.39", "89.89", "86.87"), extra=""):
    values = ['3', '0', '3', '0', '11', '1', '0', '10', '2', '3', '3', '55.5%', '66.6%', '83.3%']
    rows = ''.join(rider(c, n, g, s, values, m) for c, n, g, s, m in zip(
        (1, 2, 3), ('池野健太', '金子貴志', '馬越裕之'), ('Ａ1', 'Ａ1', 'Ａ2'), scores, ('自力。', '池野君。', '単騎。')))
    line = ''.join(f'<div class="Shaban_InBox"><span class="Shaban_Num">{c}</span></div>' if c else
                   '<div class="Shaban_InBox"><span class="WakuSeparat"></span></div>' for c in (1, 2, 0, 3))
    head = ''.join(f'<th>{h}</th>' for h in HEAD)
    return BeautifulSoup(
        '<html><head><title>岐阜競輪 テスト杯 FII 2026年12月07日 9R 準決勝 出走表</title></head><body>'
        '<span class="Icon_GradeType">FII</span><span class="Race_Name">Ａ級 準決勝</span>'
        '<div class="RaceList_Item02">FII テスト杯 Ａ級 準決勝 発走 23:20 締切 23:15</div>'
        f'<table id="RaceCard_Table_Static"><tr class="Header">{head}</tr>{rows}</table>'
        f'<div class="DeployYosoIn">並び予想 {line}</div>{extra}</body></html>', 'html.parser')


RESULT = ('<table id="All_Result_Table"><tr><th>着</th><th>枠番</th><th>車番</th><th>選手名</th><th>決</th></tr>'
          '<tr><td>1着</td><td>3</td><td>3</td><td>a</td><td>捲</td></tr><tr><td>2着</td><td>1</td><td>1</td><td>b</td>'
          '<td>マ</td></tr><tr><td>3着</td><td>2</td><td>2</td><td>c</td><td></td></tr></table>'
          '<table class="Payout_Detail_Table"><tr><th>２車複</th><td class="Result">1-3</td>'
          '<td class="Payout"><span>410円</span></td><td class="Ninki"><span>2人気</span></td></tr>'
          '<tr><th>２車単</th><td class="Result">3&gt;1</td><td class="Payout"><span>1,430円</span></td>'
          '<td class="Ninki">5人気</td></tr><tr><th rowspan="2">ワイド</th><td class="Result">1-3</td>'
          '<td class="Payout">170円</td><td class="Ninki">2人気</td></tr><tr><td class="Result">2-3</td>'
          '<td class="Payout">150円</td><td class="Ninki">1人気</td></tr></table>')
KEY = ("2026-12-07", "43", "09")
BEFORE = datetime(2026, 12, 7, 11, 0, tzinfo=timezone.utc)


class ParserTest(unittest.TestCase):
    def test_race_ids(self):
        self.assertEqual(netkeirin.race_key("202612074309"), KEY)
        self.assertEqual(netkeirin.internal_id(KEY), "43202612070109")
        self.assertEqual(netkeirin.netkeirin_id(KEY), "202612074309")
        with self.assertRaises(ValueError):
            netkeirin.race_key("202612074313")

    def test_racecard_matches_the_kdreams_contract(self):
        meta, cards, finishes, payouts, verified, problems = netkeirin.parse(card(), KEY, "u", BEFORE)
        self.assertEqual((meta["start_at"], verified, problems, finishes, payouts),
                         ("2026-12-07T23:20:00+09:00", True, {}, [], []))
        first = cards[0]
        self.assertEqual((first["name"], first["grade"], first["term"], first["prefecture"], first["age"]),
                         ("池野健太", "A1", "109", "兵庫", "34"))
        self.assertEqual((first["score"], first["S"], first["H"], first["makuri"], first["win"], first["top3"]),
                         ("95.39", "3", "0", "11", "55.5", "83.3"))
        self.assertEqual(first["H_status"], "ok")  # a measured 0 is a value, not a gap
        self.assertEqual([(c["score_rank"], c["score_rank_status"]) for c in cards],
                         [("1", "derived"), ("2", "derived"), ("3", "derived")])
        self.assertEqual([c["line"] for c in cards], ["1:1", "1:2", "2:1"])

    def test_unpublished_score_is_missing_and_not_ranked(self):
        _, cards, *_ = netkeirin.parse(card(scores=("95.39", "", "86.87")), KEY, "u", BEFORE)
        self.assertEqual((cards[1]["score"], cards[1]["score_status"]), ("", "not_published"))
        self.assertTrue(all(c["score_rank_status"] == "not_published" for c in cards))

    def test_capture_after_start_is_not_pre_race(self):
        late = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)
        self.assertFalse(netkeirin.parse(card(), KEY, "u", late)[4])
        with self.assertRaises(ValueError):
            netkeirin.parse(card(), ("2026-12-08", "43", "09"), "u", BEFORE)

    def test_facts_for_annotation(self):
        page = card()
        self.assertEqual(netkeirin.facts(page)[:2], ("F2", "A級準決勝"))
        self.assertEqual(netkeirin.line_groups(page), [[1, 2], [3]])
        self.assertEqual(netkeirin.comments(page), {1: "自力。", 2: "池野君。", 3: "単騎。"})

    def test_results_and_payouts_use_the_existing_combination_format(self):
        meta, cards, finishes, payouts, verified, _ = netkeirin.parse(card(extra=RESULT), KEY, "u", BEFORE)
        self.assertFalse(verified)
        self.assertEqual(finishes, [{"car": "3", "place": "1", "technique": "捲"},
                                    {"car": "1", "place": "2", "technique": "マ"}, {"car": "2", "place": "3"}])
        self.assertEqual([(p["ticket"], p["combination"], p["yen"], p["status"]) for p in payouts], [
            ("2車複", "1=3", "410", "ok"), ("2車単", "3-1", "1430", "ok"),
            ("ワイド", "1=3", "170", "ok"), ("ワイド", "2=3", "150", "ok")])

    def test_unknown_technique_label_is_not_stored_or_guessed(self):
        issues = []
        page = BeautifulSoup(RESULT.replace("<td>捲</td>", "<td>ク</td>"), "html.parser")
        finishes = netkeirin.results(page, issues)
        self.assertNotIn("technique", finishes[0])
        self.assertEqual(issues, [])


class Response:
    def __init__(self, status, content=b""):
        self.status_code, self.content = status, content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class Session:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, (params or {}).get("jyocd")))
        found = self.pages.get((url, (params or {}).get("jyocd")))
        if isinstance(found, list):
            item = found.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return found or Response(404)


LIST = ('<li id="btn_jyoname_43"><span class="Icon_RaceMark MidNight"></span>岐阜</li>'
        '<li id="btn_jyoname_24"><span class="Icon_RaceMark Morning"></span>宇都宮</li>')


def listing(venue, starts):
    return (LIST + ''.join(f'<li id="racing_color_20261207{venue}{n:02d}">{n}R 発走 {s}</li>'
                           for n, s in enumerate(starts, 1))).encode()


class CollectorTest(unittest.TestCase):
    def test_venues_races_and_periods(self):
        page = BeautifulSoup(listing("43", ["20:40", "21:00"]), "html.parser")
        self.assertEqual(venues(page), {"43": "midnight", "24": "day"})
        self.assertEqual(races(page, "2026-12-07", "43"), [("202612074301", "20:40"), ("202612074302", "21:00")])

    def test_fetcher_rate_limit_retry_and_no_duplicates(self):
        waits = []
        session = Session({("u", None): [requests.ConnectionError(), Response(503), Response(200, b"ok")]})
        fetcher = Fetcher(session, sleep=waits.append, interval=3)
        self.assertEqual(fetcher.get("u").content, b"ok")
        self.assertEqual(fetcher.requests, 3)
        self.assertIn(5, waits)
        self.assertIn(15, waits)
        with self.assertRaises(ValueError):
            fetcher.get("u")
        session = Session({("x", None): Response(404)})
        with self.assertRaises(requests.HTTPError):
            Fetcher(session, sleep=lambda s: None).get("x")  # no retry on 4xx
        self.assertEqual(len(session.calls), 1)

    def test_collect_day_slot_skips_other_periods_and_started_races(self):
        pages = {(netkeirin.LIST, ""): Response(200, listing("43", [])),
                 (netkeirin.LIST, "43"): Response(200, listing("43", ["20:40"])),
                 (netkeirin.LIST, "24"): Response(200, listing("24", ["08:30", "09:00"]))}
        for race in ("202612072401", "202612072402"):
            pages[(netkeirin.ENTRY.format(race), None)] = Response(200, b"<html>card</html>")
        clock = lambda: datetime(2026, 12, 6, 23, 45, tzinfo=timezone.utc)  # 08:45 JST
        with tempfile.TemporaryDirectory() as folder:
            status = collect("2026-12-07", "day", "entry", Path(folder) / "raw",
                             Fetcher(Session(pages), sleep=lambda s: None), clock)
            manifest = json.loads((Path(folder) / "raw" / "detail_raw" / "manifest.json").read_text())
        self.assertEqual((status["venues_outside_slot"], status["skipped_started"], status["detail_saved"]), (1, 1, 1))
        self.assertEqual([(m["race_id"], m["period"]) for m in manifest], [("24202612070102", "day")])

    def test_research_capture_of_started_races_is_marked_and_stored_venues_are_skipped(self):
        pages = {(netkeirin.LIST, ""): Response(200, listing("43", [])),
                 (netkeirin.LIST, "24"): Response(200, listing("24", ["08:30", "09:00"]))}
        for race in ("202612072401", "202612072402"):
            pages[(netkeirin.ENTRY.format(race), None)] = Response(200, b"<html>card</html>")
        clock = lambda: datetime(2026, 12, 12, 23, 45, tzinfo=timezone.utc)  # days later
        with tempfile.TemporaryDirectory() as folder:
            status = collect("2026-12-07", "", "entry", Path(folder) / "raw",
                             Fetcher(Session(pages), sleep=lambda s: None), clock, skip={"43"},
                             include_started=True)
            manifest = json.loads((Path(folder) / "raw" / "detail_raw" / "manifest.json").read_text())
        self.assertEqual((status["venues_skipped"], status["captured_after_start"], status["skipped_started"],
                          status["detail_saved"]), (1, 2, 0, 2))
        self.assertTrue(all(m["captured_after_start"] for m in manifest))


class ResultsExportTest(unittest.TestCase):
    def test_only_settled_races_and_complete_ticket_types(self):
        common = dict(race_date="2026-12-07", venue_code="43", race_number=9, captured_at="2026-12-07T15:00:00+00:00",
                      capture_id="a" * 64, source_sha256="b" * 64)
        with tempfile.TemporaryDirectory() as folder:
            race = Path(folder) / "2026-12-07" / "43" / "09"
            race.mkdir(parents=True)
            (race / "official_result.json").write_text(json.dumps([
                common | dict(car_number=3, place=1, place_status="placed", winning_technique="捲"),
                common | dict(car_number=1, place=2, place_status="placed", winning_technique=None)]))
            (race / "payout.json").write_text(json.dumps([
                common | dict(ticket_type="2車複", combination="1=3", status="ok", yen=410),
                common | dict(ticket_type="ワイド", combination="1=3", status="ok", yen=170),
                common | dict(ticket_type="ワイド", combination=None, status="failed", yen=None)]))
            pending = Path(folder) / "2026-12-07" / "43" / "10"
            pending.mkdir(parents=True)
            (pending / "official_result.json").write_text("[]")
            export = results_export.build(folder)
        self.assertEqual(len(export["races"]), 1)
        self.assertEqual(export["races"][0]["complete_ticket_types"], ["2車複"])
        self.assertEqual(len(export["races"][0]["payout"]), 2)
        self.assertEqual([r["winning_technique"] for r in export["races"][0]["official_result"]], ["捲", None])


if __name__ == "__main__":
    unittest.main()
