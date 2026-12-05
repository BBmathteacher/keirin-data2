import unittest
from model_rules import load_models,models_for,describe
class ModelsTest(unittest.TestCase):
 def test_count(self): self.assertEqual(len(load_models()['models']),7)
 def test_caps(self):
  for k,v in load_models()['models'].items():
   if k!='challenge_escape':
    self.assertEqual(sum(v['caps'].values()),110)
    self.assertEqual(sum(x['points'] if isinstance(x,dict) else x for x in v['lead_full_conditions'].values()),v['caps']['lead'])
 def test_scope(self):
  self.assertEqual(len(models_for('A1','F1')),3); self.assertEqual(models_for('S2','F2'),[]); self.assertEqual(models_for('L1'),[])
 def test_no_score(self): self.assertIsNone(describe('A1')['score'])
 def test_roles(self): self.assertEqual(load_models()['models']['s_sashi']['lead_role'],'second')
