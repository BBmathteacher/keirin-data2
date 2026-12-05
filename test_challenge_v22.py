import unittest

from challenge import evaluate_v05
from scoring.v22.engine import evaluate_bank, evaluate_lead, evaluate_second, load_config, score_race
from scoring.v22.independent import check_derived_ranks, discrepancies, expected_rider
from test_formal_scoring import CUTOFF, rider


def a3(car=1, **values):
    row = rider(car)
    for field, value in ({"grade": "A3", "escape": 5, "top3": 75, "win": 40,
                          "score_rank": 1, "line": "1:1"} | values).items():
        row["features"][field] = {"value": value, "status": "ok" if value is not None else "not_published"}
    return row


class ChallengeV22Test(unittest.TestCase):
    def setUp(self):
        self.config, self.rules = load_config()

    def test_metric_boundaries_and_caps(self):
        cases = [
            ("lead_top3", "top3", [(74.99, 0), (75, 10), (75.01, 10), (77.99, 10),
                                  (78, 11), (78.01, 11), (90, 15), (100, 15)]),
            ("lead_win", "win", [(39.99, 0), (40, 10), (40.01, 10), (44.99, 10),
                                (45, 11), (45.01, 11), (65, 15), (100, 15)]),
            ("second_top3", "top3", [(0, 0), (44.99, 9), (45, 9), (45.01, 10), (49.99, 10),
                                    (50, 10), (50.01, 10), (54.99, 10), (55, 11), (55.01, 11), (100, 20)]),
            ("second_rank", "score_rank", [(1, 20), (2, 15), (3, 10), (4, 5), (5, 0), (9, 0)]),
        ]
        for key, field, scenarios in cases:
            for value, expected in scenarios:
                with self.subTest(item=key, value=value):
                    row = a3(**{field: value})
                    function = evaluate_lead if key.startswith("lead") else evaluate_second
                    found = next(record for record in function(row, self.config, self.rules)
                                 if record["item"] == key)
                    self.assertEqual(found["research"]["points"], expected)
                    self.assertEqual(expected_rider(row)[key], expected)
                    self.assertIsNone(found["points"])

    def test_escape_threshold_and_multiple_inspected_cars(self):
        rows = [a3(3, escape=6), a3(1, escape=4), a3(2, escape=5)]
        result = score_race(rows, CUTOFF, [], self.config, self.rules)
        self.assertEqual([c["car_number"] for c in result["candidates"]], [1, 2, 3])
        self.assertEqual([c["items"][0]["research"]["met"] for c in result["candidates"]],
                         [False, True, True])
        self.assertEqual(discrepancies(rows, result), (15, []))
        self.assertEqual(result, score_race(rows[::-1], CUTOFF, [], self.config, self.rules))
        self.assertEqual(result["race_items"][-1]["inputs"]["selected_car_numbers"], [])

    def test_tied_competition_rank_has_same_research_points(self):
        rows = [a3(1, score=70, score_rank=2), a3(2, score=70, score_rank=2),
                a3(3, score=71, score_rank=1), a3(4, score=69, score_rank=4)]
        for row in rows:
            row["features"]["score_rank"].update(status="derived", method="competition_rank_descending",
                                                input_capture_id=row["capture_id"], parser_version="test")
        scored = score_race(rows, CUTOFF, [], self.config, self.rules)
        self.assertEqual([c["items"][4]["research"]["points"] for c in scored["candidates"]], [15, 15, 20, 5])
        self.assertEqual(discrepancies(rows, scored), (20, []))
        self.assertEqual(list(check_derived_ranks(rows)), [(1, 2, 2), (2, 2, 2), (3, 1, 1), (4, 4, 4)])

    def test_missing_and_zero_are_distinct(self):
        rows = [a3(1, win=None, escape=None), a3(2, win=0, escape=0)]
        result = score_race(rows, CUTOFF, [], self.config, self.rules)
        self.assertEqual([c["items"][0]["research"]["met"] for c in result["candidates"]], [None, False])
        self.assertEqual([c["items"][2]["research"]["points"] for c in result["candidates"]], [None, 0])

    def test_invalid_observations(self):
        for change in ({"top3": 100.01}, {"win": -1}, {"escape": 1.5},
                       {"score_rank": 0}, {"win": float("inf")}, {"top3": "75"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                score_race([a3(**change)], CUTOFF, [], self.config, self.rules)

    def test_forbidden_outcomes_and_late_data(self):
        row = a3()
        for field, value in (("record_type", "official_result"), ("payout", 1000),
                             ("captured_at", "2026-12-03T11:30:01+09:00"),
                             ("source_url", row["source_url"] + "?pageType=result")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                score_race([row | {field: value}], CUTOFF, [], self.config, self.rules)
        with self.assertRaises(ValueError):
            score_race([row, row], CUTOFF, [], self.config, self.rules)

    def test_bank_asof_boundary_group_and_vintage(self):
        context = {"venue_code": "01", "race_date": "2026-12-03", "cutoff": CUTOFF}
        bank = {"bank_code": "01", "group": "challenge", "period_end": "2026-11-30",
                "available_at": CUTOFF, "statistics_status": "complete"}
        for override, expected in [
            ({"available_at": "2026-12-03T11:29:59+09:00"}, "available"),
            ({}, "available"), ({"available_at": "2026-12-03T11:30:01+09:00"}, "unavailable_at_cutoff"),
            ({"group": "men"}, "unavailable_at_cutoff"),
            ({"period_end": "2026-12-03"}, "unavailable_at_cutoff"),
            ({"statistics_status": "incomplete"}, "unavailable_at_cutoff"),
        ]:
            with self.subTest(override=override):
                item = evaluate_bank(context, [bank | override], self.config)
                self.assertEqual(item["inputs"]["availability"], expected)
                self.assertIsNone(item["points"])
        self.assertEqual(evaluate_bank(context, [bank, bank], self.config)["inputs"]["availability"],
                         "ambiguous")

    def test_research_context_explicit_conditions(self):
        lead = {"top3": 90, "win": 65, "escape": 5}
        second = {"top3": 100, "rank": 1}
        line = {"main_size": 4, "rival_escape_max": False, "rival_rank_first": False,
                "rival_win_highest": False, "rival_win": 40, "other_young_count": 0,
                "solo": False, "contest": False}
        cases = [(39.99, 0), (40, 0), (40.01, -5), (44.99, -5), (45, -6), (45.01, -6),
                 (65, -10), (100, -10)]
        for value, points in cases:
            with self.subTest(value=value):
                result = evaluate_v05(lead, second, line | {"rival_win": value}, rules=self.rules)
                self.assertEqual(result["checks"]["rival_win"]["points"], points)
        for size, points in [(1, 0), (2, 0), (3, 5), (4, 10), (5, 10)]:
            with self.subTest(size=size):
                result = evaluate_v05(lead, second, line | {"main_size": size, "solo": size == 1},
                                      rules=self.rules)
                self.assertEqual(result["checks"]["main_size"]["points"], points)
        context = {"bank": "防府", "race_type": "予選"}
        maximum = evaluate_v05(lead, second, line, context, self.rules)
        self.assertEqual((maximum["audit"]["observed_subtotal"], maximum["score"]), (110, None))
        changed = line | {"main_size": 1, "solo": True, "contest": True, "rival_escape_max": True,
                          "rival_rank_first": True, "rival_win": 65, "other_young_count": 2}
        result = evaluate_v05(lead, second, changed, context, self.rules)
        expected = {"solo": -5, "contest": -20, "rival_escape_max": -5, "rival_rank_first": -5,
                    "rival_win": -10, "other_young_count": -10}
        self.assertEqual({key: result["checks"][key]["points"] for key in expected}, expected)
        self.assertIsNone(result["score"])
        for bank, race, bank_points, race_points in [
            ("四日市", "準決勝", -10, 5), ("松阪", "一般", -5, 5),
            ("防府", "選抜", 20, 5), ("未登録", "決勝", None, None),
        ]:
            with self.subTest(bank=bank, race=race):
                checks = evaluate_v05(lead, second, line, {"bank": bank, "race_type": race}, self.rules)["checks"]
                self.assertEqual((checks["bank"]["points"], checks["race_type"]["points"]),
                                 (bank_points, race_points))

    def test_pending_maximum_and_null_formal_points(self):
        result = score_race([a3()], CUTOFF, [], self.config, self.rules)
        records = result["candidates"][0]["items"] + result["race_items"]
        self.assertEqual({row["item"] for row in records}, set(self.config["items"]))
        self.assertTrue(all(row["points"] is None and row["status"] == "unconfirmed" for row in records))
        self.assertEqual(result["candidates"][0]["items"][-1]["inputs"]["provisional_maximum"], 120)
        self.assertEqual((result["status"], result["score"]), ("held", None))

    def test_independent_checker_detects_arithmetic_discrepancy(self):
        rows = [a3()]
        result = score_race(rows, CUTOFF, [], self.config, self.rules)
        result["candidates"][0]["items"][1]["research"]["points"] = 99
        count, differences = discrepancies(rows, result)
        self.assertEqual(count, 4)
        self.assertEqual([(r["item"], r["expected"], r["observed"]) for r in differences],
                         [("lead_top3", 10, 99)])
