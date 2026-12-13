"""Research statistics for BACK DATA (research view only; never mixed with the official statistics).

Reads what is already stored in the private research store (entries, results, the scores of the five bank
conditions) and builds one document per month holding aggregate counts only: no rider names, car numbers,
picks or single-race data. Nothing is scored again here and nothing is fetched.

Rows are per race day, so the app can total any week or month:
  rows:     [day, condition, rank, model, kind, races, settled, hits, returned_flat_100]
  coverage: [day, races, riders, annotated, races_with_missing_items, results, scored, excluded, unscored,
             not_scored_division]
A purchase at the current rank stakes is the flat 100 yen figure times stake/100 (every payout is a multiple
of 10 yen and every stake a multiple of 100 yen, so the product is exact), so it is not stored twice.
"""
import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from backtest.retro_v30 import KINDS, missing_items, read_gz
from backtest.stored_v30 import outcome

FORMAT = "kr_research_backdata_v1"
# timeline: time-consistent series (only the bank versions available at the time). 100 / 75 / 50 / 25 / 0:
# retrospective sensitivity series (the 2026-12 bank characteristics applied to every race; future information).
CONDITIONS = (("timeline", "timeline"), ("100", "sensitivity"), ("75", "sensitivity"), ("50", "sensitivity"),
              ("25", "sensitivity"), ("0", "sensitivity"))
RANKS = ("SS", "S", "A", "B", "ランク外")
MODELS = ("challenge", "a12_escape", "a12_makuri", "a12_sashi", "s_escape", "s_makuri", "s_sashi")
LABEL = "研究用・遡及採点（発走後取得）"
NOTES = {
    "after_start": "出走表はすべて発走後に取得したもの（事後取得）。競走得点・勝率・連対率・ライン等は取得時点の掲載値で、"
                   "発走前の値と一致する保証はない。正式な事前採点ではない。",
    "not_official": "研究用の遡及採点で、正式運用成績とは合算しない。",
    "policy": "現行条件は、承認済みのランク別購入額（SS・S 2,000円、A 1,000円、B 500円）を適用開始日に関係なく過去レースへ"
              "当てはめた参考値。",
}
# Keys that would carry single-race or rider data; the document must contain none of them.
FORBIDDEN = {"lead", "partner", "cars", "car_number", "rider", "rider_name", "name", "places", "payouts",
             "capture_id", "rows_raw", "venue_code", "race_number"}


def score_paths(month_dir):
    """Score files of the two series (backtest.bank_series): series/timeline/timeline.json.gz and
    series/sensitivity/{100,75,50,25,0}.json.gz."""
    paths = {label: month_dir / "series" / series / f"{label}.json.gz" for label, series in CONDITIONS}
    missing = [label for label, path in paths.items() if not path.exists()]
    if missing:
        raise FileNotFoundError(f"score files missing for conditions {missing}")
    return paths


def load_results(month_dir):
    """results/ (collected for research) and results_official/ (stored official results; used where both)."""
    results = {}
    for folder in ("results", "results_official"):
        for path in sorted((month_dir / folder).glob("*.json.gz")):
            for row in read_gz(path)["races"]:
                results[(row["race_date"], row["venue_code"], row["race_number"])] = row
    return results


def bank_applied(candidates):
    """Scored candidates whose bank item gave points from a bank version (not unavailable / venue missing)."""
    applied = total = 0
    for c in candidates:
        if c["status"] != "scored":
            continue
        total += 1
        audit = json.loads(c["item_audit"]) if isinstance(c["item_audit"], str) else c["item_audit"]
        bank = audit.get("bank") or {}
        applied += str(bank.get("condition", "")).endswith("ratio competition rank")
    return {"scored_candidates": total, "bank_applied": applied}


