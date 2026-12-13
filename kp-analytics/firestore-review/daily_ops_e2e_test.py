"""STEP 5: daily operations end to end in the demo Firestore Emulator, with synthetic test data.

Approved review -> public projection -> approval of the exact file -> Emulator write ->
anonymous read -> race card on phone, tablet and PC. Also checks the approval gate,
partial input failures, measured zero and duplicate prevention.
Run inside `firebase emulators:exec` (see kr-analytics-offline-ci.yml).
"""
import csv
from datetime import timedelta
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

from internal_store import InternalEmulator
from publish_official import Emulator, stamp, unwire, utc_now
from validate_publication import STATS, TOKYO

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent.parent))
import ui_test  # noqa: E402
from daily_ops import run as ops  # noqa: E402

CATALOG = "3" * 64
WIDTHS = {"phone": 390, "tablet": 768, "pc": 1280}


def csv_bytes(rows):
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode()


def build(root):
    """Challenge races: 1 complete SS (96/120 = 80), 2 lacks a pre-race feature, 3 complete rank-outside (0)."""
    now = utc_now()
    start = now + timedelta(days=40)
    day = start.astimezone(TOKYO).date().isoformat()
    captured, cutoff, scored = (stamp(now - timedelta(minutes=m)) for m in (5, 4.5, 4))
    finals, normalized, races, snapshots = [], [], [], []
    for number, complete, raw, exact, shown, rank in ((1, True, 96, "80", "80.00", "SS"),
                                                      (2, False, 96, "80", "80.00", "SS"),
                                                      (3, True, 0, "0", "0.00", "ランク外")):
        capture, source = f"{number}" * 64, f"{number + 4}" * 64
        ids = dict(race_date=day, venue_code="28", race_number=number, capture_id=capture,
                   model_id="challenge", model_version="2.2")
        final = ids | dict(group="all_final", status="scored", adopted_models='["challenge"]', lead=1, partner=2,
                           cutoff=cutoff, scheduled_start_at=stamp(start), score=raw)
        finals.append(final)
        normalized.append(final | dict(group="challenge", model_maximum=120, conversion_version="1.0",
                                       normalized_exact=exact, normalized_display=shown))
        riders = [dict(car_number=car, grade="A3", name=f"検証選手{car}", stats={f: 0 for f in STATS})
                  for car in (1, 2)]
        for rider in riders:
            features = {f: dict(status="ok", value=v)
                        for f, v in (rider["stats"] | {"name": rider["name"], "grade": rider["grade"]}).items()}
            if not complete and rider["car_number"] == 2:
                features["H"] = dict(status="missing", value=None)  # missing is never replaced by 0
            snapshots.append(dict(race_date=day, venue_code="28", race_number=number, capture_id=capture,
                                  source_sha256=source, captured_at=captured, scheduled_start_at=stamp(start),
                                  car_number=rider["car_number"], record_type="pre_race_snapshot",
                                  eligibility="verified_pre_race", features=features))
        races.append(ids | dict(source_sha256=source, catalog_sha256=CATALOG, venue_name="検証場", grade="A3",
                                period="day", rank=rank, scored_at=scored,
                                display=dict(riders=riders, lines=[{"cars": [1, 2]}],
                                             tickets=[{"kind": "ワイド", "cars": [1, 2]}],
                                             breakdown=[{"label": "検証用", "points": raw}], bank_adjustment=0,
                                             selection_reason="検証用の承認済み理由")))
    report = root / "scores"
    report.mkdir()
    (report / "final_races.csv").write_bytes(csv_bytes(finals))
    (report / "normalized.csv").write_bytes(csv_bytes(normalized))
    snap = root / "normalized" / day / "28"
    snap.mkdir(parents=True)
    (snap / "pre_race_snapshot.json").write_text(json.dumps(snapshots, ensure_ascii=False), encoding="utf-8")
    models = [{"name": "challenge", "version": "2.2", "catalog_sha256": CATALOG}]
    reviewed = dict(source_mode="strict", final_sha256=sha256((report / "final_races.csv").read_bytes()).hexdigest(),
                    normalized_sha256=sha256((report / "normalized.csv").read_bytes()).hexdigest(),
                    races=races, approved_models=models)
    (root / "approved-review.json").write_text(json.dumps(reviewed, ensure_ascii=False), encoding="utf-8")
    return day, models


def publish(root, name, approval=None):
    args = SimpleNamespace(scores=root / "scores", snapshots=root / "normalized", reviewed=root / "approved-review.json",
                           approval=approval, emulator=approval is not None, out=root / name)
    code = ops.publish(args)
    return code, json.loads((args.out / "status.json").read_text(encoding="utf-8"))


