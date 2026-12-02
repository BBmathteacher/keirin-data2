import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent / "scripts"))
from verify_analytics import validate_document, read_document

class Snapshot:
    def __init__(self, data):
        self.data = data
        self.exists = data is not None
    def to_dict(self): return self.data
class Doc:
    def __init__(self, data): self.data = data
    def get(self): return Snapshot(self.data)
class Collection:
    def __init__(self, data): self.data = data
    def document(self, key): return Doc(self.data if self.data and self.data.get("run_id")==key else None)
class FakeFirestore:
    def __init__(self, data): self.data=data
    def collection(self, name): return Collection(self.data)

def sample():
    return {"schema_version":"0.98","run_id":"demo_001","status":"research_partial",
            "final_score_allowed":False,"payload":{"version":"0.96","models":{
                "a_escape":{"known_points_only":12,"score":None,"rank":None,
                            "final_score_allowed":False}}}}

class ReadbackTests(unittest.TestCase):
    def test_valid_document(self):
        self.assertEqual(validate_document(sample(),"demo_001")["run_id"],"demo_001")
    def test_rejects_wrong_schema(self):
        d=sample(); d["schema_version"]="0.99"
        with self.assertRaises(ValueError): validate_document(d,"demo_001")
    def test_rejects_final_score(self):
        d=sample(); d["payload"]["models"]["a_escape"]["score"]=85
        with self.assertRaises(ValueError): validate_document(d,"demo_001")
    def test_rejects_rank(self):
        d=sample(); d["payload"]["models"]["a_escape"]["rank"]="S"
        with self.assertRaises(ValueError): validate_document(d,"demo_001")
    def test_rejects_final_flag(self):
        d=sample(); d["final_score_allowed"]=True
        with self.assertRaises(ValueError): validate_document(d,"demo_001")
    def test_firestore_readback(self):
        d=read_document("demo_001",firestore_client=FakeFirestore(sample()))
        self.assertEqual(d["status"],"research_partial")
    def test_missing_document(self):
        with self.assertRaises(FileNotFoundError):
            read_document("missing",firestore_client=FakeFirestore(None))
    def test_invalid_id(self):
        with self.assertRaises(ValueError):
            read_document("../oops",firestore_client=FakeFirestore(None))

if __name__ == "__main__": unittest.main()
