"""Read-only Ver.3.0 day check (synthetic stored documents)."""
import copy
import unittest

from daily_ops import v30_check
from scoring.v30 import oracle


def race(venue="27", number=5, model="a12_makuri", score=80, bank=None):
    reference = oracle.bank_reference(v30_check.CSV)
    points = reference[v30_check.method_of(model)][venue][1] if bank is None else bank
    entries = [{"label": "バンク補正", "points": points}, {"label": "先頭", "points": score - points}]
    _, shown = v30_check.hundred(score, 105)
    return {"venue_code": venue, "race_number": number, "captured_at": "2026-12-10T10:00:00Z",
            "scoring": {"status": "official_scored", "score": score, "rank": "S", "scored_at": "2026-12-10T10:05:00Z"},
            "analysis": {"model": {"name": model, "version": "3.0"}, "breakdown": entries, "bank_adjustment": points,
                         "score_100": shown}}


def documents(races):
    public = {"race_date": "2026-12-10", "races": races,
              "race_keys": [{"venue_code": r["venue_code"], "race_number": r["race_number"]} for r in races]}
    internal = {"races": [{"venue_code": r["venue_code"], "race_number": r["race_number"],
                           "model_id": r["analysis"]["model"]["name"],
                           "scoring": {"status": "internal_scored", "score": r["scoring"]["score"],
                                       "rank": r["scoring"]["rank"]}} for r in races] +
                [{"venue_code": "27", "race_number": 1, "scoring": {"status": "unscored", "reason": "x"}}]}
    return public, internal


class Check(unittest.TestCase):
    def test_consistent_day_passes(self):
        report = v30_check.check(*documents([race()]), "2026-12-10")
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["bank_versions"], {"2026-12-men": 1})

    def test_wrong_bank_rank_and_missing_internal_are_reported(self):
        wrong = race(bank=15 if oracle.bank_reference(v30_check.CSV)["makuri"]["27"][1] != 15 else 12)
        public, internal = documents([wrong])
        report = v30_check.check(public, internal, "2026-12-10")
        self.assertIn("bank_adjustment_differs", report["issues"])
        changed = copy.deepcopy(public)
        changed["races"][0]["scoring"]["rank"] = "SS"
        internal["races"] = internal["races"][1:]
        report = v30_check.check(changed, internal, "2026-12-10")
        self.assertIn("rank_differs_from_policy", report["issues"])
        self.assertIn("approved_race_not_in_internal", report["issues"])

    def test_newer_monthly_version_wins_after_it_is_available(self):
        table = {"escape": {}, "sashi": {}, "makuri": {"27": {"points": -10}}}
        monthly = [{"version": "2027-01-men", "period_end": "2026-12-31", "available_at": "2027-01-01T09:17:00+09:00",
                    "methods": table}]
        self.assertEqual(v30_check.expected_bank("27", "a12_makuri", "2027-01-05T10:00:00Z", "2027-01-05", monthly,
                                                 oracle.bank_reference(v30_check.CSV)), ("2027-01-men", -10))
        self.assertEqual(v30_check.expected_bank("99", "a12_makuri", "2027-01-05T10:00:00Z", "2027-01-05", monthly,
                                                 oracle.bank_reference(v30_check.CSV)), ("2027-01-men", 0))

    def test_results_document_has_each_race_once(self):
        public, _ = documents([race()])
        rows = [{"venue_code": "27", "race_number": n, "status": "final"} for n in (5, 6)]
        results = {"race_date": "2026-12-10", "races": rows,
                   "race_keys": [{"venue_code": "27", "race_number": n} for n in (5, 6)]}
        report = v30_check.check_results(results, public, "2026-12-10")
        self.assertTrue(report["results_ok"])
        self.assertEqual((report["result_races"], report["approved_with_result"]), (2, 1))
        results["races"].append(rows[0])
        results["race_keys"].append({"venue_code": "27", "race_number": 5})
        self.assertIn("duplicate_result_race", v30_check.check_results(results, public, "2026-12-10")["result_issues"])
        self.assertEqual(v30_check.check_results(None, public, "x"), {"results_document": False})


if __name__ == "__main__":
    unittest.main()
