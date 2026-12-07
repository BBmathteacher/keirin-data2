# Ver.0.99 ANALYTICS read-back and integration verification

## Added
- Firestore read-back verifier for documents written by Ver.0.98.
- Strict contract checks for schema version, run ID, status and model payload.
- Guardrail: score/rank remain null and final_score_allowed remains false.
- Offline fake-Firestore tests.
- Manually triggered GitHub Actions workflow with an explicit live-read toggle.

## Live verification
1. Configure GitHub Actions repository secrets:
   - FIREBASE_PROJECT_ID
   - FIREBASE_SERVICE_ACCOUNT_JSON
2. Run the Ver.0.98 publishing workflow with a prepared payload and unique run_id.
3. Run "Verify Firebase Analytics read-back".
4. First use live_firestore=false for offline tests. Set true only after secrets are configured.
5. A successful live run confirms Firestore read access and document shape, not the Analytics web UI.

## Still not included
- Actual Firebase Hosting deployment or Analytics frontend query/rendering.
- Production Firebase connection test (requires the repository secrets and an existing Firestore document).
- Final scoring/ranking or betting recommendations. Those remain disabled until the scoring rules are approved and validated.
