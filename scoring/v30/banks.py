"""Ver.3.0 bank adjustment: one ranking per finishing method over the men's (all classes) observations.

Source: scoring/seven/evidence/2026-12/bank_characteristics.json, rows with group == "men". Each of
escape / makuri / sashi is ranked on its own exact ratio (wins / winner_count, never the rounded
percentage). Ties share the competition rank (1 + number of venues with a strictly larger ratio).
Venues without observations are missing, never 0 %: they get no rank and no adjustment.

  python -m scoring.v30.banks --write   # regenerate banks/2026-12.json from the evidence
"""
import argparse
from datetime import date
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

from provenance import timestamp

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
RULES = json.loads((HERE / "rules.json").read_text(encoding="utf-8"))
METHODS = ("escape", "makuri", "sashi")
EVIDENCE = "scoring/seven/evidence/2026-12/bank_characteristics.json"


def points_for(rank, ranges=None):
    """Points of a competition rank. Ranks past the table (more than 39 ranked venues) get beyond_points (-10)."""
    if not isinstance(rank, int) or rank < 1:
        raise ValueError(f"bank rank must be a positive integer: {rank!r}")
    for last, points in ranges or RULES["bank"]["ranges"]:
        if rank <= last:
            return points
    return RULES["bank"]["beyond_points"]


def rank_methods(counts, names):
    """{method: {venue: {name, ratio, rank, points}}} from {venue: {winners, escape, makuri, sashi}}.
    Venues without winners or with a missing count are not ranked (missing is not 0 %)."""
    methods = {}
    for method in METHODS:
        ratios = {code: Fraction(row[method], row["winners"]) for code, row in counts.items()
                  if row.get("winners") and row.get(method) is not None}
        methods[method] = {
            code: {"name": names.get(code), "ratio": f"{ratio.numerator}/{ratio.denominator}",
                   "rank": (rank := 1 + sum(other > ratio for other in ratios.values())),
                   "points": points_for(rank)}
            for code, ratio in sorted(ratios.items())}
    return methods


def venue_names():
    stored = json.loads((HERE / "banks" / "2026-12.json").read_text(encoding="utf-8"))
    return {code: row["name"] for table in stored["methods"].values() for code, row in table.items()}


def build(path=ROOT / EVIDENCE):
    raw = Path(path).read_bytes()
    rows = [r for r in json.loads(raw) if r["group"] == RULES["bank"]["group"]]
    periods = {(r["period_start"], r["period_end"], r["available_at"]) for r in rows}
    if len(periods) != 1:
        raise ValueError("bank evidence mixes observation periods")
    start, end, available = periods.pop()
    observed = [r for r in rows if r["winner_count"]]
    counts = {r["bank_code"]: {"winners": r["winner_count"], **{m: r[f"{m}_wins"] for m in METHODS}} for r in observed}
    methods = rank_methods(counts, {r["bank_code"]: r["bank_name"] for r in observed})
    return {"version": "2026-12-men", "group": RULES["bank"]["group"], "period_start": start, "period_end": end,
            "available_at": available, "source": EVIDENCE, "source_sha256": sha256(raw).hexdigest(),
            "ranges": RULES["bank"]["ranges"], "methods": methods}


def load_registry(paths=(HERE / "banks",)):
    versions = []
    for folder in paths:
        for path in sorted(Path(folder).glob("*.json")):
            version = json.loads(path.read_text(encoding="utf-8"))
            if version.get("ranges") != RULES["bank"]["ranges"] or set(version.get("methods", {})) != set(METHODS):
                raise ValueError(f"bank version {path.name} does not follow the Ver.3.0 table")
            for table in version["methods"].values():
                for row in table.values():
                    if row["points"] != points_for(row["rank"]):
                        raise ValueError(f"bank version {path.name} disagrees with the Ver.3.0 table")
            versions.append(version)
    return versions


def bank_item(context, registry, method, *, research_bank_cutoff=None):
    """Audit item for one method. Same version choice as the earlier models: the latest observation period
    ending before the race day that was available at the cutoff; missing venue or version -> 0 with flag."""
    cutoff = timestamp(research_bank_cutoff or context["cutoff"])
    day = date.fromisoformat(context["race_date"])
    usable = [v for v in registry if timestamp(v["available_at"]) <= cutoff and date.fromisoformat(v["period_end"]) < day]
    if not usable:
        return {"points": 0, "inputs": {"version": None, "method": method, "missing": True},
                "condition": "bank_unavailable_at_cutoff"}
    latest = max((v["period_end"], timestamp(v["available_at"])) for v in usable)
    chosen = [v for v in usable if (v["period_end"], timestamp(v["available_at"])) == latest]
    if len(chosen) != 1:
        return {"points": None, "inputs": {"version": None, "method": method, "missing": True},
                "condition": "ambiguous_bank_version"}
    version = chosen[0]
    row = version["methods"][method].get(context["venue_code"])
    inputs = {"version": version["version"], "method": method, "available_at": version["available_at"],
              "missing": row is None}
    if row is None:
        return {"points": 0, "inputs": inputs, "condition": "venue_unavailable"}
    return {"points": row["points"], "inputs": inputs | {"rank": row["rank"], "ratio": row["ratio"]},
            "condition": f"{method} ratio competition rank"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    version = build()
    if args.write:
        (HERE / "banks" / "2026-12.json").write_text(json.dumps(version, ensure_ascii=False, indent=1) + "\n",
                                                    encoding="utf-8")
    for method in METHODS:
        top = min(version["methods"][method].values(), key=lambda r: (r["rank"], r["name"]))
        print(method, len(version["methods"][method]), top["name"], top["ratio"])


if __name__ == "__main__":
    main()
