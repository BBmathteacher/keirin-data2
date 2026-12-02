"""Read-back verifier for Ver.0.98 Firestore analytics documents."""
from __future__ import annotations
import argparse, json, os, re
from typing import Any

COLLECTION_DEFAULT = "keirin_analytics_runs"

def validate_document(doc: dict[str, Any], expected_run_id: str) -> dict[str, Any]:
    if not isinstance(doc, dict):
        raise ValueError("Firestore document is missing or not an object")
    if doc.get("run_id") != expected_run_id:
        raise ValueError("run_id mismatch")
    if doc.get("schema_version") != "0.98":
        raise ValueError("unsupported schema_version")
    if doc.get("status") != "research_partial":
        raise ValueError("unexpected status")
    if doc.get("final_score_allowed") is not False:
        raise ValueError("final_score_allowed must be false")
    payload = doc.get("payload")
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), dict):
        raise ValueError("payload.models is missing")
    for model_id, model in payload["models"].items():
        if not isinstance(model, dict):
            raise ValueError(f"{model_id} must be an object")
        if model.get("score") is not None or model.get("rank") is not None:
            raise ValueError(f"{model_id}: score/rank must remain null")
        if model.get("final_score_allowed") is True:
            raise ValueError(f"{model_id}: final scoring is not approved")
    return doc

def read_document(run_id: str, *, firestore_client=None, collection=COLLECTION_DEFAULT):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", run_id):
        raise ValueError("invalid run_id")
    if firestore_client is None:
        try:
            import firebase_admin
            from firebase_admin import credentials, firestore
        except ImportError as exc:
            raise RuntimeError("Install firebase-admin") from exc
        if not firebase_admin._apps:
            raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON")
            if not raw:
                raise RuntimeError("FIREBASE_SERVICE_ACCOUNT_JSON secret missing")
            account = json.loads(raw)
            firebase_admin.initialize_app(credentials.Certificate(account), {
                "projectId": os.environ.get("FIREBASE_PROJECT_ID") or account.get("project_id")
            })
        firestore_client = firestore.client()
    snapshot = firestore_client.collection(collection).document(run_id).get()
    if not snapshot.exists:
        raise FileNotFoundError(f"Firestore document not found: {run_id}")
    return validate_document(snapshot.to_dict(), run_id)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--run-id", required=True)
    p.add_argument("--collection", default=COLLECTION_DEFAULT)
    a = p.parse_args()
    doc = read_document(a.run_id, collection=a.collection)
    print(json.dumps({
        "status": "verified",
        "run_id": doc["run_id"],
        "schema_version": doc["schema_version"],
        "model_count": len(doc["payload"]["models"]),
        "final_score_allowed": doc["final_score_allowed"],
    }, ensure_ascii=False))

if __name__ == "__main__":
    main()
