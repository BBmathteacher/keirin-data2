import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit_v06 import check_rate
from run_pipeline import analyze
from scoring_engine import evaluate_model
from scoring_evidence import line_evidence, race_positions


def rider(car, score, **fields):
    return dict(race_id="101", car=car, grade="A1", score=score,
                source_status="verified_pre_race", record_type="pre_race",
                source_url="https://example.test/race", captured_at="2026-12-03T08:00:00+09:00",
                start_at="2026-12-03T09:00:00+09:00", meeting_grade="F1",
                B="4", escape="7", makuri="1", sashi="0", mark="0",
                first="5", second="2", third="1", other="2", win="50", top2="70",
                top3="80", line_prediction=[["1", "2"], ["3"]], **fields)


class ScoringEvidenceTest(unittest.TestCase):
    def run_analysis(self, riders):
        with TemporaryDirectory() as folder:
            output = Path(folder)
            for path in ("analysis", "audit"):
                (output / path).mkdir()
            with (output / "log").open("w") as log:
                analyze(riders, output, log)
            return tuple(json.loads((output / "analysis" / f"{name}.json").read_text())
                         for name in ("models", "evidence"))

    def test_race_positions_use_decimal_and_exclude_explicit_withdrawal(self):
        positions = race_positions([
            rider("1", "105.90"), rider("2", "105.89"), rider("3", "999", withdrawn=True),
        ])
        self.assertEqual(positions["1"]["score"]["position"], 1)
        self.assertEqual(positions["2"]["score"]["position"], 2)
        self.assertEqual(positions["3"]["score"]["reason"], "withdrawn")

    def test_shared_first_place_is_recorded_but_does_not_award_points(self):
        models, evidence = self.run_analysis([
            rider("1", "105.90"), rider("2", "105.9"), rider("3", "103"),
        ])
        self.assertEqual([row["race_fields"]["score"]["position"] for row in evidence],
                         [1, 1, 3])
        self.assertEqual(evidence[0]["models"]["a_escape"]["checks"]["score_rank_first"]["reason"],
                         "tie_rule_not_approved")
        self.assertNotIn("score_rank_first", models[0]["models"]["a_escape"]["confirmed_components"])

    def test_missing_peer_blocks_the_field_but_other_checks_remain(self):
        models, evidence = self.run_analysis([rider("1", "105.90"), rider("2", "")])
        self.assertEqual(evidence[0]["race_fields"]["score"]["reason"], "incomplete_race_field")
        self.assertEqual(evidence[1]["race_fields"]["score"]["reason"], "missing_observation")
        self.assertIn("win", models[0]["models"]["a_escape"]["confirmed_components"])

    def test_mixed_capture_times_do_not_produce_race_positions(self):
        other = dict(rider("2", "109"), captured_at="2026-12-03T08:01:00+09:00")
        result = race_positions([rider("1", "105"), other])
        self.assertEqual(result["1"]["score"]["reason"], "mixed_race_snapshots")

    def test_complete_race_awards_existing_points_and_records_evidence(self):
        winner = dict(rider("1", "105.9"), B="10")
        models, evidence = self.run_analysis([winner, rider("2", "105")])
        components = models[0]["models"]["a_escape"]["confirmed_components"]
        self.assertEqual((components["score_rank_first"], components["race_first"]), (5, 10))
        item = evidence[0]
        self.assertEqual(item["models"]["a_escape"]["checks"]["race_first"]["used_value"], 1)
        self.assertEqual(item["models"]["a_escape"]["checks"]["race_first"]["inputs"]["observed"], "10")
        self.assertEqual(item["source"]["url"], winner["source_url"])
        self.assertFalse(models[0]["final_score_allowed"])

    def test_prediction_has_roles_and_separate_competing_lines(self):
        line = line_evidence(rider("2", "105"), {"1": True, "2": False, "3": False})
        self.assertIsNone(line["confirmed"])
        self.assertEqual(line["kind"], "prediction")
        self.assertEqual(line["groups"][0]["members"], [
            {"car": "1", "role": "withdrawn"}, {"car": "2", "role": "second"},
        ])
        self.assertEqual(line["own_group"], 1)
        self.assertEqual(line["other_groups"], [2])

    def test_zero_denominator_withholds_the_reported_rates(self):
        row = dict(rider("1", "105"), first="0", second="0", third="0", other="0")
        self.assertEqual(check_rate(row, "win")["reason"], "zero_denominator")
        models, evidence = self.run_analysis([row, rider("2", "104")])
        self.assertNotIn("win", models[0]["models"]["a_escape"]["confirmed_components"])
        decision = evidence[0]["models"]["a_escape"]["checks"]["win"]
        self.assertIsNone(decision["used_value"])
        self.assertEqual(decision["inputs"]["reported"], "50")
        self.assertEqual(decision["reason"], "zero_denominator")

    def test_missing_count_never_gets_first_place_points(self):
        self.assertIsNone(evaluate_model("a_escape", {"B_rank": 1})["components"]["race_first"]["points"])
