import json
import plistlib
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backtest.engine import join_outcome
from collection.research_results import inspect_result, join_saved_pre_race
from test_collection_replay import CARD, entry

RACE = "0120261202020001"
URL = entry()["source"] + "?pageType=result"
HTML = """<title>2026年12月03日 1R</title><div id="JS_CONTENTS_RESULT">
<div class="result_table"><table><tr><th>着</th><th>車 番</th><th>選手名</th><th>決ま り手</th></tr>
<tr><td>1</td><td>1</td><td>例 一</td><td>捲</td></tr>
<tr><td>落</td><td>2</td><td>例 二</td><td></td></tr>
<tr><td>失格</td><td>3</td><td>例 三</td><td></td></tr>
<tr><td>棄権</td><td>4</td><td>例 四</td><td></td></tr>
</table></div><div class="refund_table"><table>
<tr><th>2枠複</th><td>未発売</td></tr>
<tr><th>3連単</th><td>1-2-3 返還 100円</td></tr>
<tr><th>ワイド</th><td>1=2 300円 (1)</td></tr><tr><td>1=3 400円 (2)</td></tr>
</table></div></div>""".encode()


def evidence(html, *, stamp=None, http=None):
    metadata = dict(source_url=URL, race_id="20261203_01_01", data_type="result",
                    sha256=sha256(html).hexdigest(), original_bytes=len(html),
                    acquisition_method="fixture", retrieved_at=stamp, http_status=http)
    archive = plistlib.dumps({"WebMainResource": {"WebResourceData": html, "WebResourceURL": URL,
                                                  "WebResourceMIMEType": "text/html"}},
                             fmt=plistlib.FMT_BINARY)
    return metadata, archive


class SafariResearchTest(unittest.TestCase):
    def test_result_statuses_and_all_payout_lines(self):
        metadata, archive = evidence(HTML)
        result = inspect_result(HTML, metadata, archive)
        self.assertEqual(result["quality"], "B")
        self.assertEqual([(r["published_place"], r["place_status"], r["place"]) for r in result["finishes"]],
                         [("1", "placed", 1), ("落", "did_not_finish", None),
                          ("失格", "disqualified", None), ("棄権", "did_not_finish", None)])
        self.assertEqual([(r["status"], r["yen"]) for r in result["payouts"]],
                         [("not_applicable", None), ("refund", 100), ("ok", 300), ("ok", 400)])
        self.assertIsNone(result["retrieved_at"])
        self.assertIsNone(result["http_status"])

    def test_quality_and_integrity(self):
        metadata, archive = evidence(HTML, stamp="2026-12-03T14:00:00+09:00", http=200)
        self.assertEqual(inspect_result(HTML, metadata, archive)["quality"], "A")
        self.assertEqual(inspect_result(HTML, metadata)["quality"], "C")
        for change in ({"sha256": "0" * 64}, {"race_id": "20261202_01_01"},
                       {"retrieved_at": "2026-12-03T14:00:00"}, {"http_status": 403}):
            with self.subTest(change=change):
                self.assertEqual(inspect_result(HTML, metadata | change, archive)["quality"], "D")
        replaced = HTML.replace(b"1R", b"2R")
        self.assertEqual(inspect_result(replaced, *evidence(replaced))["quality"], "D")
        self.assertEqual(inspect_result(HTML, metadata, evidence(replaced)[1])["quality"], "D")

    def test_research_join_uses_pre_race_proof_and_leaves_strict_mode(self):
        html = b"\n".join(line for line in HTML.splitlines()
                          if b"<td>3</td>" not in line and b"<td>4</td>" not in line)
        result = inspect_result(html, *evidence(html))
        a_result = inspect_result(html, *evidence(html, stamp="2026-12-03T14:00:00+09:00", http=200))
        with TemporaryDirectory() as tmp:
            detail = Path(tmp)
            (detail / f"{RACE}.html").write_bytes(CARD.encode())
            manifest = detail / "manifest.json"
            manifest.write_text(json.dumps([entry()]))
            joined = join_saved_pre_race(result, detail, RACE)
            self.assertEqual(joined["research_matches"], 2)
            self.assertEqual({r["result_quality"] for r in joined["joins"]}, {"B"})
            self.assertEqual({r["result_quality"] for r in join_saved_pre_race(a_result, detail, RACE)["joins"]}, {"A"})
            for grade in ("C", "D"):
                self.assertEqual(join_saved_pre_race(result | {"quality": grade}, detail, RACE)["research_matches"], 0)
            full = inspect_result(HTML, *evidence(HTML))
            self.assertEqual(join_saved_pre_race(full, detail, RACE)["research_matches"], 0)
            mismatch_html = html.replace("例 一".encode(), "別 選手".encode())
            mismatch = inspect_result(mismatch_html, *evidence(mismatch_html))
            self.assertIn("name differs", join_saved_pre_race(mismatch, detail, RACE)["reason"])
            manifest.write_text(json.dumps([entry(stamp="2026-12-03T13:01:00+09:00")]))
            self.assertEqual(join_saved_pre_race(result, detail, RACE)["research_matches"], 0)
        outcome = result["finishes"][0] | dict(source_url=URL, captured_at=None,
                                               source_sha256=result["source_sha256"], capture_id="f" * 64)
        pre = dict(race_date="2026-12-03", venue_code="01", race_number=1, car_number=1,
                   scheduled_start_at="2026-12-03T13:00:00+09:00", selected=False)
        self.assertEqual(join_outcome(pre, [outcome])["reason"], "invalid_result")
