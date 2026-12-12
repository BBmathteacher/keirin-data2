"""Stored Ver.3.0 research backtest: read-only recalculation and outcome aggregation on fake stored data."""
import json
import sys
from pathlib import Path
import unittest

from backtest import stored_v30 as bt

sys.path.insert(0, str(Path(__file__).parent / "kp-analytics" / "firestore-review"))
from publish_official import wire  # noqa: E402

DAY = "2026-12-10"
CUTOFF = "2026-12-09T22:00:00Z"


def scored(venue, number, score, rank, analysis=None, model="challenge"):
    return {"venue_code": venue, "race_number": number, "model_id": model, "capture_id": "c",
            "scoring": {"status": "internal_scored", "score": score, "rank": rank, "scored_at": CUTOFF},
            "analysis": analysis}


SS = scored("22", 1, 95, "SS", {"breakdown": [{"label": "先頭", "points": 80}, {"label": "バンク補正", "points": 15}],
                                "bank_adjustment": 15, "pair": [3, 4]})
OUTSIDE = scored("22", 2, 50, "ランク外")
UNSCORED = {"venue_code": "22", "race_number": 3, "model_id": None, "capture_id": "c",
            "scoring": {"status": "unscored", "reason": "missing", "missing": []}}
RESULT = {"venue_code": "22", "race_number": 1, "status": "final", "complete_ticket_types": ["ワイド", "2車複"],
          "places": [{"car_number": 3, "place": 1, "status": "placed"}, {"car_number": 4, "place": 2, "status": "placed"},
                     {"car_number": 1, "place": 3, "status": "placed"}],
          "payouts": [{"kind": "ワイド", "status": "ok", "cars": [3, 4], "yen": 250},
                      {"kind": "2車複", "status": "ok", "cars": [3, 4], "yen": 500}]}
DOCS = {
    f"kr_analytics_daily_v1/{DAY}": {"races": [{"venue_code": "22", "race_number": 1, "analysis": {"tickets": [
        {"kind": "ワイド", "cars": [3, 4]}, {"kind": "2車複", "cars": [3, 4]}]}}]},
    f"kr_admin_v1/internal_daily/days/{DAY}": {"races": [SS, OUTSIDE, UNSCORED]},
    f"kr_analytics_results_v1/{DAY}": {"races": [RESULT]},
}
POLICY = {"id": "p", "version": "1", "status": "approved", "unit_yen": 100, "effective_from": "2026-12-01",
          "stakes": {"wide": 300, "quinella": 100}}


class FakeStore:
    def __init__(self, docs, policies=()):
        self.docs, self.policies, self.calls = docs, list(policies), []

    def request(self, suffix, payload=None, method=None):
        assert payload is None and method is None  # read-only
        self.calls.append(suffix)
        if suffix.startswith("/kr_admin_v1/policies/"):
            docs = self.policies if "/active" in suffix else []
            return 200, {"documents": [{"fields": wire(p)["mapValue"]["fields"]} for p in docs]}
        doc = self.docs.get(suffix[1:])
        return (200, {"fields": wire(doc)["mapValue"]["fields"]}) if doc else (404, {})


class StoredBacktest(unittest.TestCase):
    def test_recalculation_outcomes_and_policy(self):
        store = FakeStore(DOCS, [POLICY])
        report = bt.run(store, DAY, DAY)
        self.assertEqual(report["recalculation"], {"rows": 2})  # no mismatch
        self.assertEqual(report["strict"], {"strict": 2})
        self.assertEqual(report["bank_transitions"], {"SS->B": 1, "ランク外->ランク外": 1})
        self.assertEqual(report["not_evaluable"], {"ランク外:no_stored_pair": 1})
        flat = report["performance"]["flat_100"]["rank:SS"]
        self.assertEqual((flat["races"], flat["ワイド"]["hits"], flat["ワイド"]["returned"], flat["2車複"]["profit"]),
                         (1, 1, 250, 400))
        self.assertEqual(flat["total"], {"wager": 200, "returned": 750, "profit": 550, "return_rate": 375.0})
        policy = report["performance"]["policy"]["rank:SS"]
        self.assertEqual((policy["ワイド"]["wager"], policy["ワイド"]["returned"]), (300, 750))
        self.assertEqual(report["performance_no_bank_flat_100"]["rank:B"]["races"], 1)
        self.assertEqual(report["inventory"][0]["internal_status"], {"internal_scored": 2, "unscored": 1})
        self.assertEqual(report["current_policy"]["stakes"], {"wide": 300, "quinella": 100})
        self.assertEqual(report["current_policy"]["source"], "firestore")

    def test_the_site_setting_by_rank_is_used_when_firestore_has_none(self):
        configured = {"id": "c", "version": "2.0", "status": "approved", "unit_yen": 100,
                      "effective_from": "2026-12-08", "rank_stakes": {"SS": 2000, "S": 2000, "A": 1000, "B": 500}}
        report = bt.run(FakeStore(DOCS), DAY, DAY, configured=configured)
        self.assertEqual(report["current_policy"]["source"], "auth-config.json")
        ss = report["performance"]["policy"]["rank:SS"]
        self.assertEqual(ss["total"], {"wager": 4000, "returned": 15000, "profit": 11000, "return_rate": 375.0})

    def test_a_stored_mismatch_is_counted_not_corrected(self):
        wrong = dict(SS, scoring=dict(SS["scoring"], rank="S"))
        report = bt.run(FakeStore({**DOCS, f"kr_admin_v1/internal_daily/days/{DAY}": {"races": [wrong]}}), DAY, DAY)
        self.assertEqual(report["recalculation"]["rank_differs"], 1)

    def test_missing_result_and_order_conflict_are_excluded(self):
        self.assertEqual(bt.outcome("ワイド", [3, 4], None), ("no_result", None))
        conflict = dict(RESULT, payouts=[])  # finishing order says hit, no payout stored
        self.assertEqual(bt.outcome("ワイド", [3, 4], conflict), ("order_conflict", None))
        self.assertEqual(bt.outcome("ワイド", [3, 9], RESULT), ("miss", 0))

    def test_without_policy_only_the_flat_condition_is_reported(self):
        report = bt.run(FakeStore(DOCS), DAY, DAY)
        self.assertIsNone(report["current_policy"])
        self.assertEqual(report["performance"]["policy"], {})
        json.dumps(report, ensure_ascii=False, default=str)

    def test_flat_lines_have_no_braces(self):
        lines = bt.flat({"a": {"b": [1, {"c": "x"}]}, "e": {}})
        self.assertEqual(lines, ["a.b[0]\t1", "a.b[1].c\t\"x\"", "e\t(empty)"])


if __name__ == "__main__":
    unittest.main()
