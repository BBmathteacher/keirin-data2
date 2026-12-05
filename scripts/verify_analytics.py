from __future__ import annotations
import argparse, json, os, re
from typing import Any
COLLECTION_DEFAULT="keirin_analytics_runs"
def validate_document(doc: dict[str, Any], expected_run_id: str):
    if not isinstance(doc,dict): raise ValueError("missing document")
    if doc.get("run_id")!=expected_run_id: raise ValueError("run_id mismatch")
    if doc.get("schema_version")!="0.98": raise ValueError("unsupported schema_version")
    if doc.get("status")!="research_partial": raise ValueError("unexpected status")
    if doc.get("final_score_allowed") is not False: raise ValueError("final_score_allowed must be false")
    payload=doc.get("payload")
    if not isinstance(payload,dict) or not isinstance(payload.get("models"),dict): raise ValueError("payload.models missing")
    for mid,model in payload["models"].items():
        if not isinstance(model,dict): raise ValueError(f"{mid} must be object")
        if model.get("score") is not None or model.get("rank") is not None: raise ValueError(f"{mid}: score/rank must remain null")
        if model.get("final_score_allowed") is True: raise ValueError(f"{mid}: final scoring not approved")
    return doc
def get_firestore_client():
    try:
        import firebase_admin
        from firebase_admin import credentials,firestore
    except ImportError as exc: raise RuntimeError("Install firebase-admin") from exc
    if not firebase_admin._apps:
        raw=os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON")
        if not raw: raise RuntimeError("FIREBASE_SERVICE_ACCOUNT_JSON secret missing")
        account=json.loads(raw)
        firebase_admin.initialize_app(credentials.Certificate(account),{"projectId":os.environ.get("FIREBASE_PROJECT_ID") or account.get("project_id")})
    return firestore.client()
def read_document(run_id,firestore_client=None,collection=COLLECTION_DEFAULT):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}",run_id): raise ValueError("invalid run_id")
    if firestore_client is None:
        firestore_client = get_firestore_client()
    snap=firestore_client.collection(collection).document(run_id).get()
    if not snap.exists: raise FileNotFoundError(f"Firestore document not found: {run_id}")
    return validate_document(snap.to_dict(),run_id)
def main():
    p=argparse.ArgumentParser(); p.add_argument("--run-id",required=True); p.add_argument("--collection",default=COLLECTION_DEFAULT); a=p.parse_args()
    d=read_document(a.run_id,collection=a.collection)
    print(json.dumps({"status":"verified","run_id":d["run_id"],"schema_version":d["schema_version"],"model_count":len(d["payload"]["models"]),"final_score_allowed":d["final_score_allowed"]}))
if __name__=="__main__": main()
