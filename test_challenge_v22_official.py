import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scoring.v22.official.banks import build_version, load_registry, period_for, publish
from scoring.v22.official.engine import (
    compare_candidates, evaluate_bank, evaluate_race_type, score_race,
)
from scoring.v22.official.oracle import reference
from scoring.v22.official.validate import compare
from test_challenge_v22 import a3
from test_formal_scoring import CUTOFF

def make_rows():
    specs = [
        dict(term=129, top3=90, win=65, escape=9, score=75, line="1:1",
             first=7, second=2, third=1, other=0, mark=1),
        dict(term=80, top3=75, win=20, escape=0, score=76, line="1:2",
             first=2, second=4, third=1, other=3, mark=11),
        dict(term=90, top3=35, win=10, escape=0, score=71, line="1:3",
             first=1, second=1, third=1, other=7, mark=0),
        dict(term=70, top3=35, win=10, escape=0, score=70, line="1:4",
             first=1, second=1, third=1, other=7, mark=0),
        dict(term=100, top3=35, win=10, escape=1, score=69, line="2:1",
             first=1, second=1, third=1, other=7, mark=0),
    ]
    return [a3(n, **spec) for n, spec in enumerate(specs, 1)]


def annotation(contest=False, phase="予選"):
    return {"race_type": phase, "contest": contest,
            "source_sha256": "b"*64, "capture_id": "a"*64, "evidence": "synthetic fixture"}


def registry():
    venues = {f"{i:02d}": {"rank": i, "bottom_rank": 26-i, "wins": 26-i, "winner_count": 30}
              for i in range(1, 26)}
    return [{"version": "2026-11", "period_end": "2026-11-30",
             "available_at": CUTOFF, "venues": venues}]


def update(rows, car, **values):
    for key, value in values.items():
        rows[car-1]["features"][key] = {"value": value, "status": "not_published" if value is None else "ok"}


