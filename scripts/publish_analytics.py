"""Publish research-only scoring results to Firestore.

Never uploads secrets or raw personal data. The app contract intentionally
stores partial evidence only; final scores/ranks remain null until rules are
fully approved.
"""
from __future__ import annotations
import argparse
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ALLOWED_MODELS = {
    "challenge_escape", "a_escape", "a_makuri", "a_sashi",
    "s_escape", "s_makuri", "s_sashi",
}
COLLECTION_DEFAULT = "keirin_analytics_runs"


def validate_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    version = payload.get("version")
    if version not in {"0.96", "0.98"}:
        raise ValueError("unsupported payload version")
    models = payload.get("models")
    audit = payload.get("audit")
    empty_pipeline = (payload.get("format") == "research_pipeline_v1"
                      and isinstance(audit, dict) and audit.get("evaluated_rows") == 0)
    if not isinstance(models, dict) or (not models and not empty_pipeline):
        raise ValueError("models must be a non-empty object")
    unknown = set(models) - ALLOWED_MODELS
    if unknown:
        raise ValueError(f"unknown model ids: {sorted(unknown)}")
    for model_id, result in models.items():
        if not isinstance(result, dict):
            raise ValueError(f"{model_id} must be an object")
        # Enforce research-only contract. Do not publish a guessed final rank.
        if result.get("score") is not None or result.get("rank") is not None:
            raise ValueError(f"{model_id}: final score/rank must remain null")
        if result.get("final_score_allowed") is True:
            raise ValueError(f"{model_id}: final scoring is not approved")
    return payload


def build_document(payload: dict[str, Any], run_id: str, source: str = "github-actions"):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", run_id):
        raise ValueError("run_id must contain only letters, digits, _ or -")
    checked = validate_payload(payload)
    return {
        "schema_version": "0.98",
        "run_id": run_id,
        "source": source,
        "published_at": datetime.now(timezone.utc).isoformat(),
        "status": "research_partial",
        "final_score_allowed": False,
        "payload": checked,
    }


def publish_document(document: dict[str, Any], *, firestore_client=None,
                     collection: str = COLLECTION_DEFAULT, create_only: bool = False):
    if firestore_client is None:
        try:
            import firebase_admin
            from firebase_admin import credentials, firestore
        except ImportError as exc:
            raise RuntimeError("Install firebase-admin to publish to Firestore") from exc
        if not firebase_admin._apps:
            raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON")
            if not raw:
                raise RuntimeError("FIREBASE_SERVICE_ACCOUNT_JSON secret is missing")
            try:
                service_account = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise RuntimeError("FIREBASE_SERVICE_ACCOUNT_JSON is not valid JSON") from exc
            firebase_admin.initialize_app(credentials.Certificate(service_account), {
                "projectId": os.environ.get("FIREBASE_PROJECT_ID") or service_account.get("project_id")
            })
        firestore_client = firestore.client()
    reference = firestore_client.collection(collection).document(document["run_id"])
    if create_only:
        reference.create(document)
    else:
        reference.set(document, merge=True)
    return {"collection": collection, "document_id": document["run_id"], "status": "published"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--collection", default=COLLECTION_DEFAULT)
    args = parser.parse_args()
    payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    doc = build_document(payload, args.run_id)
    result = publish_document(doc, collection=args.collection)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
