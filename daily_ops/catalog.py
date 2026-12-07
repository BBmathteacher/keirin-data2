"""Pinned catalog of the seven approved models (identity used by approvals as catalog_sha256).

The catalog records the SHA-256 of every rule and engine file the seven models load, the rank policy
and the 100-point conversion maxima. Automatic approval refuses to run when a pinned file changed:
a rule change needs a new catalog, which is a reviewed commit.
Regenerate (after an approved change only): python -m daily_ops.catalog --write
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "scoring" / "seven" / "model_catalog.json"
FILES = ("scoring/a12/rules.json", "scoring/a12/engine.py", "scoring/s_official/rules.json",
         "scoring/s_official/engine.py", "scoring/v22/official/rules.json", "scoring/v22/official/engine.py",
         "scoring/seven/replay.py", "scoring/seven/rank_policy.json", "scoring/seven/ranks.py")
MODELS = {"challenge": ("2.2", 120), **{f"{d}_{s}": ("1.0", 115) for d in ("a12", "s")
                                         for s in ("escape", "makuri", "sashi")}}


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
