# ANALYTICS Scoring Engine v1.0 — Research & Validation Release

## Release status
v1.0 Research/Validation Release (not production scoring).

## Verified
- Inherited Python unit-test suite: 134 tests passed locally.
- Firebase publisher/read-back adapters have offline mock tests.
- Final score and rank remain null; final_score_allowed remains false.
- Unresolved rules and unverified source snapshots remain explicitly provisional.

## Limitations
- Scoring configuration is provisional. A/S partner, line, bank, race-type and aggregation rules remain partly unresolved.
- The current pipeline is descriptive/research-oriented and does not establish a complete predictive score for all seven models.
- Live Firebase write/read has not been confirmed; repository secrets and a real Firestore document are required.
- ANALYTICS frontend rendering and Firebase Hosting deployment are not verified.
- No prediction accuracy, hit rate, return rate, or betting performance is claimed.
- Automatic betting and purchase recommendations are not authorized.

## Production gates
1. Approve all scoring rules, caps and grade/meeting scope.
2. Independently recalculate historical races using only pre-race snapshots.
3. Run out-of-sample backtests and report sample size, hit rate, return rate, uncertainty and missing-data coverage.
4. Pass live Firestore write/read verification with least-privilege credentials.
5. Connect and verify the Analytics frontend and Hosting deployment.
6. Complete security and operational monitoring checks.

## Local validation
\`\`\`bash
python -m unittest discover -s . -p 'test_*.py' -v
\`\`\`

Firestore documents remain labeled research_partial. final_score_allowed is false. Do not display final ranks or purchase recommendations while this guard remains false.
