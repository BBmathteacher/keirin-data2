"""Model identities and 100-point conversion maxima, per model version.

Current production scoring is Ver.3.0 (scoring/v30). The earlier versions stay readable so frozen
records and the preserved legacy engines (challenge 2.2, A1/A2 and S 1.0) keep converting with the
maxima they were scored with.
"""
import json
from pathlib import Path

CURRENT_VERSION = "3.0"
_V30 = json.loads((Path(__file__).resolve().parents[1] / "v30" / "rules.json").read_text(encoding="utf-8"))["maxima"]
LEGACY = {"challenge": ("2.2", 120), **{f"{d}_{m}": ("1.0", 115) for d in ("a12", "s")
                                         for m in ("escape", "makuri", "sashi")}}
CURRENT = {model: (CURRENT_VERSION, maximum) for model, maximum in _V30.items()}
VERSIONS = {(m, v): x for m, (v, x) in LEGACY.items()} | {(m, v): x for m, (v, x) in CURRENT.items()}


def maximum(model, version=None):
    """Conversion maximum of a model version (current version when not given)."""
    key = (model, version or CURRENT_VERSION)
    if key not in VERSIONS:
        raise ValueError(f"unknown model version: {key}")
    return VERSIONS[key]
