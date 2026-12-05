import unittest
from challenge import evaluate_v03
class Lines(unittest.TestCase):
    def case(self, **kw):
        line=dict(main_size=3,rival_escape_max=False,rival_rank_first=False,rival_win_highest=False,rival_win=30,other_young_count=0,solo=False,contest=False); line.update(kw)
        return evaluate_v03(dict(top3=75,win=40,escape=5),dict(top3=50,rank=3),line)
    def test_base(self): self.assertEqual(self.case()['provisional_subtotal'],45)
    def test_four(self): self.assertEqual(self.case(main_size=4)['provisional_subtotal'],50)
    def test_two(self): self.assertEqual(self.case(main_size=2)['provisional_subtotal'],40)
    def test_rivals(self): self.assertEqual(self.case(rival_escape_max=True,rival_rank_first=True)['provisional_subtotal'],35)
    def test_win_boundary(self): self.assertEqual(self.case(rival_win=40)['checks']['rival_win']['points'],0)
    def test_win_cap(self): self.assertEqual(self.case(rival_win=100)['checks']['rival_win']['points'],-10)
    def test_highest(self): self.assertEqual(self.case(rival_win_highest=True)['checks']['rival_win']['points'],-5)
    def test_young(self): self.assertEqual(self.case(other_young_count=2)['provisional_subtotal'],35)
    def test_solo(self): self.assertEqual(self.case(main_size=1,solo=True)['provisional_subtotal'],35)
    def test_contest(self): self.assertEqual(self.case(contest=True)['provisional_subtotal'],25)
    def test_missing(self): self.assertIsNone(self.case(contest=None)['provisional_subtotal'])
    def test_invalid(self):
        with self.assertRaises(ValueError): self.case(other_young_count=-1)
    def test_conflict(self):
        with self.assertRaises(ValueError): self.case(solo=True)
    def test_no_final(self): self.assertIsNone(self.case()['score'])
