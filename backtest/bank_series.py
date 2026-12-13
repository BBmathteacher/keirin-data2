"""Two separately stored research series of the bank item (research only; nothing here reaches production).

  timeline     Time-consistent scoring. The Ver.3.0 engine and its bank registry, unchanged; the engine
               chooses the bank version at its own cutoff (one second before the scheduled start), so only a
               version available before the start and observed before the race day is used. November: no
               version qualifies (no bank adjustment). December: the 2026-12 version from its availability
               (2026-12-05 21:11:51 JST) on.
  sensitivity  Retrospective bank sensitivity. The 2026-12 bank characteristics applied to every race as a
               research-only in-memory copy (points scaled 100 / 75 / 50 / 25 %, and 0 % = no bank). The copy
               differs from the stored version only in its observation end date, so that the engine's
               version choice accepts it for races inside or before the observation period. This includes
               future information (the races' own results can be in the bank statistics) and is a reference
               analysis only.

The engine (scoring/v30) and its safety checks are not changed: the series differ only in what this research
code hands to the engine. load_registry() never returns the research copy.

  python -m backtest.bank_series score --store store/2026-11 --series timeline|sensitivity
  python -m backtest.bank_series verify --store store/2026-11 --series ...

Output: store/{month}/series/{timeline|sensitivity}/{condition}.json.gz and summary.json (counts only).
"""
import argparse
import json
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from backtest.retro_v30 import encoded, read_gz, scaled_registry, score_mode, write_gz

SENSITIVITY = {"100": ("bank", Fraction(1)), "75": ("bank_75", Fraction(3, 4)), "50": ("bank_50", Fraction(1, 2)),
               "25": ("bank_25", Fraction(1, 4)), "0": ("no_bank", None)}
SERIES = {
    "timeline": {"conditions": ("timeline",), "future_information": False,
                 "rule": "当時利用可能なバンク版のみ（発走1秒前の時点で利用可能、かつ観測期間が発走日より前に終わる版）。"
                         "エンジンの選択規則のまま。"},
    "sensitivity": {"conditions": tuple(SENSITIVITY), "future_information": True,
                    "rule": "2026-12版のバンク特性を研究専用として全レースへ適用（100・75・50・25・0%）。"
                            "未来情報を含む参考分析で、正式運用には使わない。"},
}
RESEARCH_PERIOD_END = "1900-01-01"  # research copy only: accepted by the version choice for any race day


def research_registry(factor):
    """In-memory, research-only copy of the bank versions with the points scaled and the observation end date
    moved (the only change), flagged so it can never be mistaken for a stored version."""
    if factor is None:
        return []
    return [dict(v, period_end=RESEARCH_PERIOD_END, research_only=True, observed_period_end=v["period_end"])
            for v in scaled_registry(factor)]


def score_condition(entries, series, condition):
    if series == "timeline":
        from scoring.v30.banks import load_registry
        document = score_mode(entries, "bank", registry=load_registry(), bank_at="start")
    else:
        mode, factor = SENSITIVITY[condition]
        document = score_mode(entries, mode, registry=research_registry(factor), bank_at="capture")
    meta = SERIES[series]
    return document | {"series": series, "condition": condition, "future_information": meta["future_information"],
                       "bank_rule": meta["rule"], "research_only": True}


def bank_use(document):
    applied = Counter()
    for c in document["candidates"]:
        if c["status"] == "scored":
            audit = json.loads(c["item_audit"]) if isinstance(c["item_audit"], str) else c["item_audit"]
            applied[str((audit.get("bank") or {}).get("condition", "none"))] += 1
    return dict(sorted(applied.items()))


def entries_of(store):
    return [read_gz(p) for p in sorted((store / "entries").glob("*.json.gz"))]


def score(store, series):
    out = store / "series" / series
    summary = {"series": series, **SERIES[series], "conditions": {}}
    for condition in SERIES[series]["conditions"]:
        document = score_condition(entries_of(store), series, condition)
        digest = write_gz(out / f"{condition}.json.gz", document)
        summary["conditions"][condition] = {
            "races": len(document["races"]), "status": dict(Counter(r["status"] for r in document["races"])),
            "ranks": dict(Counter(r["rank"] for r in document["races"] if r["rank"])),
            "bank_item": bank_use(document), "sha256": digest}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", "utf-8")
    print(json.dumps({c: {k: v for k, v in s.items() if k != "sha256"} for c, s in summary["conditions"].items()},
                     ensure_ascii=False))
    return 0


def verify(store, series):
    """Re-score from the stored entries and compare with the stored series files byte for byte."""
    report = {}
    for condition in SERIES[series]["conditions"]:
        stored = read_gz(store / "series" / series / f"{condition}.json.gz")
        again = score_condition(entries_of(store), series, condition)
        report[condition] = sha256(encoded(again).encode()).hexdigest() == sha256(encoded(stored).encode()).hexdigest()
    print(json.dumps(report))
    return 0 if all(report.values()) else 1


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=("score", "verify"))
    cli.add_argument("--store", type=Path, required=True)
    cli.add_argument("--series", choices=tuple(SERIES), required=True)
    args = cli.parse_args(argv)
    return (score if args.command == "score" else verify)(args.store, args.series)


if __name__ == "__main__":
    raise SystemExit(main())
