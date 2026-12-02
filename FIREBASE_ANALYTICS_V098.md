# Ver.0.98 Firebase / ANALYTICS 接続仕様

- Firestore collection: `keirin_analytics_runs`
- Document ID: workflow input `run_id`
- Schema: `0.98`
- Status: `research_partial`
- `final_score_allowed`: always false
- Payload: versioned model-result JSON; only the seven known model IDs are accepted.

## GitHub Actions secrets
Repository Settings → Secrets and variables → Actions:
- `FIREBASE_PROJECT_ID`: Firebase project ID
- `FIREBASE_SERVICE_ACCOUNT_JSON`: service-account JSON content

Do not commit the service-account key or paste it into chat. Grant only the minimum Firestore write permissions.

## Operation
1. Prepare a JSON payload file (default `analytics_payload.json`).
2. Open Actions → Publish scoring result to Firebase Analytics.
3. Supply a unique run_id.
4. First run with `publish_firestore=false` to validate the workflow.
5. After secrets are configured, set `publish_firestore=true`.

The Analytics frontend should read `status` and `final_score_allowed`; while false, show provisional analysis only and do not display final ranks or betting recommendations.

## Scope
This adds a Firestore publishing adapter and manual workflow. Actual cloud writes, Firebase Hosting, and frontend consumption remain pending until secrets, payload source, and Analytics UI are configured.
