import unittest
from rule_validation import validate_models
from model_rules import load_models
class RuleValidationTest(unittest.TestCase):
    def test_seven(self): self.assertEqual(len(validate_models()),7)
    def test_caps(self): self.assertEqual([r['nominal_cap'] for r in validate_models()][1:],[110]*6)
    def test_bad_cap(self):
        c=load_models(); c['models']['a_escape']['caps']['lead']=41
        with self.assertRaises(ValueError): validate_models(c)
    def test_bad_lead(self):
        c=load_models(); c['models']['a_escape']['lead_full_conditions']['win']['points']=11
        with self.assertRaises(ValueError): validate_models(c)
    def test_final_disabled(self):
        c=load_models(); c['models']['s_escape']['allow_final']=True
        with self.assertRaises(ValueError): validate_models(c)
