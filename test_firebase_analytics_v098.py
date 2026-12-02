import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent / "scripts"))
from publish_analytics import validate_payload, build_document, publish_document

class FakeDoc:
    def __init__(self, store, key): self.store, self.key = store, key
    def set(self, data, merge=False): self.store[self.key] = data
class FakeCollection:
    def __init__(self, store): self.store=store
    def document(self, key): return FakeDoc(self.store,key)
class FakeFirestore:
    def __init__(self): self.store={}
    def collection(self, name): return FakeCollection(self.store)

class FirebaseAnalyticsTests(unittest.TestCase):
    def valid(self):
        return {"version":"0.96","models":{"a_escape":{
            "known_points_only":15,"score":None,"rank":None,
            "final_score_allowed":False,"status":"research_partial"}}}
    def test_valid_payload(self): self.assertTrue(validate_payload(self.valid()))
    def test_rejects_unknown_model(self):
        p=self.valid(); p["models"]["x_unknown"]={}
        with self.assertRaises(ValueError): validate_payload(p)
    def test_rejects_final_score(self):
        p=self.valid(); p["models"]["a_escape"]["score"]=88
        with self.assertRaises(ValueError): validate_payload(p)
    def test_rejects_final_rank(self):
        p=self.valid(); p["models"]["a_escape"]["rank"]="S"
        with self.assertRaises(ValueError): validate_payload(p)
    def test_rejects_approved_flag(self):
        p=self.valid(); p["models"]["a_escape"]["final_score_allowed"]=True
        with self.assertRaises(ValueError): validate_payload(p)
    def test_run_id_validation(self):
        with self.assertRaises(ValueError): build_document(self.valid(),"bad/id")
    def test_document_contract(self):
        d=build_document(self.valid(),"run_123")
        self.assertEqual(d["schema_version"],"0.98")
        self.assertFalse(d["final_score_allowed"])
        self.assertEqual(d["status"],"research_partial")
    def test_firestore_write(self):
        fake=FakeFirestore(); d=build_document(self.valid(),"run_123")
        result=publish_document(d,firestore_client=fake)
        self.assertEqual(result["status"],"published")
        self.assertIn("run_123",fake.store)
    def test_idempotent_overwrite_key(self):
        fake=FakeFirestore()
        for i in range(2):
            d=build_document(self.valid(),"same_run")
            publish_document(d,firestore_client=fake)
        self.assertEqual(len(fake.store),1)

if __name__ == "__main__": unittest.main()
