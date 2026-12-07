import unittest
from audit_v06 import audit
class Audit(unittest.TestCase):
    def test_missing(self):
        r=dict(race_id='x',car='1',grade='A3',first='1',second='1',third='1',other='1',win='25',top2='50',top3='75')
        a=audit([r],[])[0]; self.assertEqual(a['rate_checked'],3); self.assertEqual(a['rate_mismatch'],0); self.assertIn('line_missing',a['flags']); self.assertIn('snapshot_unverified',a['flags'])
    def test_invalid(self):
        r=dict(race_id='x',car='1',grade='A3',first='0',second='0',third='0',other='0',win='0',top2='0',top3='0')
        self.assertEqual(audit([r],[])[0]['rate_unavailable'],3)
