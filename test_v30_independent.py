"""Independent checks of Ver.3.0 against the written specification (docs/scoring-v3.0.md).

These tests read the specification text itself and compare it with every implementation that uses the
same numbers (rules, model table, catalog, rank policy, bank points, display adapters). They do not reuse
the engine's own tables as expectations.
"""
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).parent
SPEC = (ROOT / "docs" / "scoring-v3.0.md").read_text(encoding="utf-8")


def spec_maxima():
    found = {}
    for line in SPEC.split("## 1. 満点")[1].split("##")[0].splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) == 7 and cells[-1].isdigit():
            parts = list(map(int, cells[1:]))
            assert sum(parts[:-1]) == parts[-1], line  # the row adds up
            for model in re.findall(r"（([a-z0-9_]+)）", cells[0]) + re.findall(r"・\S+（([a-z0-9_]+)）", cells[0]):
                found[model] = parts[-1]
    return found


def spec_ranks():
    sentence = re.search(r"SS (\d+)以上、S (\d+)以上、A (\d+)以上、B (\d+)以上", SPEC)
    return dict(zip(("SS", "S", "A", "B"), map(int, sentence.groups())))


def spec_bank_points(rank):
    table = [(1, 3, 15), (4, 6, 12), (7, 9, 9), (10, 12, 6), (13, 15, 3), (16, 29, 0), (30, 34, -5), (35, 39, -10)]
    text = SPEC.split("## 4. バンク補正")[1]
    for low, high, points in table:  # each band is written in the specification
        assert f"{low}〜{high}位{points:+d}".replace("+0", "0").replace("-", "−") in text or (low == 35 and "35位以下−10" in text)
    for low, high, points in table:
        if low <= rank <= high:
            return points
    return -10  # 40位以下も−10 (2026-12-09)


class Specification(unittest.TestCase):
    def test_maxima_agree_everywhere(self):
        expected = spec_maxima()
        self.assertEqual(len(expected), 7)
        rules = json.loads((ROOT / "scoring" / "v30" / "rules.json").read_text(encoding="utf-8"))["maxima"]
        catalog = json.loads((ROOT / "scoring" / "seven" / "model_catalog.json").read_text(encoding="utf-8"))
        from scoring.seven.models import CURRENT_VERSION, maximum
        self.assertEqual(CURRENT_VERSION, "3.0")
        self.assertEqual(rules, expected)
        self.assertEqual({m: maximum(m) for m in expected}, expected)
        self.assertEqual({m["name"]: m["maximum"] for m in catalog["models"] if m["version"] == "3.0"}, expected)

    def test_scoring_files_are_the_pinned_ver_3_0_files(self):
        catalog = json.loads((ROOT / "scoring" / "seven" / "model_catalog.json").read_text(encoding="utf-8"))
        for path, digest in catalog["files"].items():
            self.assertEqual(sha256((ROOT / path).read_bytes()).hexdigest(), digest, path)

    def test_every_raw_score_gets_the_specified_rank_from_the_exact_fraction(self):
        from scoring.seven.ranks import rank_of
        thresholds = spec_ranks()
        self.assertEqual(thresholds, {"SS": 80, "S": 75, "A": 70, "B": 60})
        for model, top in spec_maxima().items():
            for raw in range(0, top + 1):
                value = Fraction(raw * 100, top)
                expected = next((r for r, low in thresholds.items() if value >= low), "ランク外")
                self.assertEqual(rank_of(value), expected, (model, raw))
        # The administrator's 2026-12-09 example: 77 / 105 = 73.33 (A, a12_makuri).
        self.assertEqual(rank_of(Fraction(77 * 100, 105)), "A")
        self.assertEqual(round(float(Fraction(77 * 100, 105)), 2), 73.33)

    def test_bank_points_follow_the_written_bands_including_rank_40_and_below(self):
        from scoring.v30.banks import points_for
        for rank in range(1, 60):
            self.assertEqual(points_for(rank), spec_bank_points(rank), rank)


class MissingIsNotZero(unittest.TestCase):
    def test_display_riders_keep_measured_zero_and_missing_with_reason(self):
        from daily_ops.approve import STATS, riders
        features = {k: {"status": "ok", "value": 0} for k in STATS}
        features |= {"name": {"status": "ok", "value": "選手"}, "grade": {"status": "ok", "value": "A1"},
                     "win": {"status": "not_published", "value": None}}
        rider, = riders([{"car_number": 1, "features": features}])
        self.assertEqual(rider["stats"]["escape"], 0)
        self.assertIsNone(rider["stats"]["win"])
        self.assertEqual(rider["missing"], {"win": "not_published"})
        broken = features | {"top3": {"status": "ok", "value": None}}
        with self.assertRaises(ValueError):  # a missing value without a recorded reason is never shown as 0
            riders([{"car_number": 1, "features": broken}])


if __name__ == "__main__":
    unittest.main()
