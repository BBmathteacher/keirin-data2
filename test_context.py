import unittest
from challenge import evaluate_v04
class Context(unittest.TestCase):
    def case(self, bank='防府', race='予選'):
        return evaluate_v04(dict(top3=75,win=40,escape=5),dict(top3=50,rank=3),dict(main_size=3,rival_escape_max=False,rival_rank_first=False,rival_win_highest=False,rival_win=30,other_young_count=0,solo=False,contest=False),dict(bank=bank,race_type=race))
    def test_positive(self): self.assertEqual(self.case()['provisional_subtotal'],75)
    def test_negative(self): self.assertEqual(self.case('四日市')['provisional_subtotal'],45)
    def test_mild(self): self.assertEqual(self.case('松阪')['provisional_subtotal'],50)
    def test_race(self):
        for race in ['準決勝','一般','選抜']: self.assertEqual(self.case(race=race)['checks']['race_type']['points'],5)
    def test_unknown_bank(self): self.assertIn('bank',self.case('豊橋')['missing'])
    def test_unknown_race(self): self.assertIsNone(self.case(race='決勝')['provisional_subtotal'])
    def test_missing(self): self.assertIsNone(self.case(None,None)['provisional_subtotal'])
    def test_invalid(self):
        with self.assertRaises(ValueError): self.case(123)
    def test_no_final(self): self.assertIsNone(self.case()['score'])
