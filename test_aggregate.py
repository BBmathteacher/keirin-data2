import unittest
from challenge import evaluate_v05

class Aggregate(unittest.TestCase):
    def case(self, bank='防府', race='予選'):
        return evaluate_v05(dict(top3=75,win=40,escape=5),dict(top3=50,rank=3),dict(main_size=3,rival_escape_max=False,rival_rank_first=False,rival_win_highest=False,rival_win=30,other_young_count=0,solo=False,contest=False),dict(bank=bank,race_type=race))
    def test_sum(self): self.assertEqual(self.case()['audit']['observed_subtotal'],75)
    def test_missing(self): self.assertIn('bank',self.case('豊橋')['audit']['missing_components'])
    def test_no_final(self): self.assertIsNone(self.case()['score'])
    def test_no_rank(self): self.assertIsNone(self.case()['rank'])
    def test_version(self): self.assertEqual(self.case()['version'],'0.5-draft')
    def test_missing_subtotal(self): self.assertIsNone(self.case(race='決勝')['provisional_subtotal'])
