"""Build immutable A1/A2 method-specific bank point tables from the shared rollup."""
import argparse
from datetime import date, datetime
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re

from provenance import timestamp
from scoring.v22.official.banks import JST, INITIAL, bank_adjustment, period_for, publish
from scoring.a12.engine import MODELS, RULES


def build_version(source, version, *, initial=False, published_at=None, group="a12", rules=RULES):
    raw = source.read_bytes()
    rows = [row for row in json.loads(raw) if row["group"] == group]
    if not rows or len({row["bank_code"] for row in rows}) != len(rows) or any(
            not re.fullmatch("[0-9]{2}", row["bank_code"]) for row in rows):
        raise ValueError("expected one row per bank in the requested group")
    if initial and version != INITIAL:
        raise ValueError("only November can bootstrap the registry")
    window = ("2026-11-01", "2026-11-30") if initial else period_for(version)
    if {(r["period_start"], r["period_end"]) for r in rows} != {window}:
        raise ValueError("wrong archive period")
    available = max(timestamp(row["available_at"]) for row in rows)
    if available.astimezone(JST).date() <= date.fromisoformat(window[1]):
        raise ValueError("availability precedes completion of the window")
    if not initial:
        available = max(available, timestamp(published_at))
    venues = {r["bank_code"]: r for r in rows if r["statistics_status"] == "complete"}
    if not venues:
        raise ValueError("no complete bank data")
    methods = {}
    for model in MODELS:
        counts = {code: (r[f"{model}_wins"], r["winner_count"]) for code, r in venues.items()}
        if any(type(a) is not int or type(b) is not int or not 0 <= a <= b or b == 0 for a, b in counts.values()):
            raise ValueError("invalid win count or denominator")
        shares = {code: Fraction(*v) for code, v in counts.items()}
        methods[model] = {}
        for code, share in sorted(shares.items()):
            ranks = dict(rank=1 + sum(x > share for x in shares.values()),
                         bottom_rank=1 + sum(x < share for x in shares.values()))
            points, overlap = bank_adjustment(ranks, rules["bank"])
            methods[model][code] = dict(ranks, wins=counts[code][0], winner_count=counts[code][1],
                                        points=points, overlap=overlap)
    return dict(version=version, group=group, period_start=window[0], period_end=window[1], methods=methods,
                available_at=available.isoformat(), source_sha256=sha256(raw).hexdigest())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("version")
    p.add_argument("--source", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--initial", action="store_true")
    p.add_argument("--group", choices=("a12", "s"), default="a12")
    a = p.parse_args()
    rules = RULES
    if a.group == "s":
        from scoring.s_official.engine import RULES as rules
    publish(a.out, a.version, build_version(a.source, a.version, initial=a.initial, group=a.group, rules=rules,
                                            published_at=datetime.now(JST).isoformat(timespec="seconds")))


if __name__ == "__main__":
    main()
