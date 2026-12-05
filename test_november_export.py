from datetime import date
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from bs4 import BeautifulSoup

from collection.november_export import calendar_rows, finishes, line_forecast, payouts, scheduled_starts


class NovemberExportTest(unittest.TestCase):
    def test_calendar_colspan_tracks_dates_and_venue_code(self):
        day_headers = "".join(f'<td class="td_day">{i}</td>' for i in range(1, 31))
        html = f"""
        <li class="active VisiTabDay"><a href="/pc/raceschedule?scyy=2026&scym=11">11月</a></li>
        <table class="chiku_tbl"><thead><tr>{day_headers}</tr></thead><tbody><tr>
        <td class="td_keirinjo"><a href="/pc/jyosellinfo?jocd=81">小倉</a></td>
        <td class="td_day" colspan="27"></td><td class="td_day bk_kaisai" colspan="3">
        <img class="gradeIconSize" src="/ico_f2.png"></td></tr></tbody></table>"""
        self.assertEqual([date.fromisoformat(r["race_date"]).day for r in calendar_rows(html.encode())], [28, 29, 30])
        self.assertEqual({r["grade"] for r in calendar_rows(html.encode())}, {"F2"})

    def test_result_forecast_and_payout_keep_published_exceptions(self):
        html = """<section><table><thead><tr>
        <th>着</th><th>車番</th><th>選手名</th><th>個人状況</th><th>決まり手</th>
        <th>級班</th><th>期別</th><th>年齢</th></tr></thead><tbody>
        <tr><td>1</td><td>1</td><td>甲</td><td></td><td>逃げ</td><td>A3</td><td>120</td><td>20</td></tr>
        <tr><td>失</td><td>2</td><td>乙</td><td>失格</td><td></td><td>A3</td><td>120</td><td>20</td></tr>
        </tbody></table><table><tr><th>周回予想</th><td><table>
        <tr><td>1</td><td></td><td>2</td></tr></table></td></tr></table>
        <div class="g-fixed-table">
        <div><table><tr><th>2枠連</th></tr><tr><td>複</td><td>発売無し</td></tr>
        <tr><td>単</td><td>発売無し</td></tr></table></div>
        <div><table><tr><th>2車連</th></tr><tr><td>複</td><td>全返還</td></tr>
        <tr><td>単</td><td>1-2 100円</td></tr></table></div>
        <div><table><tr><th>3連勝</th></tr><tr><td>複</td><td>全返還</td></tr>
        <tr><td>単</td><td>全返還</td></tr></table></div>
        <div><table><tr><th>ワイド</th></tr><tr><td><p>1=2 100円</p><p>1=3 200円</p></td></tr></table></div>
        </div></section>"""
        section = BeautifulSoup(html, "html.parser").section
        self.assertEqual(finishes(section)[1]["place_status"], "disqualified")
        self.assertIsNone(finishes(section)[1]["place"])
        self.assertEqual(line_forecast(section), "1 / 2")
        lines = payouts(section)
        self.assertEqual(len(lines), 8)
        self.assertEqual(lines[2]["payout_status"], "refund")
        self.assertIsNone(lines[2]["yen"])

    def test_schedule_requires_matching_race_link(self):
        html = """<table><tr><th>レース</th><th>発走予定</th><th>賭式</th><th>結果</th></tr>
        <tr><td><a href="/keirin/athletes/2026-11-29/81/1">出走表</a></td><td>15:59</td><td></td><td></td></tr>
        <tr><td><a href="/keirin/athletes/2026-11-29/85/2">出走表</a></td><td>15:59</td><td></td><td></td></tr>
        </table>"""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "index.json.gz"
            with gzip.open(path, "wt") as stream:
                json.dump(dict(html=html, url="https://example.org", retrieved_at="known"), stream)
            rows = scheduled_starts(path, "2026-11-29", "81")
            self.assertEqual(list(rows), [1])
            self.assertEqual(rows[1]["scheduled_start_at"], "2026-11-29T15:59:00+09:00")
