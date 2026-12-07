import unittest
from pipeline import run
class PipelineTest(unittest.TestCase):
    def rider(self,grade):
        return dict(race_id='r',car='1',grade=grade,escape='1',makuri='2',sashi='3',mark='4',first='1',second='1',third='1',other='7',win='10',top2='20',top3='30')
    def test_groups(self):
        for grade,group in [('A3','challenge'),('A1','a_class'),('S2','s_class'),('L1','out_of_scope')]:
            races,rows=run([self.rider(grade)],[]); self.assertEqual(rows[0]['group'],group); self.assertIn('line_missing',races[0]['flags'])
    def test_missing(self):
        r=self.rider('A1'); r['escape']=''; self.assertEqual(run([r],[])[1][0]['status'],'missing_data')
    def test_f1(self):
        self.assertEqual(run([self.rider('S2')],[],{'r':'F1'})[1][0]['meeting_status'],'verified_f1')
    def test_non_f1(self):
        self.assertEqual(run([self.rider('S2')],[],{'r':'F2'})[1][0]['status'],'out_of_scope')
    def test_invalid(self):
        r=self.rider('A3'); r['escape']='-1'; self.assertEqual(run([r],[])[1][0]['status'],'invalid')
