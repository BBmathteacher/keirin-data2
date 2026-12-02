import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent/"scripts"))
from publish_analytics import validate_payload,build_document,publish_document
class Doc:
 def __init__(self,store,key): self.store,self.key=store,key
 def set(self,data,merge=False): self.store[self.key]=data
class Col:
 def __init__(self,store): self.store=store
 def document(self,key): return Doc(self.store,key)
class Fake:
 def __init__(self): self.store={}
 def collection(self,name): return Col(self.store)
class Tests(unittest.TestCase):
 def payload(self): return {"version":"0.96","models":{"a_escape":{"known_points_only":12,"score":None,"rank":None,"final_score_allowed":False}}}
 def test_valid(self): self.assertTrue(validate_payload(self.payload()))
 def test_unknown_model(self):
  p=self.payload(); p["models"]["fake"]={}
  with self.assertRaises(ValueError): validate_payload(p)
 def test_final_score_rejected(self):
  p=self.payload(); p["models"]["a_escape"]["score"]=80
  with self.assertRaises(ValueError): validate_payload(p)
 def test_final_rank_rejected(self):
  p=self.payload(); p["models"]["a_escape"]["rank"]="S"
  with self.assertRaises(ValueError): validate_payload(p)
 def test_final_flag_rejected(self):
  p=self.payload(); p["models"]["a_escape"]["final_score_allowed"]=True
  with self.assertRaises(ValueError): validate_payload(p)
 def test_bad_run_id(self):
  with self.assertRaises(ValueError): build_document(self.payload(),"bad/id")
 def test_document_contract(self):
  d=build_document(self.payload(),"run_01"); self.assertFalse(d["final_score_allowed"])
 def test_firestore_write(self):
  f=Fake(); d=build_document(self.payload(),"run_01")
  self.assertEqual(publish_document(d,f)["status"],"published")
  self.assertIn("run_01",f.store)
if __name__=="__main__": unittest.main()
