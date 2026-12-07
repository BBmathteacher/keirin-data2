"""Automatic approval builds missing rider stats as null with the capture's reason (schema 2)."""
import unittest

from daily_ops.approve import STATS, riders


def capture(h_status="not_published", h_value=None):
    features = {k: {"value": 1, "status": "ok"} for k in STATS}
    features.update(name={"value": "選手", "status": "ok"}, grade={"value": "A1", "status": "ok"},
                    H={"value": h_value, "status": h_status}, B={"value": 0, "status": "ok"})
    return [{"car_number": 1, "features": features}]


class DisplayRidersTest(unittest.TestCase):
    def test_gap_keeps_reason_and_measured_zero_stays_zero(self):
        rider = riders(capture())[0]
        self.assertIsNone(rider["stats"]["H"])
        self.assertEqual(rider["missing"], {"H": "not_published"})
        self.assertEqual(rider["stats"]["B"], 0)
        self.assertNotIn("missing", riders(capture("ok", 2))[0])

    def test_unknown_state_or_missing_name_is_not_published(self):
        with self.assertRaises(ValueError):
            riders(capture(None))
        rows = capture()
        rows[0]["features"]["name"] = {"value": None, "status": "not_published"}
        with self.assertRaises(ValueError):
            riders(rows)


if __name__ == "__main__":
    unittest.main()
