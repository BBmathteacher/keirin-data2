# KEIRIN ANALYZER scoring Ver.0.94

Research-only scoring engine extension based on Ver.0.93 and its provisional model rules.

## Run tests

```bash
python -m unittest -v
```

## Example

```python
from scoring_engine import evaluate_all

lead = {
    "escape": 8, "makuri": 2, "sashi": 1, "mark": 0,
    "B": 9, "B_rank": 1, "win": 55, "top3": 85,
    "score_rank": 1,
}
results = evaluate_all("A1", lead, meeting="F1")
```

For A1/A2 and S1/S2/SS, three scenario evaluations are returned. Supply `<method>_rank` for the race rank of the relevant method (e.g. `makuri_rank`).

## Important limitations

This version scores only source-defined full conditions for the lead role. Below-threshold partial scores are `null` (unresolved), not zero. Partner, line, opponent, bank, and race-type components remain unimplemented because the source specification leaves their detailed scoring incomplete. No final score, grade, bet recommendation, or probability is produced. A/S models are F1-only.

A `known_lead_subtotal` is not comparable to a final 110-point score; it is an audit subtotal of documented points that were earned.
