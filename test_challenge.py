import unittest
from challenge import evaluate
class Test(unittest.TestCase):
    def run_case(self, a=75,b=40,c=50,r=3): return evaluate({'top3':a,'win':b,'escape':5},{'top3':c,'rank':r})
    def test_base(self): self.assertEqual(self.run_case()['provisional_subtotal'],40)
    def test_below(self): self.assertEqual(self.run_case(74.9,39.9)['provisional_subtotal'],20)
    def test_steps(self): self.assertEqual(self.run_case(78,45,55)['provisional_subtotal'],43)
    def test_caps(self): self.assertEqual(self.run_case(100,100,100,1)['provisional_subtotal'],70)
    def test_negative(self): self.assertEqual(self.run_case(c=0)['checks']['second_top3']['points'],0)
    def test_missing(self): self.assertIsNone(evaluate({})['provisional_subtotal'])
    def test_invalid(self):
        with self.assertRaises(ValueError): self.run_case(a=101)
    def test_rank(self): self.assertEqual(self.run_case(r=4)['checks']['second_rank']['points'],5)
    def test_no_final(self): self.assertIsNone(self.run_case()['score'])
if __name__=='__main__': unittest.main()