class DailyOperationsEmulator(unittest.TestCase):
    def test_approved_projection_reaches_every_screen_once(self):
        store = Emulator()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            day, models = build(root)

            # 1. Without an approval ledger the run stops after the projection.
            code, status = publish(root, "projection")
            self.assertEqual((code, status["result"]), (0, "awaiting_approval"))
            adapt = next(s for s in status["stages"] if s["stage"] == "adapt")
            audit = json.loads(adapt["stdout"])
            self.assertEqual((audit["converted"], audit["excluded"]), (2, {"missing pre-race feature:H": 1}))
            self.assertEqual(store.get(day, anonymous=True)[0], 404)

            # 2. The approver signs the exact projection; the Emulator receives it.
            approval = root / "approval.json"
            approval.write_text(json.dumps({"artifact_sha256": status["public_export_sha256"],
                                            "approved_models": models}), encoding="utf-8")
            code, status = publish(root, "publish", approval)
            self.assertEqual((code, status["result"]), (0, "ok"), status)
            report = json.loads((root / "publish" / "publish-report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["published"], 1)
            self.assertEqual(report["counts_by_reason"].get("internal_only_rank"), 1)  # rank-outside stays internal

            http, body = store.get(day, anonymous=True)
            self.assertEqual(http, 200)
            document = unwire({"mapValue": {"fields": body["fields"]}})
            race, = document["races"]
            self.assertEqual((race["race_number"], race["scoring"]["score"], race["scoring"]["rank"]), (1, 96, "SS"))

            # 3. Re-running the same approved batch does not add or overwrite rows.
            code, status = publish(root, "again", approval)
            again = json.loads((root / "again" / "publish-report.json").read_text(encoding="utf-8"))
            self.assertEqual(again["published"], 0)
            http, body = store.get(day, anonymous=True)
            self.assertEqual(len(unwire({"mapValue": {"fields": body["fields"]}})["races"]), 1)

            # 4. Phone, tablet and PC show the card with the measured zero and no horizontal overflow.
            ui_test.UI.setUpClass()
            try:
                case = ui_test.UI()
                try:
                    for name, width in WIDTHS.items():
                        with self.subTest(screen=name):
                            page = case.open_app(analysis=True, day=day, width=width, emulator_reader=lambda d: document)
                            ui_test.expect(page.locator(".race-card")).to_have_count(1)

                            ui_test.expect(page.get_by_text("80 / 100")).to_be_visible()
                            overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                            self.assertLessEqual(overflow, 0)
                            page.locator(".race-open").click()
                            ui_test.expect(page.locator(".race-detail .original-score")).to_have_text("96")
                            ui_test.expect(page.locator(".race-detail").get_by_text("検証用の承認済み理由")).to_be_visible()
                finally:
                    case.doCleanups()
            finally:
                ui_test.UI.tearDownClass()

    def test_internal_document_keeps_every_race_for_admins_only(self):
        start = utc_now() + timedelta(days=41)
        day = start.astimezone(TOKYO).date().isoformat()
        common = dict(race_date=day, venue_code="27", scheduled_start_at=stamp(start),
                      cutoff=stamp(utc_now() - timedelta(minutes=4)), model_id="challenge")
        draft = {"races": [common | dict(race_number=1, capture_id="a" * 64, score="96", rank_proposed="SS",
                                         score_100_display="80.00", rank_policy="provisional-2026-12-07"),
                           common | dict(race_number=2, capture_id="b" * 64, score="0", rank_proposed="ランク外",
                                         score_100_display="0.00", rank_policy="provisional-2026-12-07")],
                 "unscored": [common | dict(race_number=3, capture_id="c" * 64, status="unscored",
                                            reason="race phase not confirmed")]}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "draft.json").write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
            for name, expected in (("first", "stored"), ("again", "already_stored")):
                args = SimpleNamespace(draft=root / "draft.json", out=root / name, emulator=True)
                self.assertEqual(ops.internal(args), 0)
                report = json.loads((root / name / "internal-report.json").read_text(encoding="utf-8"))
                self.assertEqual({row["reason"] for row in report["rows"]}, {expected})
        store = InternalEmulator()
        self.assertEqual(store.get(day, anonymous=True)[0], 403)  # viewers cannot read internal data
        code, body = store.get(day)
        self.assertEqual(code, 200)
        races = unwire({"mapValue": {"fields": body["fields"]}})["races"]
        self.assertEqual([(r["race_number"], r["scoring"]["status"], r["scoring"].get("rank"), r["scoring"].get("score"))
                          for r in races],
                         [(1, "internal_scored", "SS", 96), (2, "internal_scored", "ランク外", 0), (3, "unscored", None, None)])
        self.assertEqual(Emulator().get(day, anonymous=True)[0], 404)  # nothing leaked into the public document

    def test_unapproved_draft_cannot_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build(root)
            reviewed = json.loads((root / "approved-review.json").read_text(encoding="utf-8"))
            for race in reviewed["races"]:
                race.update({name: None for name in ops.APPROVAL_ONLY})
            (root / "approved-review.json").write_text(json.dumps(reviewed), encoding="utf-8")
            _, status = publish(root, "draft")
            audit = json.loads(next(s for s in status["stages"] if s["stage"] == "adapt")["stdout"])
            self.assertEqual(audit["converted"], 0)


if __name__ == "__main__":
    unittest.main()
