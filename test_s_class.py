import unittest
from s_class import analyze
class TestSClass(unittest.TestCase):
    def setUp(self): self.r=dict(grade='S1',escape=2,makuri=3,sashi=4,mark=1)
    def test_counts(self): self.assertEqual(analyze(self.r,'F1')['total'],10)
    def test_shares(self): self.assertAlmostEqual(sum(analyze(self.r)['shares'].values()),1)
    def test_missing(self): self.assertEqual(analyze(dict(self.r,mark=''))['status'],'missing_data')
    def test_zero(self): self.assertIsNone(analyze(dict(self.r,escape=0,makuri=0,sashi=0,mark=0))['shares']['escape'])
    def test_scope(self): self.assertEqual(analyze(dict(self.r,grade='A1'))['status'],'out_of_scope')
    def test_f2(self): self.assertEqual(analyze(self.r,'F2')['status'],'out_of_scope')
    def test_unverified(self): self.assertEqual(analyze(self.r)['meeting_status'],'unverified')
    def test_invalid(self):
        for v in (-1,1.5,float('nan'),True):
            with self.assertRaises(ValueError): analyze(dict(self.r,sashi=v))
    def test_no_score(self): self.assertIsNone(analyze(self.r)['score'])
