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
    """Two challenge races: race 1 is complete (raw score 0), race 2 lacks one pre-race feature."""
    now = utc_now()
    start = now + timedelta(days=40)
    day = start.astimezone(TOKYO).date().isoformat()
    captured, cutoff, scored = (stamp(now - timedelta(minutes=m)) for m in (5, 4.5, 4))
    finals, normalized, races, snapshots = [], [], [], []
    for number, complete in ((1, True), (2, False)):
        capture, source = f"{number}" * 64, f"{number + 4}" * 64
        ids = dict(race_date=day, venue_code="28", race_number=number, capture_id=capture,
                   model_id="challenge", model_version="2.2")
        final = ids | dict(group="all_final", status="scored", adopted_models='["challenge"]', lead=1, partner=2,
                           cutoff=cutoff, scheduled_start_at=stamp(start), score=0)
        finals.append(final)
        normalized.append(final | dict(group="challenge", model_maximum=120, conversion_version="1.0",
                                       normalized_exact="0", normalized_display="0.00"))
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
                                period="day", rank="ランク外", scored_at=scored,
                                display=dict(riders=riders, lines=[{"cars": [1, 2]}],
                                             tickets=[{"kind": "ワイド", "cars": [1, 2]}],
                                             breakdown=[{"label": "検証用", "points": 0}], bank_adjustment=0,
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
            self.assertEqual((audit["converted"], audit["excluded"]), (1, {"missing pre-race feature:H": 1}))
            self.assertEqual(store.get(day, anonymous=True)[0], 404)

            # 2. The approver signs the exact projection; the Emulator receives it.
            approval = root / "approval.json"
            approval.write_text(json.dumps({"artifact_sha256": status["public_export_sha256"],
                                            "approved_models": models}), encoding="utf-8")
            code, status = publish(root, "publish", approval)
            self.assertEqual((code, status["result"]), (0, "ok"), status)
            report = json.loads((root / "publish" / "publish-report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["published"], 1)

            http, body = store.get(day, anonymous=True)
            self.assertEqual(http, 200)
            document = unwire({"mapValue": {"fields": body["fields"]}})
            race, = document["races"]
            self.assertEqual((race["race_number"], race["scoring"]["score"]), (1, 0))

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
                            ui_test.expect(page.locator(".original-score")).to_have_text("0")
                            ui_test.expect(page.get_by_text("0 / 100")).to_be_visible()
                            overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                            self.assertLessEqual(overflow, 0)
                            page.locator(".race-open").click()
                            ui_test.expect(page.locator(".race-detail").get_by_text("検証用の承認済み理由")).to_be_visible()
                finally:
                    case.doCleanups()
            finally:
                ui_test.UI.tearDownClass()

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
