"""Publish research-only scoring results to Firestore."""
from __future__ import annotations
import argparse, json, os, re
from datetime import datetime, timezone
from pathlib import Path

ALLOWED_MODELS={"challenge_escape","a_escape","a_makuri","a_sashi","s_escape","s_makuri","s_sashi"}
COLLECTION_DEFAULT="keirin_analytics_runs"

def validate_payload(payload):
    if not isinstance(payload,dict) or payload.get("version") not in {"0.96","0.98"}:
        raise ValueError("unsupported payload")
    models=payload.get("models")
    if not isinstance(models,dict) or not models: raise ValueError("models must be non-empty")
    unknown=set(models)-ALLOWED_MODELS
    if unknown: raise ValueError(f"unknown models: {sorted(unknown)}")
    for mid,result in models.items():
        if not isinstance(result,dict): raise ValueError(f"{mid} must be an object")
        if result.get("score") is not None or result.get("rank") is not None:
            raise ValueError(f"{mid}: final score/rank must remain null")
        if result.get("final_score_allowed") is True:
            raise ValueError(f"{mid}: final scoring is not approved")
    return payload

def build_document(payload,run_id,source="github-actions"):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}",run_id): raise ValueError("invalid run_id")
    return {"schema_version":"0.98","run_id":run_id,"source":source,
            "published_at":datetime.now(timezone.utc).isoformat(),
            "status":"research_partial","final_score_allowed":False,
            "payload":validate_payload(payload)}

def publish_document(document,firestore_client=None,collection=COLLECTION_DEFAULT):
    if firestore_client is None:
        try:
            import firebase_admin
            from firebase_admin import credentials,firestore
        except ImportError as exc: raise RuntimeError("Install firebase-admin") from exc
        if not firebase_admin._apps:
            raw=os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON")
            if not raw: raise RuntimeError("FIREBASE_SERVICE_ACCOUNT_JSON secret missing")
            account=json.loads(raw)
            firebase_admin.initialize_app(credentials.Certificate(account),{
                "projectId":os.environ.get("FIREBASE_PROJECT_ID") or account.get("project_id")})
        firestore_client=firestore.client()
    firestore_client.collection(collection).document(document["run_id"]).set(document,merge=True)
    return {"collection":collection,"document_id":document["run_id"],"status":"published"}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--input",required=True); p.add_argument("--run-id",required=True)
    p.add_argument("--collection",default=COLLECTION_DEFAULT); a=p.parse_args()
    payload=json.loads(Path(a.input).read_text(encoding="utf-8"))
    print(json.dumps(publish_document(build_document(payload,a.run_id),collection=a.collection)))
if __name__=="__main__": main()
