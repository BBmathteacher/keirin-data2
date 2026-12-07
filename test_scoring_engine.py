import unittest
from scoring_engine import evaluate_model, evaluate_all

BASE = {"escape": 8, "makuri": 2, "sashi": 1, "mark": 0,
        "B": 9, "B_rank": 1, "makuri_rank": 2, "sashi_rank": 3,
        "win": 55, "top3": 85, "score_rank": 1}

class ScoringEngineTests(unittest.TestCase):
    def test_a_escape_known_full(self):
        r=evaluate_model('a_escape', BASE)
        self.assertEqual(r['known_lead_subtotal'], 40)
        self.assertIsNone(r['score'])
        self.assertFalse(r['final_score_allowed'])
    def test_a_makuri_dominant_unmet_partial_unknown(self):
        r=evaluate_model('a_makuri', BASE)
        self.assertEqual(r['components']['dominant_method']['points'], None)
        self.assertEqual(r['components']['race_first']['points'], None)
    def test_a_sashi_roles_scenario(self):
        d=dict(BASE, sashi=8, escape=2, mark=1, sashi_rank=1, win=45, top3=75)
        r=evaluate_model('a_sashi', d)
        self.assertEqual(r['known_lead_subtotal'], 40)
    def test_s_escape_full(self):
        d=dict(BASE, win=45, top3=75)
        self.assertEqual(evaluate_model('s_escape', d)['known_lead_subtotal'], 35)
    def test_s_makuri_full(self):
        d=dict(BASE, makuri=8, escape=2, sashi=1, makuri_rank=1, B=5, B_rank=2, win=45, top3=75)
        r=evaluate_model('s_makuri', d)
        self.assertEqual(r['known_lead_subtotal'], 35)
    def test_s_sashi_full(self):
        d=dict(BASE, sashi=8, escape=2, makuri=1, sashi_rank=1, win=35, top3=65)
        r=evaluate_model('s_sashi', d)
        self.assertEqual(r['known_lead_subtotal'], 35)
    def test_missing_keeps_unknown(self):
        r=evaluate_model('a_escape', {"escape":8,"B":8,"B_rank":1,"win":55,"top3":85,"score_rank":1})
        self.assertIn('dominant_method', r['unresolved_conditions'])
        self.assertIsNone(r['score'])
    def test_partial_below_threshold_not_zero(self):
        d=dict(BASE, win=20, top3=40, score_rank=2)
        r=evaluate_model('a_escape', d)
        self.assertIsNone(r['components']['win']['points'])
        self.assertIsNone(r['components']['top3']['points'])
        self.assertIsNone(r['components']['score_rank_first']['points'])
    def test_invalid_negative(self):
        with self.assertRaises(ValueError): evaluate_model('a_escape', dict(BASE, escape=-1))
    def test_invalid_percentage(self):
        with self.assertRaises(ValueError): evaluate_model('a_escape', dict(BASE, win=101))
    def test_invalid_rank(self):
        with self.assertRaises(ValueError): evaluate_model('a_escape', dict(BASE, score_rank=0))
    def test_f2_out_of_scope(self):
        self.assertEqual(evaluate_model('a_escape', BASE, meeting='F2')['status'], 'out_of_scope')
    def test_unknown_model(self):
        with self.assertRaises(ValueError): evaluate_model('x', BASE)
    def test_all_three_models(self):
        self.assertEqual(len(evaluate_all('A1', BASE)), 3)
    def test_s_grade_f2_none(self):
        self.assertEqual(evaluate_all('S1', BASE, meeting='F2'), {})

if __name__=='__main__': unittest.main()
