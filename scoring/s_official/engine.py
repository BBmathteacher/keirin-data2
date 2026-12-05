"""Official S-class F1 policy using the shared race scoring mechanics."""
import json
from pathlib import Path
from scoring.a12.engine import score_race as shared_score

HERE = Path(__file__).parent
RULES = json.loads((HERE / "rules.json").read_text(encoding="utf-8"))


def score_race(rows, cutoff, registry, annotation=None, *, research_bank_cutoff=None):
    return shared_score(rows, cutoff, registry, annotation, rules=RULES, research_bank_cutoff=research_bank_cutoff)
