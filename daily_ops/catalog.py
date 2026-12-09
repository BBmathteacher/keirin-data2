"""Pinned catalog of the seven approved models (Scoring Ver.3.0) (identity used by approvals as catalog_sha256).

The catalog records the SHA-256 of every rule and engine file the seven models load, the rank policy
and the 100-point conversion maxima. Automatic approval refuses to run when a pinned file changed:
a rule change needs a new catalog, which is a reviewed commit.
Regenerate (after an approved change only): python -m daily_ops.catalog --write
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from scoring.seven.models import CURRENT

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "scoring" / "seven" / "model_catalog.json"
# Ver.3.0 engine, rules, bank table and the shared helpers it loads from the preserved Ver.2.2 engine.
FILES = ("scoring/v30/rules.json", "scoring/v30/engine.py", "scoring/v30/oracle.py", "scoring/v30/banks.py",
         "scoring/v30/banks/2026-12.json", "scoring/v22/official/engine.py", "scoring/formal.py",
         "scoring/seven/models.py", "scoring/seven/replay.py", "scoring/seven/rank_policy.json",
         "scoring/seven/ranks.py")
MODELS = CURRENT


def build():
    return {"schema_version": "1", "conversion_version": "1.0",
            "models": [{"name": name, "version": v, "maximum": m} for name, (v, m) in sorted(MODELS.items())],
            "files": {name: sha256((ROOT / name).read_bytes()).hexdigest() for name in FILES}}


def load():
    """(catalog_sha256, approved_models). Raises when the pinned catalog no longer matches the files."""
    raw = PATH.read_bytes()
    pinned = json.loads(raw)
    if pinned != build():
        changed = sorted(n for n, h in build()["files"].items() if pinned.get("files", {}).get(n) != h)
        raise ValueError(f"model catalog differs from the current rules: {changed}")
    digest = sha256(raw).hexdigest()
    return digest, [{"name": m["name"], "version": m["version"], "catalog_sha256": digest}
                    for m in pinned["models"]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if args.write:
        PATH.write_text(json.dumps(build(), indent=2) + "\n", encoding="utf-8")
    print(load()[0])


if __name__ == "__main__":
    main()
