import csv
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import requests

import run_pipeline


class RunPipelineTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.archive = self.root / "archive"
        self.detail = self.archive / "detail_raw"
        self.detail.mkdir(parents=True)
        self.output = self.root / "run"
        self.manifest = []
        self.script = Path(run_pipeline.__file__)
        self.header = ["車番", "級班", "逃", "捲", "差", "マ", "1着", "2着",
                       "3着", "着外", "勝率", "連対率", "3連対率"]
        self.rider = ["1", "A1", "8", "1", "1", "", "6", "2", "1", "1",
                      "60%", "80%", "90%"]

    def race(self, race_id="101", rider=None, **metadata):
        rows = [self.header, rider if rider is not None else self.rider]
        html = "<table>" + "".join(
            "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>"
            for row in rows
        ) + "</table>"
        (self.detail / f"{race_id}.html").write_text(html, encoding="utf-8")
        (self.detail / f"{race_id}.json").write_text(json.dumps([rows]), encoding="utf-8")
        self.manifest.append({
            "race_id": race_id, "status": "raw_only_unverified",
            "source": "https://example.org/race",
            "fetched_at": "2026-12-02T08:00:00+09:00",
            "start_at": "2026-12-02T09:00:00+09:00", "record_type": "pre_race",
            "source_status": "verified_pre_race", "meeting_grade": "F1",
            **metadata,
        })
        (self.detail / "manifest.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    def replay(self):
        return subprocess.run([sys.executable, str(self.script), "--raw-dir",
                               str(self.archive), "--out", str(self.output)],
                              capture_output=True, text=True)

    def csv(self, relative):
        with (self.output / relative).open(encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))

    def models(self):
        return json.loads((self.output / "analysis/models.json").read_text())

    def test_replay_preserves_raw_and_missing_without_provisional_scores(self):
        self.race()
        run = self.replay()
        self.assertEqual(run.returncode, 0, run.stderr)
        original = self.detail / "101.html"
        self.assertEqual((self.output / "raw/detail_raw/101.html").read_bytes(),
                         original.read_bytes())
        row = self.csv("converted/riders.csv")[0]
        self.assertEqual(row["mark"], "")
        self.assertEqual(row["win"], "60")
        self.assertIn("mark", self.csv("audit/snapshots.csv")[0]["missing_fields"])
        audit = self.csv("audit/races.csv")[0]
        self.assertEqual((audit["rate_checked"], audit["rate_mismatch"]), ("3", "0"))
        result = self.models()[0]
        self.assertFalse(result["final_score_allowed"])
        escape = result["models"]["a_escape"]
        self.assertIn("dominant_method", escape["unresolved"])
        self.assertIn("win", escape["confirmed_components"])
        self.assertNotIn("score", result)
        self.assertNotIn("rank", result)

    def test_unverified_late_and_result_rows_are_not_scored(self):
        self.race("101", source_status="")
        self.race("102", fetched_at="2026-12-02T09:00:00+09:00")
        self.race("103", record_type="result")
        self.assertEqual(self.replay().returncode, 0)
        self.assertEqual([row["race_id"] for row in self.csv("analysis/riders.csv")], ["101"])
        self.assertEqual([r["models"] for r in self.models()], [{}, {}])
        self.assertEqual([r["snapshot_status"] for r in self.csv("audit/snapshots.csv")],
                         ["unverified", "late_snapshot", "result_excluded"])

    def test_mismatch_blocks_model_evaluation(self):
        rider = self.rider.copy()
        rider[-3] = "70%"
        self.race(rider=rider)
        self.assertEqual(self.replay().returncode, 0)
        self.assertEqual(self.csv("audit/races.csv")[0]["rate_mismatch"], "1")
        self.assertEqual(self.models()[0]["status"], "audit_failed")
        self.assertIn("rate_mismatch", (self.output / "errors/pipeline.log").read_text())

    def test_unknown_meeting_is_not_assumed_f1(self):
        self.race(meeting_grade="")
        self.assertEqual(self.replay().returncode, 0)
        self.assertEqual(self.models()[0]["status"], "meeting_not_confirmed_f1")

    def test_challenge_has_no_provisional_points(self):
        rider = self.rider.copy()
        rider[1] = "A3"
        self.race(rider=rider)
        self.assertEqual(self.replay().returncode, 0)
        self.assertEqual(set(self.models()[0]["models"]["challenge_escape"]),
                         {"status", "missing"})

    def test_missing_original_is_logged_and_fails(self):
        self.race()
        (self.detail / "101.html").unlink()
        self.assertEqual(self.replay().returncode, 1)
        self.assertIn("Missing original HTML", (self.output / "errors/pipeline.log").read_text())
        self.assertFalse((self.output / "analysis/models.json").exists())

    def test_grouped_live_table_and_explicit_snapshot_timing(self):
        self.race(source_status="", record_type="", meeting_grade="", start_at="")
        first = ["予 想", "枠 番", "車 番", "選手名 府県/年齢/期別", "級 班",
                 "直近4ヶ月の成績"]
        second = self.header[2:]
        rider1 = ["○", "1", "1", "山田 太郎 宮　城/27/117", "A1", *self.rider[2:]]
        rider2 = ["△", "2", "小林 次郎 埼　玉/29/115", "A2", *self.rider[2:]]
        table = [first, second, rider1, rider2, ["【誘導員】例 選手"]]
        comments = [first[:-1] + ["選手コメント"]]
        detail = self.detail / "101"
        detail.with_suffix(".json").write_text(json.dumps([comments, table]), encoding="utf-8")
        detail.with_suffix(".html").write_text(
            '<meta charset="utf-8">'
            '<p class="raceinfo_contents-title"><span class="icon_grade">Ｆ１</span></p>'
            '<h2 class="kaisai-detail_contents-header">2026年12月02日 レース詳細</h2>'
            '<div class="racecard_header"><dl class="time">'
            '<dt class="start">発走予定</dt><dd>09:00</dd></dl></div>',
            encoding="utf-8",
        )
        run = self.replay()
        self.assertEqual(run.returncode, 0, run.stderr)
        rows = self.csv("converted/riders.csv")
        self.assertEqual([(row["car"], row["name"], row["prefecture"]) for row in rows],
                         [("1", "山田 太郎", "宮　城"), ("2", "小林 次郎", "埼　玉")])
        self.assertEqual(rows[0]["start_at"], "2026-12-02T09:00:00+09:00")
        self.assertTrue(all(result["models"] for result in self.models()))

    def test_result_table_overrides_manifest_claim(self):
        self.race()
        path = self.detail / "101.json"
        tables = json.loads(path.read_text(encoding="utf-8"))
        tables.append([["着 順", "車 番", "選手名"], ["1", "1", "例 選手"]])
        path.write_text(json.dumps(tables), encoding="utf-8")
        self.assertEqual(self.replay().returncode, 0)
        self.assertEqual(self.csv("audit/snapshots.csv")[0]["snapshot_status"], "result_excluded")
        self.assertEqual(self.models(), [])

    def test_existing_output_is_preserved(self):
        self.output.mkdir()
        marker = self.output / "marker"
        marker.write_text("keep")
        self.assertEqual(self.replay().returncode, 1)
        self.assertEqual(marker.read_text(), "keep")

    def test_live_delegates_to_collector_and_processes_its_output(self):
        self.race()
        base = "https://keirin.kdreams.jp"
        card_id = "12202612020100"
        race_id = "12202612020101"
        card = f"/test/racecard/{card_id}/"
        detail = f"/test/racedetail/{race_id}/"
        documents = {
            base + "/kaisai/": f'<a href="{card}">出走表</a>',
            base + card: f'<a href="{detail}">1R</a>',
            base + detail: '<meta charset="utf-8">' +
            (self.detail / "101.html").read_text(encoding="utf-8"),
        }

        def fetch(url, *, timeout):
            response = requests.Response()
            response.status_code = 200
            response.url = url
            response._content = documents[url].encode("utf-8")
            return response

        def collect(command, *, cwd, env, **kwargs):
            self.assertEqual(Path(command[1]).name, "main.py")
            self.assertEqual(env["TARGET_DATE"], "2026-12-02")
            previous = Path.cwd()
            try:
                os.chdir(cwd)
                with (patch.dict(os.environ, env),
                      patch("requests.get", side_effect=fetch) as http,
                      patch("time.sleep")):
                    runpy.run_path(command[1], run_name="__main__")
                self.assertEqual([call.args[0] for call in http.call_args_list], list(documents))
            finally:
                os.chdir(previous)

        with patch("run_pipeline.subprocess.run", side_effect=collect) as collector:
            self.assertEqual(run_pipeline.main(["--date", "2026-12-02",
                                                "--out", str(self.output)]), 0)
        collector.assert_called_once()
        self.assertTrue((self.output / "raw" / "card_raw" / f"{card_id}.html").is_file())
        self.assertTrue((self.output / "errors" / "collection_errors.csv").is_file())
        self.assertEqual(self.models()[0]["status"], "snapshot_not_verified")


if __name__ == "__main__":
    unittest.main()
