import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from daily_ops import run as ops


def fake_runner(codes):
    calls = []

    def runner(command, cwd, capture_output, text):
        calls.append(command)
        name = next(c for c in command if c in codes) if any(c in codes for c in command) else None
        code, stdout = codes.get(name, (0, ""))
        if "--out" in command and name == "freeze" and code == 0:
            Path(command[command.index("--out") + 1]).write_text("{}\n")
        if "--out" in command and name == "collection.replay":
            Path(command[command.index("--out") + 1]).mkdir(parents=True)
        return SimpleNamespace(returncode=code, stdout=stdout, stderr="")
    runner.calls = calls
    return runner


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


class DailyOpsTest(unittest.TestCase):
    def test_production_storage_outcomes_cannot_hide_failed_rows(self):
        cases = [
            ({"rows": [{"reason": "stored"}, {"reason": "kept_earlier_capture"}]}, "ok"),
            ({"rows": []}, "ok"),
            ({"rows": [{"reason": "stored"}, {"reason": "commit_rejected"}]}, "failed"),
            ({"rows": [{"reason": "retry_exhausted"}]}, "failed"),
            ({"rows": [{"reason": "read_failed"}]}, "failed"),
            ({"rows": [{"unexpected": "value"}]}, "failed"),
            ({"rows": "invalid"}, "failed"),
            (None, "failed"),
        ]
        for report, expected in cases:
            with self.subTest(report=report), TemporaryDirectory() as tmp:
                root = Path(tmp)
                path = root / "report.json"
                if report is not None:
                    path.write_text(json.dumps(report), encoding="utf-8")
                run = ops.Run(root / "run", "internal", fake_runner({}))
                entry = run.stage("source_detail_production", ["writer"],
                                  storage_report=(path, {"stored", "already_stored", "kept_earlier_capture"}))
                self.assertEqual(entry["state"], expected)
                self.assertEqual(run.finish(), 0 if expected == "ok" else 1)

    def test_partial_normalization_continues_and_status_is_saved(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            args = SimpleNamespace(raw_dir=raw, out=root / "run")
            runner = fake_runner({"collection.replay": (1, ""), "freeze": (0, "a" * 64)})
            code = ops.prerace(args, runner)
            status = json.loads((args.out / "status.json").read_text())
            stages = {s["stage"]: s["state"] for s in status["stages"]}
            self.assertEqual(stages["normalize"], "partial")
            self.assertEqual(stages["freeze"], "ok")
            self.assertEqual(stages["score"], "ok")
            self.assertEqual(status["result"], "failed")  # review draft has no report in this stub
            self.assertEqual(code, 1)

    def test_missing_input_skips_instead_of_running(self):
        with TemporaryDirectory() as tmp:
            args = SimpleNamespace(raw_dir=Path(tmp) / "absent", out=Path(tmp) / "run")
            runner = fake_runner({})
            self.assertEqual(ops.prerace(args, runner), 1)
            status = json.loads((args.out / "status.json").read_text())
            self.assertTrue(all(s["state"] == "skipped" for s in status["stages"]))
            self.assertEqual(runner.calls, [])

    def test_review_draft_never_fills_approval_fields(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            report, norm = root / "report", root / "norm" / "2026-12-07" / "01" / "01"
            report.mkdir()
            norm.mkdir(parents=True)
            key = dict(race_date="2026-12-07", venue_code="01", race_number="1", capture_id="c" * 64,
                       model_id="s_escape", model_version="1.0")
            write_csv(report / "final_races.csv", [
                key | dict(group="all_final", status="scored", adopted_models='["s_escape"]', score="0",
                           scheduled_start_at="2026-12-07T11:00:00+09:00", cutoff="2026-12-07T08:00:00+09:00"),
                key | dict(race_number="2", group="all_final", status="pending", adopted_models="[]", score="",
                           scheduled_start_at="", cutoff="")])
            write_csv(report / "normalized.csv", [key | dict(normalized_exact="0", normalized_display="0.00")])
            (norm / "pre_race_snapshot.json").write_text(json.dumps([{"capture_id": "c" * 64,
                                                                       "source_sha256": "d" * 64}]))
            self.assertEqual(ops.review_draft(report, root / "norm", root / "review"), 1)
            draft = json.loads((root / "review" / "review-draft.json").read_text())
            race = draft["races"][0]
            self.assertEqual(draft["approval_state"], "unapproved_draft")
            self.assertIsNone(draft["approved_models"])
            self.assertTrue(all(race[name] is None for name in ops.APPROVAL_ONLY))
            self.assertEqual(race["score"], "0")  # measured zero is kept, not treated as missing
            self.assertEqual(race["source_sha256"], "d" * 64)
            self.assertEqual((race["rank_proposed"], race["rank"]), ("ランク外", None))  # approver confirms


class ScheduleSafetyTest(unittest.TestCase):
    """Scheduled jobs stay inert until their repository variable is approved."""

    def workflow(self, name):
        return (Path(__file__).parent / ".github" / "workflows" / name).read_text(encoding="utf-8")

    def test_bank_monthly_is_gated_verify_only_and_append_only(self):
        text = self.workflow("kr-v22-bank-monthly.yml")
        self.assertIn("if: ${{ github.event_name == 'workflow_dispatch' || vars.KR_BANK_MONTHLY_ENABLED == 'true' }}",
                      text)
        self.assertIn("default: false", text)
        self.assertIn('if [ "$PUSH_DATA" = "true" ]; then', text)
        self.assertEqual(text.count("git -C \"$archive\" push"), 1)
        # Existing versions are never overwritten: each file is written only when absent.
        self.assertEqual(text.count('if [ ! -e "$archive/'), 3)
        self.assertIn("bank-data/verify.py", text)
        self.assertNotIn("--force", text)

    def test_daily_schedule_and_live_source_are_gated(self):
        text = self.workflow("kr-daily-ops.yml")
        self.assertIn("vars.KR_DAILY_SCHEDULE_ENABLED == 'true'", text)
        for cron in ('"37 19 * * *"', '"17 2 * * *"', '"0 16 * * *"'):  # 04:37 (+wait to 06:20), 11:17 (+wait to 12:30), 01:00 JST
            self.assertIn(cron, text)
        # The morning run waits for 06:20 JST (at most 105 minutes) and the job allows for the wait.
        self.assertEqual(text.count("37 19 * * *"), 4)
        self.assertNotIn("37 21 * * *", text)
        self.assertIn('date -d "$(date +%F) 06:20" +%s', text)
        self.assertIn('[ "$wait" -gt 6300 ] && wait=6300', text)
        self.assertIn("timeout-minutes: 180", text)
        # The afternoon cron selects night only and waits until 12:30 after bank preparation.
        self.assertEqual(text.count("17 2 * * *"), 4)
        self.assertNotIn("0 2 * * *", text)
        self.assertIn('if [ "$SCHEDULE" = "17 2 * * *" ]; then slot=night; fi', text)
        self.assertIn('T11:17:00+09:00', text)
        afternoon = text.split("- name: Wait for the afternoon collection time", 1)[1].split("- name: Collect from netkeirin", 1)[0]
        self.assertIn("github.event.schedule == '17 2 * * *'", afternoon)
        self.assertIn('date -d "$TARGET_DATE 12:30" +%s', afternoon)
        self.assertIn('if [ "$wait" -gt 0 ]', afternoon)
        self.assertLess(text.index("- name: Fetch monthly bank versions"), text.index("- name: Wait for the afternoon collection time"))
        self.assertLess(text.index("- name: Wait for the afternoon collection time"), text.index("- name: Collect from netkeirin"))
        # netkeirin only; source pages never leave the runner (no artifacts, counts-only log).
        self.assertIn("python -m collection.netkeirin_collect", text)
        self.assertNotIn("main.py", text)
        self.assertNotIn("upload-artifact", text)
        self.assertIn("rm -rf raw out", text)
        # The key reaches only the write steps, and only for production runs.
        secret = "${{ steps.plan.outputs.production == 'true' && secrets.FIREBASE_SERVICE_ACCOUNT_JSON || '' }}"
        # Writes only in production runs; the monthly bank versions are read (never written) before scoring.
        # (gated: analysis, results, bank counts and the dashboard run record)
        self.assertEqual(text.count("secrets.FIREBASE_SERVICE_ACCOUNT_JSON"), 5)
        self.assertEqual(text.count(secret), 4)
        self.assertIn("python -m daily_ops.bank_store fetch-versions --out banks-v30", text)
        self.assertIn('if [ "$PRODUCTION" = true ]; then python -m daily_ops.bank_store put-counts', text)
        self.assertIn("steps.plan.outputs.venue == ''", text)  # counts only from full-day collections
        monthly = self.workflow("kr-v30-bank-monthly.yml")
        self.assertIn("vars.KR_V30_BANK_MONTHLY_ENABLED == 'true'", monthly)
        self.assertNotIn("KR_BANK_MONTHLY_ENABLED ==", monthly)  # the legacy Kdreams job stays off
        self.assertNotIn("upload-artifact", monthly)
        self.assertIn("rm -rf raw counts", monthly)
        self.assertEqual(monthly.count("put-counts --keep-existing"), 2)  # stored data first in seed and backfill
        self.assertIn("bank_store stored --date", monthly)
        self.assertIn("default: false", text)


FAKE_REQUESTS = '''
class RequestException(Exception):
    pass
class R:
    def __init__(self, url, content):
        self.url, self.content, self.status_code = url, content.encode(), 200
    def raise_for_status(self):
        pass
def get(url, timeout=None):
    if url.endswith("/kaisai/"):
        return R(url, '<a href="/a/racecard/01202612070100/">A</a><a href="/b/racecard/02202612070100/">B</a>')
    if "racecard/0220" in url:
        raise RequestException("card fail")
    if "racecard" in url:
        return R(url, '<a href="/a/racedetail/012026120701000001/">1</a>'
                      '<a href="/a/racedetail/012026120701000002/">2</a>')
    if url.endswith("0002/"):
        raise RequestException("detail fail")
    return R(url, "<table><tr><td>1</td></tr></table>")
'''


class CollectorPartialFailureTest(unittest.TestCase):
    def test_partial_failures_are_recorded_without_stopping(self):
        import os
        import subprocess
        import sys
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = root / "fake"
            fake.mkdir()
            (fake / "requests.py").write_text(FAKE_REQUESTS)
            (fake / "time.py").write_text("def sleep(_):\n    pass\n")
            work = root / "work"
            work.mkdir()
            env = dict(os.environ, PYTHONPATH=str(fake), TARGET_DATE="2026-12-07", PYTHONDONTWRITEBYTECODE="1")
            done = subprocess.run([sys.executable, str(Path(__file__).with_name("main.py"))], cwd=work, env=env,
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            status = json.loads((work / "collection_status.json").read_text())
            self.assertEqual((status["result"], status["card_errors"], status["detail_saved"],
                              status["detail_failed"]), ("partial", 1, 1, 1))
            manifest = json.loads((work / "detail_raw" / "manifest.json").read_text())
            self.assertEqual([m["status"] for m in manifest], ["raw_only_unverified", "error"])


SLOT_REQUESTS = '''
class RequestException(Exception):
    pass
class R:
    def __init__(self, url, content):
        self.url, self.content, self.status_code = url, content.encode(), 200
    def raise_for_status(self):
        pass
def page(start):
    return ('<div class="racecard_header"><dl class="time"><dt class="start">発走予定</dt><dd>' + start
            + '</dd></dl></div><table><tr><td>1</td></tr></table>')
def get(url, timeout=None):
    if url.endswith("/kaisai/"):
        return R(url, '<a href="/a/racecard/01202612070100/">A</a><a href="/b/racecard/02202612070100/">B</a>')
    if "racecard/" in url:
        code = url.split("racecard/")[1][:2]
        return R(url, "".join(f'<a href="/x/racedetail/{code}20261207010000{n:02d}/">{n}</a>' for n in (1, 2)))
    return R(url, page("08:45" if "racedetail/01" in url else "15:10"))
'''


class CollectorSlotTest(unittest.TestCase):
    def collect(self, slot):
        import os
        import subprocess
        import sys
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        fake = root / "fake"
        fake.mkdir()
        (fake / "requests.py").write_text(SLOT_REQUESTS)
        (fake / "time.py").write_text("def sleep(_):\n    pass\n")
        work = root / "work"
        work.mkdir()
        env = dict(os.environ, PYTHONPATH=str(fake), TARGET_DATE="2026-12-07", PYTHONDONTWRITEBYTECODE="1",
                   KR_SLOT=slot)
        done = subprocess.run([sys.executable, str(Path(__file__).with_name("main.py"))], cwd=work, env=env,
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        manifest = json.loads((work / "detail_raw" / "manifest.json").read_text())
        return json.loads((work / "collection_status.json").read_text()), manifest, sorted(
            p.name for p in (work / "detail_raw").glob("*.html"))

    def test_each_slot_collects_only_its_venues(self):
        status, manifest, pages = self.collect("night")
        self.assertEqual(status["venue_periods"], {"01202612070100": "day", "02202612070100": "night"})
        self.assertEqual((status["slot"], status["venues_outside_slot"], status["result"]), ("night", 1, "ok"))
        self.assertEqual([m["race_id"][:2] for m in manifest], ["02", "02"])
        self.assertEqual(pages, ["022026120701000001.html", "022026120701000002.html"])
        status, manifest, _ = self.collect("day")
        self.assertEqual([(m["race_id"][:2], m["period"]) for m in manifest], [("01", "day")] * 2)
        _, manifest, _ = self.collect("")
        self.assertEqual(len(manifest), 4)

    def test_period_rule(self):
        from daily_ops.periods import classify, in_slot
        self.assertEqual([classify(t) for t in ("08:30", "12:59", "13:00", "19:59", "20:00", "x")],
                         ["day", "day", "night", "night", "midnight", None])
        self.assertTrue(in_slot("midnight", "night") and in_slot(None, "day") and not in_slot("day", "night"))

    def test_explicit_label_wins_and_navigation_is_ignored(self):
        from bs4 import BeautifulSoup
        from daily_ops.periods import explicit
        page = lambda body: BeautifulSoup(body, "html.parser")
        self.assertEqual(explicit(page('<div class="raceinfo_contents-title">ミッドナイト</div>')), "midnight")
        self.assertEqual(explicit(page('<div class="raceinfo_contents">ナイター開催</div>')), "night")
        self.assertIsNone(explicit(page('<nav><a>ミッドナイト競輪</a></nav><div class="raceinfo">F1</div>')))
        self.assertIsNone(explicit(page('<div class="raceinfo">ナイター</div><div class="raceinfo">モーニング</div>')))


class ModelCatalogTest(unittest.TestCase):
    def test_pinned_catalog_matches_rules_and_names_seven_models(self):
        from daily_ops.catalog import load
        digest, models = load()
        self.assertRegex(digest, r"^[a-f0-9]{64}$")
        self.assertEqual(len(models), 7)
        self.assertEqual({m["catalog_sha256"] for m in models}, {digest})


if __name__ == "__main__":
    unittest.main()
