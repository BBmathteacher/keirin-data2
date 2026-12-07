"""Export pipeline artifacts using the existing Firestore research contract."""
import json

from audit_v06 import load
from scripts.publish_analytics import build_document, publish_document
from scripts.verify_analytics import read_document, validate_document


# Leave headroom below Firestore's 1 MiB document limit for field overhead.
DOCUMENT_BUDGET = 800_000
PIPELINE_FORMAT = "research_pipeline_v1"


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False)


def build_payload(output):
    analysis = json.loads((output / "analysis" / "models.json").read_text(encoding="utf-8"))
    summary = json.loads((output / "audit" / "summary.json").read_text(encoding="utf-8"))
    models = {}
    evaluated_rows = 0
    for row in analysis:
        if row["final_score_allowed"] is not False:
            raise ValueError("Pipeline contains an approved final score")
        evaluated_rows += bool(row["models"])
        for model_id, model in row["models"].items():
            if set(model) - {"status", "missing", "unresolved", "confirmed_components"}:
                raise ValueError(f"Unexpected research model fields: {model_id}")
            components = model.get("confirmed_components", {})
            if (set(components) - {"dominant_method", "race_first", "win", "top3", "score_rank_first"}
                    or any(type(value) is not int for value in components.values())
                    or (model_id == "challenge_escape" and components)):
                raise ValueError(f"Unexpected research components: {model_id}")
            result = models.setdefault(model_id, {"final_score_allowed": False, "entries": []})
            result["entries"].append({
                "race_id": row["race_id"], "car": row["car"], "grade": row["grade"],
                "status": model["status"], "missing": model["missing"],
                "unresolved": model.get("unresolved", []),
                "confirmed_components": components,
            })

    descriptive = load(output / "analysis" / "riders.csv")
    snapshots = load(output / "audit" / "snapshots.csv")
    races = load(output / "audit" / "races.csv")
    details = json.loads((output / "audit" / "race_details.json").read_text(encoding="utf-8"))
    if len(snapshots) != summary["converted_rows"] or len(races) != summary["races"]:
        raise ValueError("Pipeline audit counts do not match exported records")
    return {
        "version": "0.98",
        "format": PIPELINE_FORMAT,
        "models": models,
        "descriptive": [
            {key: row[key] for key in ("race_id", "car", "grade", "group", "status",
                                       "source_status", "meeting_status", "missing", "total",
                                       "escape_share", "makuri_share", "sashi_share", "mark_share")}
            for row in descriptive
        ],
        "audit": {
            "summary": summary,
            "evaluated_rows": evaluated_rows,
            "races": [
                dict(row, race_name=details[row["race_id"]]["race_name"],
                     start_at=details[row["race_id"]]["start_at"],
                     line_prediction=[{"cars": group}
                                      for group in (details[row["race_id"]]["line_prediction"] or [])])
                for row in races
            ],
            "snapshots": [
                {key: row[key] for key in ("race_id", "car", "snapshot_status", "captured_at",
                                           "start_at", "missing_fields", "eligible_for_review")}
                for row in snapshots
            ],
            "model_statuses": [
                {key: row[key] for key in ("race_id", "car", "status")} for row in analysis
            ],
        },
    }


def export(output, run_id, *, publish=False, firestore_client=None, resume=False):
    payload = build_payload(output)
    document = build_document(payload, run_id, source="run_pipeline")
    validate_document(document, run_id)
    if len(canonical_json(document).encode("utf-8")) > DOCUMENT_BUDGET:
        raise ValueError("Firestore document exceeds the pipeline size budget")

    (output / "firebase").mkdir()
    (output / "firebase" / "payload.json").write_text(canonical_json(payload) + "\n",
                                                        encoding="utf-8")
    if publish:
        try:
            retrieved = None
            if resume:
                try:
                    retrieved = read_document(run_id, firestore_client=firestore_client)
                except FileNotFoundError:
                    pass
            if retrieved is None:
                publish_document(document, firestore_client=firestore_client, create_only=True)
                retrieved = read_document(run_id, firestore_client=firestore_client)
            elif retrieved.get("published_at"):
                # On a retry the existing document retains its original publication time.
                document["published_at"] = retrieved["published_at"]
        except Exception as exc:
            # SDK errors can contain request or credential details.
            raise RuntimeError(
                f"Firestore save/read failed for {run_id} ({type(exc).__name__})"
            ) from None
        if canonical_json(retrieved) != canonical_json(document):
            raise ValueError(f"Firestore readback differs from the saved document: {run_id}")
        (output / "firebase" / "readback.json").write_text(canonical_json(retrieved) + "\n",
                                                            encoding="utf-8")
    return {"run_id": run_id, "status": "verified" if publish else "validated_without_write"}