def build(month_dir, source_commit, code_ref, generated_at, stakes):
    month_dir = Path(month_dir)
    month = month_dir.name
    results = load_results(month_dir)
    cells = defaultdict(lambda: [set(), 0, 0, 0])  # races, settled, hits, returned
    states = Counter()
    bank = {}
    status_by_day = {}
    for label, path in score_paths(month_dir).items():
        document = read_gz(path)
        bank[label] = bank_applied(document["candidates"])
        statuses = defaultdict(Counter)
        for race in document["races"]:
            statuses[race["race_date"]][race["status"]] += 1
            if race["status"] != "scored":
                continue
            key = (race["race_date"], race["venue_code"], race["race_number"])
            rank = race["rank"] if race["rank"] in RANKS else "ランク外"
            for kind in KINDS:
                state, yen = outcome(kind, [int(race["lead"]), int(race["partner"])], results.get(key))
                states[(label, state)] += 1
                cell = cells[(race["race_date"], label, rank, race["model_id"], kind)]
                cell[0].add(key)
                if state in ("hit", "miss"):
                    cell[1] += 1
                    cell[2] += state == "hit"
                    cell[3] += yen
        if label == "timeline":
            status_by_day = statuses
    rows = [[day, label, rank, model, kind, len(c[0]), c[1], c[2], c[3]]
            for (day, label, rank, model, kind), c in sorted(cells.items())]
    coverage = []
    for path in sorted((month_dir / "entries").glob("*.json.gz")):
        entry = read_gz(path)
        day, quality = entry["day"], entry["quality"]
        status = status_by_day.get(day, Counter())
        coverage.append([day, quality.get("races", 0), quality.get("riders", 0), quality.get("annotated", 0),
                         sum(bool(missing_items(r["rows"])) for r in entry["races"]),
                         sum(1 for k in results if k[0] == day),
                         status["scored"], status["excluded"], status["unscored"] + status["rejected"],
                         quality.get("races", 0) - quality.get("annotated", 0)])
    timeline_applied = bank["timeline"]["bank_applied"]
    notes = dict(NOTES)
    notes["timeline"] = (
        "時系列制約あり: 発走時点で利用可能だったバンク版だけを適用（正式運用と同じ版選択規則）。"
        "Ver.3.0 のバンク版は 2026-12 版（観測 2026-09-01〜11-30、利用可能 2026-12-05 21:11:51 JST）のみのため、" +
        ("この月のレースにはバンク補正が適用されない。" if not timeline_applied else
         "12/5 21:11 より前に発走したレースは補正なし、それ以降は補正あり。"))
    notes["sensitivity"] = (
        "事後感度分析（未来情報を含む参考）: 2026-12 版のバンク特性を研究専用として全レースへ適用し、配点を"
        "100・75・50・25・0% にした比較。バンク順位の集計に対象レース自身の結果が含まれる場合があり、"
        "発走前に利用できた情報ではない。正式運用には使わない。")
    document = {
        "schema_version": FORMAT, "month": month, "label": LABEL, "generated_at": generated_at,
        "source_commit": source_commit, "code_ref": code_ref,
        "conditions": [label for label, _ in CONDITIONS], "ranks": list(RANKS), "models": list(MODELS),
        "kinds": list(KINDS), "stakes": stakes, "notes": notes,
        "series": {"timeline": {"conditions": ["timeline"], "future_information": False},
                   "sensitivity": {"conditions": ["100", "75", "50", "25", "0"], "future_information": True}},
        "bank_applied": bank, "bank_effect": bool(timeline_applied),
        "row_fields": ["day", "condition", "rank", "model", "kind", "races", "settled", "hits", "returned_flat_100"],
        "rows": rows,
        "coverage_fields": ["day", "races", "riders", "annotated", "races_with_missing_items", "results", "scored",
                            "excluded", "unscored", "not_scored_division"],
        "coverage": coverage,
        "ticket_states": {f"{label}:{state}": n for (label, state), n in sorted(states.items())},
    }
    check(document)
    return document


def check(document):
    """Aggregates only: no single-race or rider keys anywhere, and the rows have the declared shape."""
    def walk(value):
        if isinstance(value, dict):
            bad = FORBIDDEN & set(value)
            if bad:
                raise ValueError(f"forbidden keys in the statistics document: {sorted(bad)}")
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
    walk(document)
    for row in document["rows"]:
        if len(row) != 9 or row[1] not in document["conditions"] or row[2] not in RANKS or row[4] not in KINDS:
            raise ValueError("malformed statistics row")
        if not (0 <= row[7] <= row[6]) or row[8] < 0 or row[8] % 10:
            raise ValueError("inconsistent statistics row")
    for row in document["coverage"]:
        if len(row) != len(document["coverage_fields"]):
            raise ValueError("malformed coverage row")
    return True


def encoded(document):
    return json.dumps(document, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--month-dir", type=Path, required=True)
    cli.add_argument("--source-commit", required=True)
    cli.add_argument("--code-ref", required=True)
    cli.add_argument("--generated-at", required=True)
    cli.add_argument("--policy", type=Path, required=True, help="auth-config.json (approvedVirtualPurchase)")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args(argv)
    policy = json.loads(args.policy.read_text(encoding="utf-8"))["approvedVirtualPurchase"]
    document = build(args.month_dir, args.source_commit, args.code_ref, args.generated_at, policy["rank_stakes"])
    data = encoded(document)
    args.out.write_bytes(data)
    # Counts only.
    print(json.dumps({"month": document["month"], "rows": len(document["rows"]),
                      "days": len(document["coverage"]), "bytes": len(data),
                      "sha256": hashlib.sha256(data).hexdigest(), "bank_effect": document["bank_effect"]}))


if __name__ == "__main__":
    main()
