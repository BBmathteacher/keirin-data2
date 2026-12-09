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
    return {"venue_code": venue, "race_number": number, "captured_at": "2026-12-10T10:00:00Z", "venue_name": "京王閣",
            "grade": "A1", "period": "day",
            "scoring": {"status": "official_scored", "score": score, "rank": "S", "scored_at": "2026-12-10T10:05:00Z"},
            "analysis": {"model": {"name": model, "version": "3.0"}, "breakdown": entries, "bank_adjustment": points,
                         "score_100": shown}}


def documents(races):
    public = {"race_date": "2026-12-10", "races": races,
              "race_keys": [{"venue_code": r["venue_code"], "race_number": r["race_number"]} for r in races]}
    internal = {"races": [{"venue_code": r["venue_code"], "race_number": r["race_number"], "venue_name": r["venue_name"],
                           "grade": "A1", "period": "day", "captured_at": r["captured_at"],
                           "model_id": r["analysis"]["model"]["name"],
                           "scoring": {"status": "internal_scored", "score": r["scoring"]["score"],
                                       "rank": r["scoring"]["rank"]}} for r in races] +
                [{"venue_code": "27", "race_number": 1, "venue_name": "京王閣", "grade": "A1", "period": "day",
                  "captured_at": "2026-12-10T10:00:00Z", "scoring": {"status": "unscored", "reason": "x"}}]}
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
        rows = [{"venue_code": "27", "race_number": n, "status": "final",
                 "places": [{"car_number": 1, "place": 1, "status": "placed"}]} for n in (5, 6)]
        results = {"race_date": "2026-12-10", "races": rows,
                   "race_keys": [{"venue_code": "27", "race_number": n} for n in (5, 6)]}
        report = v30_check.check_results(results, public, "2026-12-10")
        self.assertTrue(report["results_ok"])
        self.assertEqual((report["result_races"], report["approved_with_result"]), (2, 1))
        results["races"].append(rows[0])
        results["race_keys"].append({"venue_code": "27", "race_number": 5})
        self.assertIn("duplicate_result_race", v30_check.check_results(results, public, "2026-12-10")["result_issues"])
        self.assertEqual(v30_check.check_results(None, public, "x"), {"results_document": False})

    def test_venue_name_must_match_the_code_and_missing_display_fields_are_reported(self):
        public, internal = documents([race()])
        public["races"][0]["venue_name"] = "伊東"  # code 27 is 京王閣
        internal["races"][1]["captured_at"] = None  # stored before the fix: stays missing, never guessed
        internal["races"][1]["venue_name"] = None
        report = v30_check.check(public, internal, "2026-12-10")
        self.assertFalse(report["ok"])
        self.assertEqual(report["issues"]["venue_name_differs_from_code"], 1)
        self.assertEqual(report["internal_missing_display_fields"],
                         {"unscored:captured_at": 1, "unscored:venue_name": 1})
        internal["races"][0]["venue_name"] = "伊東"
        self.assertEqual(v30_check.check(public, internal, "2026-12-10")["issues"]["internal_venue_name_differs_from_code"], 1)

    def test_results_places_payouts_and_ticket_outcomes(self):
        public, _ = documents([race()])
        public["races"][0]["analysis"]["tickets"] = [{"kind": "ワイド", "cars": [2, 5]}, {"kind": "2車複", "cars": [2, 5]}]
        row = {"venue_code": "27", "race_number": 5, "status": "final",
               "places": [{"car_number": 5, "place": 1, "status": "placed"}, {"car_number": 3, "place": 2, "status": "placed"},
                          {"car_number": 2, "place": 3, "status": "placed"}],
               "payouts": [{"kind": "ワイド", "status": "ok", "cars": [2, 5], "yen": 400},
                           {"kind": "2車複", "status": "ok", "cars": [3, 5], "yen": 900}],
               "complete_ticket_types": ["2車複", "ワイド"]}
        results = {"race_date": "2026-12-10", "races": [row], "race_keys": [{"venue_code": "27", "race_number": 5}]}
        report = v30_check.check_results(results, public, "2026-12-10")
        self.assertTrue(report["results_ok"], report)
        self.assertEqual(report["approved_ticket_outcomes"], {"2車複:miss": 1, "ワイド:hit": 1})
        self.assertEqual(report["result_venues"], {"27 京王閣": 1})
        row["places"][2]["place"] = 4
        row["payouts"].append(dict(row["payouts"][0]))
        issues = v30_check.check_results(results, public, "2026-12-10")["result_issues"]
        self.assertEqual(set(issues), {"finishing_order_gap", "duplicate_payout"})
        row["places"][2]["place"] = 1  # dead heat: 1, 1, 3 is a valid order
        row["places"][1]["place"] = 3
        row["payouts"].pop()
        self.assertNotIn("finishing_order_gap", v30_check.check_results(results, public, "2026-12-10")["result_issues"])


if __name__ == "__main__":
    unittest.main()
