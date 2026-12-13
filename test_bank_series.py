"""Bank series: the time-consistent series uses the engine's own version choice; the sensitivity series uses a
flagged in-memory research copy that the production registry never returns."""
import unittest
from pathlib import Path

from backtest import bank_series
from scoring.v30.banks import bank_item, load_registry

ROOT = Path(__file__).resolve().parent


def context(day, cutoff, venue):
    return {"race_date": day, "cutoff": cutoff, "venue_code": venue}


class Series(unittest.TestCase):
    def setUp(self):
        self.real = load_registry()
        self.venue = next(iter(self.real[0]["methods"]["escape"]))

    def test_production_registry_is_unchanged(self):
        self.assertTrue(self.real)
        for version in load_registry():
            self.assertNotIn("research_only", version)
            self.assertNotEqual(version["period_end"], bank_series.RESEARCH_PERIOD_END)

    def test_research_copy_is_flagged_and_only_moves_the_period_end(self):
        copy = bank_series.research_registry(1)
        self.assertEqual(len(copy), len(self.real))
        for version, original in zip(copy, self.real):
            self.assertTrue(version["research_only"])
            self.assertEqual(version["observed_period_end"], original["period_end"])
            self.assertEqual(version["available_at"], original["available_at"])
            self.assertEqual({k: v for k, v in version.items() if k not in ("period_end", "research_only",
                                                                             "observed_period_end", "scale", "methods")},
                             {k: v for k, v in original.items() if k not in ("period_end", "methods")})
        self.assertEqual(bank_series.research_registry(None), [])

    def test_time_consistent_choice_is_the_engines(self):
        # November race: the only version is observed through 11-30, so the engine uses none.
        nov = bank_item(context("2026-11-20", "2026-11-20T15:59:59+09:00", self.venue), self.real, "escape")
        self.assertEqual(nov["condition"], "bank_unavailable_at_cutoff")
        # December race before the version was available: none; after: the 2026-12 version.
        before = bank_item(context("2026-12-05", "2026-12-05T15:59:59+09:00", self.venue), self.real, "escape")
        after = bank_item(context("2026-12-06", "2026-12-06T15:59:59+09:00", self.venue), self.real, "escape")
        self.assertEqual(before["condition"], "bank_unavailable_at_cutoff")
        self.assertEqual(after["condition"], "escape ratio competition rank")

    def test_sensitivity_applies_the_research_copy_only(self):
        copy = bank_series.research_registry(1)
        item = bank_item(context("2026-11-20", "2026-11-20T15:59:59+09:00", self.venue), copy, "escape",
                         research_bank_cutoff="2026-12-13T12:00:00+09:00")
        self.assertEqual(item["condition"], "escape ratio competition rank")
        # Without the research cutoff the engine's availability check still refuses it.
        refused = bank_item(context("2026-11-20", "2026-11-20T15:59:59+09:00", self.venue), copy, "escape")
        self.assertEqual(refused["condition"], "bank_unavailable_at_cutoff")

    def test_series_are_labeled(self):
        self.assertFalse(bank_series.SERIES["timeline"]["future_information"])
        self.assertTrue(bank_series.SERIES["sensitivity"]["future_information"])
        self.assertIn("未来情報", bank_series.SERIES["sensitivity"]["rule"])

    def test_no_production_path_uses_the_research_copy(self):
        words = ("bank_series", "research_registry", "RESEARCH_PERIOD_END", "research_only")
        for folder in ("daily_ops", "scoring", "collection"):
            for path in (ROOT / folder).rglob("*.py"):
                text = path.read_text(encoding="utf-8")
                for word in words:
                    self.assertNotIn(word, text, f"{path.relative_to(ROOT)} mentions {word}")
        for path in (ROOT / ".github" / "workflows").glob("kr-*.yml"):
            if path.name == "kr-research-stats-save.yml":
                continue
            self.assertNotIn("bank_series", path.read_text(encoding="utf-8"), path.name)


if __name__ == "__main__":
    unittest.main()
