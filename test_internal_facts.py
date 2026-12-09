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
        draft = {"races": [{"venue_code": "45", "race_number": 6, "capture_id": "c6", "venue_name": None}],
                 "unscored": [{"venue_code": "45", "race_number": 7, "capture_id": "c7"},
                              {"venue_code": "45", "race_number": 8, "capture_id": None}]}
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


if __name__ == "__main__":
    unittest.main()
