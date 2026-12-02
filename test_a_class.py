import unittest
from a_class import analyze
class TestAClass(unittest.TestCase):
    def setUp(self): self.r=dict(grade='A1',escape=2,makuri=3,sashi=4,mark=1)
    def test_counts(self): self.assertEqual(analyze(self.r)['total'],10)
    def test_shares(self): self.assertAlmostEqual(sum(analyze(self.r)['shares'].values()),1)
    def test_missing(self): self.assertIsNone(analyze(dict(self.r,mark=''))['total'])
    def test_zero(self): self.assertIsNone(analyze(dict(grade='A2',escape=0,makuri=0,sashi=0,mark=0))['shares']['escape'])
    def test_scope(self): self.assertEqual(analyze(dict(self.r,grade='S1'))['status'],'out_of_scope')
    def test_invalid(self):
        for v in (-1,1.5,float('nan'),True):
            with self.assertRaises(ValueError): analyze(dict(self.r,sashi=v))
    def test_no_score(self): self.assertIsNone(analyze(self.r)['score'])
