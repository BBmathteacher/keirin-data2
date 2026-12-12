"""Internal document rows carry venue name, grade, period and capture time for every race (synthetic)."""
import json
from pathlib import Path
import tempfile
import unittest

from daily_ops import run
from daily_ops.approve import race_facts


def snapshot(number, capture, grades, captured="2026-12-09T14:02:04+00:00"):
    return [{"race_date": "2026-12-09", "venue_code": "45", "race_number": str(number), "capture_id": capture,
             "car_number": n, "captured_at": captured, "scheduled_start_at": "2026-12-09T14:30:00+00:00",
             "source_sha256": "0" * 64, "features": {"grade": {"status": "observed", "value": g}}}
            for n, g in enumerate(grades, 1)]


class Facts(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        root = Path(self.folder.name)
        self.prerace, self.raw = root / "pre", root / "raw"
        (self.prerace / "normalized" / "x").mkdir(parents=True)
        rows = snapshot(6, "c6", ["A2", "A1", "A1"]) + snapshot(7, "c7", ["A1", None])
        (self.prerace / "normalized" / "x" / "pre_race_snapshot.json").write_text(json.dumps(rows))
        (self.raw / "detail_raw").mkdir(parents=True)
        (self.raw / "detail_raw" / "manifest.json").write_text(json.dumps([
            {"race_id": "45202612090106", "source": "https://keirin.netkeiba.com/race/entry/", "period": "midnight"}]))
        start = {"scheduled_start_at": "2026-12-09T14:30:00+00:00"}
        draft = {"races": [start | {"venue_code": "45", "race_number": 6, "capture_id": "c6", "venue_name": None}],
                 "unscored": [start | {"venue_code": "45", "race_number": 7, "capture_id": "c7"},
                              start | {"venue_code": "45", "race_number": 8, "capture_id": None}]}
        self.draft = root / "draft.json"
        self.draft.write_text(json.dumps(draft))
        self.out = root / "out"

    def tearDown(self):
        self.folder.cleanup()

    def test_facts_come_from_the_capture_and_tables(self):
        facts = race_facts(self.prerace, self.raw)
        self.assertEqual(facts[("45", 6, "c6")], {"venue_name": "豊橋", "grade": "A1・A2", "period": "midnight",
                                                  "captured_at": "2026-12-09T14:02:04+00:00"})
        self.assertIsNone(facts[("45", 7, "c7")]["grade"])  # a missing grade stays missing

    def test_internal_stage_writes_every_race_with_its_facts(self):
        calls = []
        runner = lambda command, **kw: calls.append(command) or type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        args = type("A", (), {"draft": self.draft, "out": self.out, "prerace": self.prerace, "raw_dir": self.raw,
                              "production": False, "emulator": False})()
        run.internal(args, runner)
        data = json.loads((self.out / "internal-draft.json").read_text(encoding="utf-8"))
        six, seven, eight = data["races"][0], *data["unscored"]
        self.assertEqual((six["venue_name"], six["period"]), ("豊橋", "midnight"))
        self.assertEqual((seven["venue_name"], seven["captured_at"]), ("豊橋", "2026-12-09T14:02:04+00:00"))
        self.assertIsNone(eight["venue_name"])  # no capture: nothing is guessed
        self.assertIn(str(self.out / "internal-draft.json"), calls[0])
        # Source detail of every captured race goes to its own administrator-only store.
        self.assertIn("source_detail_store.py", " ".join(calls[1]))
        sources = json.loads((self.out / "source-detail.json").read_text(encoding="utf-8"))["races"]
        self.assertEqual([r["race_number"] for r in sources], [6, 7])
        self.assertEqual(sources[0]["riders_status"], "missing_rider_feature")  # synthetic rows lack names
        self.assertIsNone(sources[0]["riders"])
        # No scoring output: no breakdown is made up, unscored rows keep an empty missing list.
        self.assertIsNone(six["internal_analysis"])
        self.assertEqual(seven["missing_items"], [])

    def test_source_detail_carries_the_same_capture_contest_annotation(self):
        from daily_ops.approve import source_details
        notes = {"c6": {"capture_id": "c6", "contest": True,
                        "evidence": "v: 発走前原本から自動抽出。ジカ競り=明示記載「ジカ」"},
                 "other": {"capture_id": "other", "contest": False, "evidence": "ジカ競り=記載なし"}}
        (self.prerace / "annotations").mkdir()
        (self.prerace / "annotations" / "a12.json").write_text(json.dumps(notes, ensure_ascii=False))
        details = source_details(self.prerace, self.raw)
        self.assertEqual((details[("45", 6, "c6")]["contest"], details[("45", 6, "c6")]["contest_basis"]),
                         (True, "明示記載「ジカ」"))
        # No annotation of this capture: unconfirmed, never borrowed from another capture.
        self.assertEqual((details[("45", 7, "c7")]["contest"], details[("45", 7, "c7")]["contest_basis"]), (None, None))


class InternalRows(unittest.TestCase):
    def test_rows_carry_engine_breakdown_or_reason(self):
        import sys
        sys.path.insert(0, str(Path(__file__).parent / "kp-analytics" / "firestore-review"))
        from internal_store import rows_from_draft
        analysis = {"model": {"name": "a12_sashi", "version": "3.0"}, "breakdown": [{"label": "x", "points": 52}],
                    "bank_adjustment": 0, "pair": [1, 2], "score_100": 47.27}
        common = {"venue_code": "36", "scheduled_start_at": "2026-12-10T02:00:00+00:00", "capture_id": "c"}
        draft = {"races": [common | {"race_number": 1, "score": "52", "rank_proposed": "ランク外",
                                     "score_100_display": "47.27", "cutoff": "x", "rank_policy": "p",
                                     "model_id": "a12_sashi", "internal_analysis": analysis}],
                 "unscored": [common | {"race_number": 5, "status": "unscored", "reason": "race_type_unknown",
                                        "missing_items": ["line"]}]}
        scored, unscored = rows_from_draft(draft)
        self.assertEqual(scored["analysis"], analysis)
        self.assertEqual(unscored["scoring"], {"status": "unscored", "reason": "race_type_unknown", "missing": ["line"]})
        self.assertNotIn("analysis", unscored)

    def test_source_detail_document_rules(self):
        import sys
        sys.path.insert(0, str(Path(__file__).parent / "kp-analytics" / "firestore-review"))
        from source_detail_store import FIELDS, validate
        row = dict.fromkeys(FIELDS) | {"venue_code": "36", "race_number": 1, "lines": [{"cars": [1, 2]}]}
        document = {"schema_version": "1", "publication_status": "source_detail_v1", "race_date": "2026-12-10",
                    "races": [row], "race_keys": []}
        validate(document)
        validate(document | {"races": [row | {"contest": False, "contest_basis": "記載なし"}]})
        for bad in ([row, row], [row | {"lines": [[1, 2]]}], [row | {"extra": 1}],
                    [row | {"contest": "yes", "contest_basis": None}], [row | {"contest": True}]):
            self.assertRaises((ValueError, TypeError, KeyError), validate, document | {"races": bad})


if __name__ == "__main__":
    unittest.main()
