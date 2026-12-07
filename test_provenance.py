import unittest
from provenance import inspect,features,REQUIRED
class TestProvenance(unittest.TestCase):
    def row(self):
        return dict.fromkeys(REQUIRED,'0') | dict(record_type='pre_race',source_status='verified_pre_race',source_url='https://example.org',captured_at='2026-12-02T08:00:00+09:00',start_at='2026-12-02T09:00:00+09:00')
    def test_verified(self): self.assertTrue(inspect(self.row())['eligible_for_review'])
    def test_missing(self): self.assertFalse(inspect(self.row()|{'B':''})['eligible_for_review'])
    def test_late(self): self.assertEqual(inspect(self.row()|{'captured_at':'2026-12-02T09:00:00+09:00'})['snapshot_status'],'late_snapshot')
    def test_timezone(self): self.assertEqual(inspect(self.row()|{'captured_at':'2026-12-02T08:00:00'})['snapshot_status'],'invalid_timestamp')
    def test_result(self): self.assertEqual(inspect(self.row()|{'record_type':'result'})['snapshot_status'],'result_excluded')
    def test_unverified(self): self.assertFalse(inspect({})['eligible_for_review'])
    def test_whitelist(self): self.assertNotIn('finish',features({'finish':1,'car':2}))
