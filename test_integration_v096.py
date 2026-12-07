import unittest
from integration_v096 import evaluate_grade, evaluate_seven_models

BASE_LEAD = {
    "escape": 8, "makuri": 3, "sashi": 1, "mark": 0,
    "B": 10, "win": 45, "top3": 75, "score_rank": 1,
    "B_rank": 1, "escape_rank": 1, "makuri_rank": 2, "sashi_rank": 3,
}

class Integration096Tests(unittest.TestCase):
    def test_a_grade_routes_three_models(self):
        r = evaluate_grade("A1", BASE_LEAD, meeting="F1")
        self.assertEqual(r["model_count"], 3)
        self.assertEqual(set(r["models"]), {"a_escape", "a_makuri", "a_sashi"})

    def test_s_grade_routes_three_models(self):
        r = evaluate_grade("S1", BASE_LEAD, meeting="F1")
        self.assertEqual(r["model_count"], 3)
        self.assertEqual(set(r["models"]), {"s_escape", "s_makuri", "s_sashi"})

    def test_challenge_routes_single_model(self):
        r = evaluate_grade("A3", {"top3": 85, "win": 55, "escape": 6},
                           partner={"rank": 2, "top3": 60},
                           line={"main_size": 3, "solo": False,
                                 "rival_win_highest": False, "rival_win": 20},
                           bank={"name": "防府"}, race_type="予選")
        self.assertIn("challenge_escape", r["models"])

    def test_non_f1_out_of_scope(self):
        r = evaluate_grade("A1", BASE_LEAD, meeting="F2")
        self.assertEqual(r["status"], "out_of_scope")

    def test_final_score_never_emitted(self):
        r = evaluate_grade("A1", BASE_LEAD, meeting="F1")
        self.assertFalse(r["final_score_allowed"])
        for model in r["models"].values():
            self.assertIsNone(model["score"])
            self.assertIsNone(model["rank"])

    def test_context_known_direct_contest_penalty(self):
        r = evaluate_grade("S1", BASE_LEAD, line={"direct_contest": True}, meeting="F1")
        self.assertEqual(r["models"]["s_escape"]["context"]["line"]["known_points"], -20)

    def test_all_seven_models_entrypoint(self):
        challenge = {
            "lead": {"top3": 85, "win": 55, "escape": 6},
            "partner": {"rank": 2, "top3": 60},
            "line": {"main_size": 3, "solo": False,
                     "rival_win_highest": False, "rival_win": 20},
        }
        a = {"lead": BASE_LEAD}
        s = {"lead": BASE_LEAD}
        r = evaluate_seven_models(challenge, a, s)
        self.assertEqual(r["configured_model_count"], 7)
        self.assertEqual(len(r["a_class_f1"]["models"]), 3)
        self.assertEqual(len(r["s_class_f1"]["models"]), 3)

    def test_bad_grade_out_of_scope(self):
        self.assertEqual(evaluate_grade("L1", BASE_LEAD)["status"], "out_of_scope")

if __name__ == "__main__":
    unittest.main()
