import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent/"scripts"))
from verify_analytics import validate_document,read_document
class Snap:
    def __init__(self,d): self.d=d; self.exists=(d is not None)
    def to_dict(self): return self.d
class Doc:
    def __init__(self,d): self.d=d
    def get(self): return Snap(self.d)
class Col:
    def __init__(self,d): self.d=d
    def document(self,k): return Doc(self.d if self.d and self.d.get("run_id")==k else None)
class Fake:
    def __init__(self,d): self.d=d
    def collection(self,n): return Col(self.d)
def sample(): return {"schema_version":"0.98","run_id":"demo_001","status":"research_partial","final_score_allowed":False,"payload":{"version":"0.96","models":{"a_escape":{"known_points_only":12,"score":None,"rank":None,"final_score_allowed":False}}}}
class Tests(unittest.TestCase):
    def test_valid(self): self.assertEqual(validate_document(sample(),"demo_001")["run_id"],"demo_001")
    def test_schema(self):
        d=sample(); d["schema_version"]="0.99"
        with self.assertRaises(ValueError): validate_document(d,"demo_001")
    def test_score(self):
        d=sample(); d["payload"]["models"]["a_escape"]["score"]=85
        with self.assertRaises(ValueError): validate_document(d,"demo_001")
    def test_rank(self):
        d=sample(); d["payload"]["models"]["a_escape"]["rank"]="S"
        with self.assertRaises(ValueError): validate_document(d,"demo_001")
    def test_flag(self):
        d=sample(); d["final_score_allowed"]=True
        with self.assertRaises(ValueError): validate_document(d,"demo_001")
    def test_readback(self): self.assertEqual(read_document("demo_001",firestore_client=Fake(sample()))["status"],"research_partial")
    def test_missing(self):
        with self.assertRaises(FileNotFoundError): read_document("missing",firestore_client=Fake(None))
    def test_bad_id(self):
        with self.assertRaises(ValueError): read_document("../oops",firestore_client=Fake(None))
if __name__=="__main__": unittest.main()
