import csv
from fractions import Fraction
from pathlib import Path
import unittest

from scoring.seven.metrics import MODELS, normalize_score
from scoring.seven.ranks import ORDER, POLICY, aggregate, load, rank_of

EVIDENCE = Path(__file__).parent / "scoring" / "seven" / "evidence"


def read(name):
    with (EVIDENCE / name).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


class RankPolicyTest(unittest.TestCase):
    def test_boundaries_on_exact_value(self):
        cases = {"100": "SS", "80": "SS", "79.996": "S", "75": "S", "74.99": "A", "70": "A",
                 "69.999": "B", "60": "B", "59.999": "ランク外", "0": "ランク外"}
        for value, rank in cases.items():
            with self.subTest(value=value):
                self.assertEqual(rank_of(Fraction(value)), rank)
        self.assertIsNone(rank_of(None))  # unscored is not a rank
        self.assertIsNone(rank_of(""))
        with self.assertRaises(ValueError):
            rank_of(Fraction(101))

    def test_shared_by_all_seven_models_through_the_conversion(self):
        self.assertEqual(set(POLICY["applies_to"]), set(MODELS))
        for model, maximum in MODELS.items():
            ranks = [rank_of(normalize_score(model, score)) for score in range(maximum + 1)]
            for label, minimum in (("SS", 80), ("S", 75), ("A", 70), ("B", 60)):
                first = min(s for s in range(maximum + 1) if Fraction(100 * s, maximum) >= minimum)
                self.assertEqual(ranks[first], label, model)
                self.assertNotEqual(ranks[first - 1], label, model)
            self.assertEqual(ranks[0], "ランク外")
            self.assertEqual(ranks[maximum], "SS")

    def test_policy_is_provisional_and_validated(self):
        self.assertEqual(POLICY["status"], "provisional")
        self.assertEqual(ORDER, ["SS", "S", "A", "B", "ランク外"])
        bad = Path(self.id().replace(".", "_") + ".json")
        try:
            bad.write_text('{"ranks":[{"rank":"SS","minimum":78}],"applies_to":[],"outside":"x"}', encoding="utf-8")
            with self.assertRaises(ValueError):
                load(bad)
        finally:
            bad.unlink()

    def test_rank_totals_are_exact_sums_of_five_point_bands(self):
        bands, tickets = read("bands.csv"), read("tickets.csv")
        by_rank, rank_tickets = aggregate(bands, tickets)
        spans = {"SS": range(16, 20), "S": [15], "A": [14], "B": [12, 13], "ランク外": range(0, 12)}
        for row in by_rank:
            expected = sum(int(b["scored"]) for b in bands
                           if b["group"] == row["group"] and int(b["band"]) in spans[row["rank"]])
            self.assertEqual(row["scored"], expected, row)
        for group in {b["group"] for b in bands}:
            self.assertEqual(sum(r["scored"] for r in by_rank if r["group"] == group),
                             sum(int(b["scored"]) for b in bands if b["group"] == group))
        self.assertEqual(sum(r["valid"] for r in rank_tickets), sum(int(t["valid"]) for t in tickets))
        self.assertEqual(sum(r["stake_yen"] for r in rank_tickets), sum(int(t["stake_yen"]) for t in tickets))


if __name__ == "__main__":
    unittest.main()
