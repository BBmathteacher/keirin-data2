"""Schema 2 missing values: null with a recorded reason, distinct from a measured 0 (no Emulator needed)."""
import copy
import sys
import unittest
from pathlib import Path

from seven_public_adapter import check_riders
from validate_publication import STATS, validate_analysis

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scoring.formal import feature  # noqa: E402


def display_riders(rows):
    """The display rider daily_ops.approve builds for a capture with H not published (fixed copy here:
    daily_ops needs bs4, which this Emulator job does not install; test_missing_values.py checks it)."""
    out = []
    for row in rows:
        f = row["features"]
        rider = {"car_number": row["car_number"], "name": f["name"]["value"], "grade": f["grade"]["value"],
                 "stats": {k: f[k]["value"] if f[k]["status"] == "ok" else None for k in sorted(STATS)}}
        if any(f[k]["status"] != "ok" for k in STATS):
            rider["missing"] = {k: f[k]["status"] for k in sorted(STATS) if f[k]["status"] != "ok"}
        out.append(rider)
    return out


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
