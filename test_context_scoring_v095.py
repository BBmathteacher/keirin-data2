import unittest
from context_scoring import evaluate_partner,evaluate_line,evaluate_bank,evaluate_race_type,evaluate_context

class ContextScoring095(unittest.TestCase):
 def test_partner_role_second(self): self.assertEqual(evaluate_partner('a_escape',{})['role'],'second')
 def test_partner_role_lead_sashi(self): self.assertEqual(evaluate_partner('s_sashi',{})['role'],'lead')
 def test_partner_points_unresolved(self): self.assertIsNone(evaluate_partner('a_makuri',{'mark':5})['points'])
 def test_line_contest_minus20(self): self.assertEqual(evaluate_line('a_escape',{'direct_contest':True})['known_points'],-20)
 def test_line_no_contest_unresolved(self): self.assertIsNone(evaluate_line('s_sashi',{})['known_points'])
 def test_line_size_valid(self): self.assertEqual(evaluate_line('s_escape',{'main_line_size':4})['main_line_size'],4)
 def test_line_invalid_size(self):
  with self.assertRaises(ValueError): evaluate_line('a_escape',{'main_line_size':-1})
 def test_line_bad_contest(self):
  with self.assertRaises(ValueError): evaluate_line('a_escape',{'direct_contest':'yes'})
 def test_bank_top7_candidate(self): self.assertEqual(evaluate_bank('a_escape',{'name':'豊橋','method_rank':7})['tier_candidate'],'top7')
 def test_bank_points_unresolved(self): self.assertIsNone(evaluate_bank('s_makuri',{'method_rank':1})['points'])
 def test_bank_bad_rank(self):
  with self.assertRaises(ValueError): evaluate_bank('s_escape',{'method_rank':0})
 def test_race_recognized(self): self.assertTrue(evaluate_race_type('a_sashi','準決勝')['recognized_label'])
 def test_race_unknown(self): self.assertFalse(evaluate_race_type('s_escape','特別優秀')['recognized_label'])
 def test_race_points_unresolved(self): self.assertIsNone(evaluate_race_type('a_escape','予選')['points'])
 def test_context_no_final(self): self.assertFalse(evaluate_context('s_sashi')['final_score_allowed'])
 def test_bad_model(self):
  with self.assertRaises(ValueError): evaluate_partner('x',{})

if __name__=='__main__': unittest.main()
