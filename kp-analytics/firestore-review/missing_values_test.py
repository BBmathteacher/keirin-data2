"""Schema 2 missing values: null with a recorded reason, distinct from a measured 0 (no Emulator needed)."""
import copy
import sys
import unittest
from pathlib import Path

from seven_public_adapter import check_riders
from validate_publication import STATS, validate_analysis

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from daily_ops.approve import riders as display_riders  # noqa: E402
from scoring.formal import feature  # noqa: E402


def capture(h_status="not_published", h_value=None, zero_b=True):
    features = {k: {"value": 1, "status": "ok"} for k in STATS}
    features.update(name={"value": "選手", "status": "ok"}, grade={"value": "A1", "status": "ok"},
                    H={"value": h_value, "status": h_status})
    if zero_b:
        features["B"] = {"value": 0, "status": "ok"}
    return [{"car_number": 1, "features": features, "capture_id": "c", "parser_version": "p"}]


def analysis(riders, version="2"):
    return {"schema_version": version, "publication_status": "approved_official_analysis_v1",
            "model": {"name": "a12_escape", "version": "1.0"}, "tickets": [], "lines": [{"cars": [1]}], "riders": riders,
            "breakdown": [{"label": "x", "points": 1}], "bank_adjustment": 0, "selection_reason": "理由"}


class MissingValueTest(unittest.TestCase):
    def test_scoring_reads_missing_as_none_and_measured_zero_as_zero(self):
        rows = capture()
        self.assertIsNone(feature(rows[0], "H"))
        self.assertEqual(feature(rows[0], "B"), 0)

    def test_display_riders_keep_reason_and_zero(self):
        rider = display_riders(capture())[0]
        self.assertIsNone(rider["stats"]["H"])
        self.assertEqual(rider["missing"], {"H": "not_published"})
        self.assertEqual(rider["stats"]["B"], 0)
        self.assertNotIn("missing", display_riders(capture("ok", 2))[0])
        with self.assertRaises(ValueError):  # an unknown state is never published
            display_riders(capture(None))

    def test_schema_accepts_reasoned_gaps_only(self):
        rider = display_riders(capture())[0]
        second = dict(copy.deepcopy(rider), car_number=2)
        data = analysis([rider, second])
        data["lines"] = [{"cars": [1, 2]}]
        data["tickets"] = [{"kind": "ワイド", "cars": [1, 2]}]
        validate_analysis(data)
        for broken in (
                lambda d: d["riders"][0].pop("missing"),                      # null without a reason
                lambda d: d["riders"][0]["stats"].__setitem__("H", 0),        # number with a reason
                lambda d: d["riders"][0]["missing"].__setitem__("H", "zero"),  # unknown reason
                lambda d: d.__setitem__("schema_version", "1")):             # schema 1 has no gaps
            changed = copy.deepcopy(data)
            broken(changed)
            with self.assertRaises(ValueError):
                validate_analysis(changed)

    def test_adapter_requires_the_capture_reason(self):
        rows = capture()
        rider = display_riders(rows)[0]
        check_riders(rows, {"riders": [rider]})
        wrong = copy.deepcopy(rider)
        wrong["missing"]["H"] = "failed"
        with self.assertRaises(ValueError):
            check_riders(rows, {"riders": [wrong]})
        filled = copy.deepcopy(rider)
        filled["stats"]["H"], _ = 0, filled.pop("missing")
        with self.assertRaises(ValueError):  # a gap is never published as 0
            check_riders(rows, {"riders": [filled]})


if __name__ == "__main__":
    unittest.main()