class OfficialChallengeTests(unittest.TestCase):
    def run_score(self, rows=None, context=None, banks=None):
        rows = make_rows() if rows is None else rows
        context = annotation() if context is None else context
        banks = registry() if banks is None else banks
        result = score_race(rows, CUTOFF, banks, context)
        expected = reference(rows, CUTOFF, banks, context)
        self.assertEqual([check for check in compare(result, expected) if check[2] != check[3]], [])
        return result

    def test_120_point_ceiling_reachable_with_all_components(self):
        result = self.run_score()
        self.assertEqual((result["score"], result["maximum"], result["selected_car_number"]), (120, 120, 1))
        self.assertEqual({key: item["points"] for key, item in result["candidates"][0]["items"].items()}, {
            "lead_escape": 5, "lead_escape_rank": 5, "lead_top3": 15, "lead_win": 10, "lead_starts": 0,
            "second_rank": 20, "second_top3": 15, "second_mark": 10, "main_size": 10,
            "rival_escape": 0, "rival_rank": 0, "rival_win": 0, "rival_win_extra": 0, "rival_young": 0,
            "bank": 20, "race_type": 10,
        })

    def test_lead_rate_truncation_positive_and_negative(self):
        tables = {
            "lead_top3": ("top3", [(0, 5), (59.99, 5), (60, 5), (71.99, 9), (72, 9), (72.01, 10),
                                 (74.99, 10), (75, 10), (75.01, 10), (77.99, 10), (78, 11), (78.01, 11),
                                 (90, 15), (100, 15)]),
            "lead_win": ("win", [(0, 0), (14.99, 0), (15, 0), (34.99, 4), (35, 4), (35.01, 5),
                                 (39.99, 5), (40, 5), (40.01, 5), (44.99, 5), (45, 6), (45.01, 6),
                                 (65, 10), (100, 10)]),
        }
        for item, (field, cases) in tables.items():
            for value, points in cases:
                with self.subTest(item=item, value=value):
                    rows = make_rows()
                    update(rows, 1, **{field: value})
                    self.assertEqual(self.run_score(rows)["candidates"][0]["items"][item]["points"], points)

    def test_escape_conditions_are_independent_and_ties_score(self):
        for own, rival, expected in [(4, 3, (0, 5)), (4, 4, (0, 5)), (4, 5, (0, 0)),
                                     (5, 6, (5, 0)), (5, 5, (5, 5)), (6, 4, (5, 5))]:
            with self.subTest(own=own, rival=rival):
                rows = make_rows()
                update(rows, 1, escape=own)
                update(rows, 5, escape=rival)
                items = self.run_score(rows)["candidates"][0]["items"]
                self.assertEqual((items["lead_escape"]["points"], items["lead_escape_rank"]["points"]), expected)

    def test_start_count_boundary_and_observed_zero(self):
        for count, points in [(0, -5), (9, -5), (10, 0), (11, 0)]:
            with self.subTest(count=count):
                rows = make_rows()
                update(rows, 1, first=count, second=0, third=0, other=0)
                self.assertEqual(self.run_score(rows)["candidates"][0]["items"]["lead_starts"]["points"], points)

    def test_second_metrics_bounds(self):
        for value, points in [(0, 5), (24.99, 5), (25, 5), (44.99, 9), (45, 9), (45.01, 10),
                              (49.99, 10), (50, 10), (50.01, 10), (54.99, 10), (55, 11), (55.01, 11),
                              (75, 15), (100, 15)]:
            with self.subTest(top3=value):
                rows = make_rows()
                update(rows, 2, top3=value)
                self.assertEqual(self.run_score(rows)["candidates"][0]["items"]["second_top3"]["points"], points)
        for value, points in [(0, 0), (1, 1), (9, 9), (10, 10), (11, 10)]:
            with self.subTest(mark=value):
                rows = make_rows()
                update(rows, 2, mark=value)
                self.assertEqual(self.run_score(rows)["candidates"][0]["items"]["second_mark"]["points"], points)

    def test_competition_rank_skips_second_after_tied_first(self):
        for score, expected in [(77, 20), (76, 20), (75.5, 15), (75, 15), (72, 15), (70, 10), (69, 5), (68, 0)]:
            with self.subTest(score=score):
                rows = make_rows()
                update(rows, 1, score=76)
                update(rows, 2, score=score)
                result = self.run_score(rows)
                self.assertEqual(result["candidates"][0]["items"]["second_rank"]["points"], expected)
        rows = make_rows()
        update(rows, 1, score=76)
        update(rows, 3, score=76)
        update(rows, 2, score=75)
        self.assertEqual(self.run_score(rows)["candidates"][0]["items"]["second_rank"]["points"], 10)

    def test_main_size_and_solo_exclusion(self):
        for size, expected in [(1, None), (2, 0), (3, 5), (4, 10), (5, 10)]:
            with self.subTest(size=size):
                rows = make_rows()
                for i in range(1, 6):
                    update(rows, i, line=f"1:{i}" if i <= size else f"2:{i-size}")
                result = self.run_score(rows)
                if expected is None:
                    self.assertEqual((result["reason"], result["candidates"]), ("no_eligible_lead", []))
                else:
                    candidate = result["candidates"][0]
                    self.assertEqual(candidate["items"]["main_size"]["points"], expected)
                    self.assertNotIn("contest", candidate["items"])
                    self.assertIsNotNone(result["score"])

    def test_rival_penalties_stack_and_win_base_is_not_doubled(self):
        rows = make_rows()
        update(rows, 5, escape=5, score=78, win=69.99, term=127, line="2:1")
        rows.append(a3(6, term=125, score=78, escape=6, win=69.99, top3=55, mark=1,
                       line="3:1", first=8, second=2, third=1, other=4))
        result = self.run_score(rows)
        items = result["candidates"][0]["items"]
        self.assertEqual({key: item["points"] for key, item in items.items() if key.startswith("rival_")}, {
            "rival_escape": -10, "rival_rank": -5, "rival_win": -10, "rival_win_extra": -10, "rival_young": -10,
        })

    def test_rival_win_boundaries_and_no_extra_for_highest_below_40(self):
        for value, top, expected in [(39.99, 65, (0, 0)), (40, 65, (0, 0)), (40.01, 65, (-5, 0)),
                                     (44.99, 65, (-5, 0)), (45, 65, (-5, -1)), (45.01, 65, (-5, -1)),
                                     (64.99, 65, (-5, -4)), (65, 65, (-5, -5)),
                                     (30, 30, (-5, 0)), (40, 40, (-5, 0))]:
            with self.subTest(value=value, top=top):
                rows = make_rows()
                update(rows, 1, win=top)
                update(rows, 5, win=value)
                items = self.run_score(rows)["candidates"][0]["items"]
                self.assertEqual((items["rival_win"]["points"], items["rival_win_extra"]["points"]), expected)

    def test_bank_thresholds_ties_and_time(self):
        data = registry()
        for rank, points in [(1, 20), (4, 20), (5, 10), (9, 10), (10, 5), (12, 5),
                             (13, 0), (18, 0), (19, -10), (25, -10)]:
            with self.subTest(rank=rank):
                context = {"cutoff": CUTOFF, "race_date": "2026-12-03", "venue_code": f"{rank:02d}"}
                self.assertEqual(evaluate_bank(context, data)["points"], points)
        context = {"cutoff": CUTOFF, "race_date": "2026-12-03", "venue_code": "05"}
        data[0]["venues"]["05"] = {"rank": 4, "bottom_rank": 21, "wins": 22, "winner_count": 30}
        self.assertEqual(evaluate_bank(context, data)["points"], 20)
        data[0]["available_at"] = "2026-12-03T11:30:00.001+09:00"
        actual = evaluate_bank(context, data)
        self.assertEqual((actual["points"], actual["inputs"]["missing"]), (0, True))
        context["cutoff"] = "2026-12-03T11:30:00.001+09:00"
        self.assertEqual(evaluate_bank(context, data)["points"], 20)
        data[0]["period_end"] = "2026-12-03"
        self.assertTrue(evaluate_bank(context, data)["inputs"]["missing"])

    def test_bank_overlap_is_scored_as_zero(self):
        data = registry()
        data[0]["venues"] = {"01": {"rank": 1, "bottom_rank": 1, "wins": 0, "winner_count": 2}}
        result = self.run_score(banks=data)
        self.assertEqual((result["score"], result["missing"]), (100, []))
        self.assertFalse(result["bank_missing"])
        self.assertTrue(result["bank_overlap"])
        self.assertEqual(result["shared_items"]["bank"]["condition"], "bank_rank_overlap_neutralized")

    def test_saved_november_snapshot_has_independent_bank_agreement(self):
        from scoring.v22.official.oracle import bank_reference

        data = load_registry([Path(__file__).parent / "scoring/v22/official/banks"])
        self.assertEqual(len(data[0]["venues"]), 24)
        for code in data[0]["venues"]:
            with self.subTest(code=code):
                ctx = {"venue_code": code, "race_date": "2026-12-05",
                       "cutoff": "2026-12-05T10:00:00+09:00"}
                result = evaluate_bank(ctx, data)
                self.assertEqual((result["points"], result["inputs"]["version"], result["inputs"]["missing"],
                                  result["inputs"]["overlap"]), bank_reference(data, code, ctx["race_date"], ctx["cutoff"]))

    def test_equal_totals_use_the_full_comparison_order(self):
        rows = make_rows()[:4]
        update(rows, 1, score=75, escape=9)
        update(rows, 2, score=76)
        rows[2] = a3(3, **{k: v["value"] for k, v in rows[0]["features"].items()})
        rows[3] = a3(4, **{k: v["value"] for k, v in rows[1]["features"].items()})
        for car, position in enumerate(("1:1", "1:2", "2:1", "2:2"), 1):
            update(rows, car, line=position)
        result = self.run_score(rows[::-1], annotation())
        self.assertEqual([c["score"] for c in result["candidates"]], [85, 85])
        self.assertEqual((result["selected_car_number"], result["reason"]), (1, "car_number"))

    def test_every_round(self):
        for phase, points in [("予選", 10), ("準決勝", 5), ("一般", 5), ("選抜", 5), ("決勝", 0), (None, None)]:
            with self.subTest(phase=phase):
                self.assertEqual(evaluate_race_type(phase)["points"], points)
                result = self.run_score(context=annotation(phase=phase))
                self.assertEqual(result["score"], None if points is None else 110 + points)

    def test_multiple_candidates_independently_scored(self):
        rows = make_rows()
        update(rows, 5, term=125, line="2:1", top3=88, win=45, escape=6)
        rows.append(a3(6, term=80, line="2:2", top3=60, win=5, escape=1, score=67, mark=1,
                       first=1, second=1, third=1, other=8))
        result = self.run_score(rows, annotation())
        # Car 5 earns 25 lead + 13 second + 30 context, then loses
        # 5 escape + 5 rank + 5 win + 5 win steps + 5 young rival.
        self.assertEqual([(c["car_number"], c["score"]) for c in result["candidates"]], [(1, 104), (5, 43)])
        self.assertEqual(result["selected_car_number"], 1)

    def test_tie_hierarchy(self):
        options = [{"car_number": 1, "second_car_number": 3, "score": 55, "status": "scored"},
                   {"car_number": 2, "second_car_number": 4, "score": 55, "status": "scored"}]
        for a, b, s1, s2, p1, p2, expected in [
            (50, 51, 90, 0, 90, 0, 2), (50, 50, 40, 41, 90, 0, 2),
            (50, 50, 40, 40, 50, 51, 2), (50, 50, 40, 40, 50, 50, 1),
        ]:
            with self.subTest(expected=expected, data=(a,b,s1,s2,p1,p2)):
                data = {1: {"top3": a, "score": p1}, 2: {"top3": b, "score": p2},
                        3: {"top3": s1}, 4: {"top3": s2}}
                self.assertEqual(compare_candidates(options[::-1], data)[0]["car_number"], expected)

    def test_missing_is_not_zero_and_other_models_are_excluded(self):
        for car, field, expected in [(1, "first", "car_1.starts"), (2, "mark", "car_2.mark"),
                                     (1, "line", "line"), (5, "term", "car_5.term"),
                                     (5, "escape", "car_5.escape"), (5, "win", "car_5.win")]:
            with self.subTest(field=field):
                rows = make_rows()
                update(rows, car, **{field: None})
                self.assertIn(expected, self.run_score(rows)["missing"])
        rows = make_rows()
        update(rows, 1, term=127, line="1:2")
        update(rows, 2, line="1:1")
        self.assertEqual(self.run_score(rows)["reason"], "no_eligible_lead")
        update(rows, 1, term=126)
        self.assertEqual(self.run_score(rows)["reason"], "no_eligible_term")
        update(rows, 1, grade="A2")
        self.assertEqual(self.run_score(rows)["reason"], "outside_challenge")
        self.assertEqual(self.run_score(context=annotation(None))["missing"], ["contest"])

    def test_negative_total_is_scored_at_zero_with_raw_sum(self):
        rows = make_rows()
        update(rows, 1, top3=10, win=0, escape=0, score=64, first=0, second=0, third=0, other=0)
        update(rows, 2, top3=5, score=65, mark=0)
        for i in (3, 4, 5):
            update(rows, i, term=129, win=90, escape=10, line=f"{i}:1")
        result = self.run_score(rows, context=annotation(False, "決勝"), banks=[])
        self.assertEqual((result["score"], result["missing"]), (0, []))
        self.assertLess(result["candidates"][0]["raw_sum"], 0)
        self.assertEqual(result["raw_sum"], result["candidates"][0]["raw_sum"])

    def test_floor_at_minus_one_zero_and_plus_one(self):
        for mark, raw, points in [(3, -1, 0), (4, 0, 0), (5, 1, 1)]:
            with self.subTest(raw=raw):
                rows = make_rows()
                update(rows, 1, top3=10, win=0, escape=0, score=64, first=0, second=0, third=0, other=0)
                update(rows, 2, top3=5, score=65, mark=mark)
                update(rows, 5, term=125, win=60, escape=10, score=78)
                result = self.run_score(rows, context=annotation(phase="決勝"), banks=[])
                self.assertEqual((result["score"], result["raw_sum"], result["selected_car_number"]),
                                 (points, raw, 1))

    def test_eligible_terms_in_second_third_and_solo_positions_are_not_candidates(self):
        rows = make_rows()
        for car, term in [(2, 125), (3, 127), (5, 129)]:
            update(rows, car, term=term)
        result = self.run_score(rows)
        self.assertEqual([entry["car_number"] for entry in result["candidates"]], [1])
        update(rows, 1, term=124)
        result = self.run_score(rows)
        self.assertEqual((result["status"], result["reason"], result["candidates"]),
                         ("excluded", "no_eligible_lead", []))

    def test_contest_race_gate_precedes_candidate_scoring_and_missing_positions(self):
        rows = make_rows()
        update(rows, 1, line=None)
        result = self.run_score(rows, annotation(True))
        self.assertEqual((result["status"], result["reason"], result["candidates"], result["score"]),
                         ("excluded", "direct_contest_confirmed", [], None))
        result = self.run_score(context=annotation(None))
        self.assertEqual((result["status"], result["reason"], result["missing"], result["score"]),
                         ("unscored", "direct_contest_unknown", ["contest"], None))
        with self.assertRaises(ValueError):
            score_race(make_rows(), CUTOFF, registry(), annotation({"1": False}))

    def test_missing_term_affects_only_eligibility_or_a_required_rival_input(self):
        rows = make_rows()
        update(rows, 2, term=None)
        self.assertEqual(self.run_score(rows)["score"], 120)
        update(rows, 1, term=124)
        self.assertEqual(self.run_score(rows)["reason"], "no_eligible_lead")
        update(rows, 1, term=None)
        self.assertEqual(self.run_score(rows)["reason"], "term_unknown")

    def test_overlap_only_neutralizes_affected_banks_and_is_distinct_from_missing(self):
        data = registry()
        data[0]["venues"] = {f"{i:02d}": {"rank": i, "bottom_rank": 14-i, "wins": 14-i, "winner_count": 14}
                            for i in range(1, 14)}
        data[0]["venues"]["07"]["points"] = None  # Immutable legacy artifact.
        context = {"cutoff": CUTOFF, "race_date": "2026-12-03"}
        cases = [("06", 10, False, False), ("07", 0, True, False),
                 ("12", 0, True, False), ("13", -10, False, False), ("14", 0, False, True)]
        for venue, points, overlap, missing in cases:
            with self.subTest(venue=venue):
                result = evaluate_bank(context | {"venue_code": venue}, data)
                self.assertEqual((result["points"], result["inputs"].get("overlap", False),
                                  result["inputs"]["missing"]), (points, overlap, missing))

    def test_reject_invalid_and_post_race_input(self):
        for field, value in [("top3", 100.01), ("escape", -1), ("mark", 0.5), ("win", float("inf"))]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                rows = make_rows()
                update(rows, 1, **{field: value})
                score_race(rows, CUTOFF, registry(), annotation())
        for key, value in [("record_type", "official_result"), ("captured_at", "2026-12-03T12:01:00+09:00"),
                           ("source_url", make_rows()[0]["source_url"] + "?pageType=SHOW_RESULT")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                rows = [row | {key: value} for row in make_rows()]
                score_race(rows, CUTOFF, registry(), annotation())
        with self.assertRaises(ValueError):
            score_race(make_rows(), CUTOFF, registry(), annotation() | {"capture_id": "c"*64})

    def test_monthly_period_immutability_zero_denominator_and_competition_rank(self):
        self.assertEqual(period_for("2027-01"), ("2026-10-01", "2026-12-31"))
        self.assertEqual(period_for("2028-03"), ("2027-12-01", "2028-02-29"))
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"source.json"
            rows = [{"bank_code": f"0{i}", "group": "challenge",
                     "statistics_status": "complete", "period_start": "2026-10-01", "period_end": "2026-12-31",
                     "available_at": "2027-01-01T09:05:00+09:00", "escape_wins": n, "winner_count": d}
                    for i, (n, d) in enumerate(((2,4), (3,6), (1,3), (0,5)), 1)]
            path.write_text(json.dumps(rows))
            version = build_version(path, "2027-01", published_at="2027-01-01T10:00:00+09:00")
            self.assertEqual([r["rank"] for r in version["venues"].values()], [1, 1, 3, 4])
            self.assertEqual(version["available_at"], "2027-01-01T10:00:00+09:00")
            publish(Path(tmp), "2027-01", version)
            self.assertEqual(load_registry([Path(tmp)]), [version])
            with self.assertRaises(FileExistsError):
                publish(Path(tmp), "2027-01", version)
            rows[3]["winner_count"] = 0
            path.write_text(json.dumps(rows))
            with self.assertRaises(ValueError):
                build_version(path, "2027-01", published_at="2027-01-01T10:00:00+09:00")


if __name__ == "__main__":
    unittest.main()
