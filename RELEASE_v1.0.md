# ANALYTICS Scoring Engine v1.0 — Research & Validation Release

## Release status
**v1.0 Research/Validation Release (not production scoring).**

The release consolidates the current Python research pipeline, seven-model configuration, partial scoring integrations, data-quality checks, and Firebase publishing/read-back adapters.

## Verified in this release
- Full inherited Python unit-test suite: 134 tests passed in the local release build.
- Research-only Firestore publisher and read-back verifier have offline mock tests.
- Final score and rank remain null; final_score_allowed remains false.
- Missing, unverified, or unresolved rules are not silently promoted to zero or treated as approved scores.

## Important limitations
- Scoring configuration remains provisional. Some A/S partner, line, bank, race-type, and aggregation rules are unresolved.
- The current CSV pipeline is descriptive/research-oriented; it does not establish a complete, validated predictive score for all seven models.
- No live Firebase write/read has been confirmed in this release. That requires repository secrets and a real Firestore document.
- The ANALYTICS frontend read/render flow and Firebase Hosting deployment have not been verified.
- No real-world prediction accuracy, return rate, or betting performance is claimed.
- This release does not authorize automatic betting or purchase recommendations.

## Release gates before production
1. Resolve and approve every scoring rule, including caps and grade/meeting scope.
2. Independently recalculate a representative historical dataset using only pre-race snapshots.
3. Run out-of-sample backtests and publish sample size, hit rate, return rate, confidence intervals, and missing-data coverage.
4. Configure least-privilege Firebase credentials and pass live Firestore write/read verification.
5. Connect the Analytics frontend and verify display against stored documents.
6. Complete security, access-control, and operational monitoring checks.

## Reproducible local validation
```bash
python -m unittest discover -s . -p 'test_*.py' -v
```

## Firestore safety contract
Collection: `keirin_analytics_runs`

Documents are labeled `research_partial`. `final_score_allowed` is false. Do not display final ranks or purchase recommendations while this guard remains false.
