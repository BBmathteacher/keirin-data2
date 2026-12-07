# Ver.0.94

- Added `scoring_engine.py` for the six A/S F1 scenario models.
- Implemented the explicitly documented full-condition points for the lead role: dominant method and minimum count, race-leading method rank, win-rate threshold, top-three-rate threshold, and race competitive-score rank first.
- Added `evaluate_all()` to dispatch the three scenarios for A1/A2 and S1/S2/SS (F1 only).
- Kept partial thresholds, partner scoring, line scoring, opponent definitions, bank scoring, and race-type scoring unresolved where the source rules do not specify enough detail.
- Final score and rank remain disabled. Output is a research subtotal of only known, earned lead-role points.
- Added 15 unit tests; all inherited and new tests pass.
