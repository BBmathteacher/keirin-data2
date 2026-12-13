"""December 2026 research store and Ver.3.0 backtest (research only; never production).

The cards of past races are captured after the start ("observed_racecard"). They are never treated as
pre-race evidence: every output carries capture_kind = "after_start" and is kept apart from the official
operation data (administrator-only Firestore). The store lives in the private repository keirin-data;
this public repository holds code only, and the commands print counts only.

  pack-entry    normalized cards + automatic annotations of one day -> entries/<day>.json.gz
  pack-results  normalized result pages of one day -> results/<day>.json.gz (the official results format)
  score         every stored day, Ver.3.0 seven models, with and without the bank adjustment (independent
                runs): all candidates with their item breakdown and cars, the adopted model, rank
                -> scores/<mode>.json.gz; the digest of each mode is recorded and re-checked from the store
  analyze       scores x results -> reports/backtest.json (counts, rates, yen totals)

Stored items: every rider field the engines read (with its status, so a missing value stays missing and
never becomes 0), the line, the annotation and its evidence, capture and start times, source URL and
SHA-256 of the original page. Original HTML and images are not kept.
"""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FORMAT_ENTRIES = "kr_research_entries_v1"
FORMAT_RESULTS = "kr_research_results_v1"
FORMAT_SCORES = "kr_research_scores_v1"
SNAPSHOTS = ("pre_race_snapshot.json", "observed_racecard.json")
BANK_AVAILABLE = "2026-12-05T21:11:51+09:00"  # 2026-12 version (scoring/v30/banks/2026-12.json)
RANKS = ("SS", "S", "A", "B", "ランク外")
KINDS = ("ワイド", "2車複")
# Research bank conditions (Ver.3.0 points scaled in memory; the table and ranks are unchanged).
# "bank" = 100 %, "no_bank" = 0 % (no version given to the engine: independent run, recorded as unavailable).
BANK_MODES = {"bank": Fraction(1), "bank_75": Fraction(3, 4), "bank_50": Fraction(1, 2),
              "bank_25": Fraction(1, 4), "no_bank": None}
BANK_NOTE = ("Ver.3.0 has one bank version (2026-12, observed 2026-09-01..11-30, available 2026-12-05 21:11:51 JST). "
             "No Ver.3.0 bank version was available before any race up to that time, so every bank-adjusted "
             "result for such races is retrospective (it includes the races' own results); no_bank is the only "
             "condition limited to information available at the time.")


def write_gz(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode()
    with gzip.GzipFile(path, "wb", mtime=0) as file:  # mtime 0: the same content gives the same bytes
        file.write(data)
    return sha256(data).hexdigest()


def read_gz(path):
    with gzip.open(path, "rb") as file:
        return json.loads(file.read())


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


# ------------------------------------------------------------------------------------------ pack

PRESENT = ("ok", "derived")  # derived: computed from published values (score_rank), not missing


def missing_items(rows):
    """{item: riders} for items without a published value (any status other than ok / derived)."""
    return dict(sorted(Counter(name for row in rows if not row["withdrawn"]
                               for name, feature in row["features"].items()
                               if feature["status"] not in PRESENT).items()))


def pack_entry(day, raw, normalized, out):
    from daily_ops.annotate import annotate
    manifest = {e["race_id"]: e for e in json.loads((Path(raw) / "detail_raw" / "manifest.json").read_text("utf-8"))}
    status = json.loads((Path(raw) / "collection_status.json").read_text("utf-8"))
    notes = {}
    for snapshot in SNAPSHOTS:
        found, _pending = annotate(raw, normalized, snapshot=snapshot)
        for group, by_capture in found.items():
            for capture, note in by_capture.items():
                notes[capture] = {"group": group, **note}
    races, quality = [], Counter()
    for snapshot in SNAPSHOTS:
        for path in sorted(Path(normalized).rglob(snapshot)):
            rows = json.loads(path.read_text("utf-8"))
            if not rows:
                continue
            first = rows[0]
            missing = missing_items(rows)
            note = notes.get(first["capture_id"])
            races.append({"race_date": first["race_date"], "venue_code": first["venue_code"],
                          "race_number": first["race_number"], "capture_id": first["capture_id"],
                          "captured_at": first["captured_at"], "scheduled_start_at": first["scheduled_start_at"],
                          "capture_kind": "pre_race" if snapshot == SNAPSHOTS[0] else "after_start",
                          "snapshot": snapshot, "rows": rows, "annotation": note, "missing_items": missing})
            quality["races"] += 1
            quality[f"capture:{races[-1]['capture_kind']}"] += 1
            quality["riders"] += sum(not r["withdrawn"] for r in rows)
            quality["races_with_missing_items"] += bool(missing)
            quality["annotated" if note else "not_annotated"] += 1
    failed = sum(e.get("status") == "error" for e in manifest.values())
    document = {"format": FORMAT_ENTRIES, "day": day, "collection": {
        k: status.get(k) for k in ("started_at", "finished_at", "venues", "races", "detail_saved", "detail_failed",
                                   "captured_after_start", "skipped_started", "list_failed", "requests", "result")},
        "failed_entries": failed, "quality": dict(quality), "races": races}
    digest = write_gz(Path(out), document)
    print(json.dumps({"day": day, "entries": dict(quality), "failed": failed, "sha256": digest[:12]}))


def pack_results(day, normalized, out):
    from daily_ops.results_export import build
    sys.path.insert(0, str(ROOT / "kp-analytics" / "firestore-review"))
    from publish_results import project
    now = datetime.now(timezone.utc)
    rows, failed = [], Counter()
    for record in build(normalized)["races"]:
        try:
            day_of, row = project(record, now)
            rows.append({"race_date": day_of, **row})
        except (ValueError, KeyError, TypeError) as error:
            failed[type(error).__name__] += 1
    document = {"format": FORMAT_RESULTS, "day": day, "races": rows, "failed": dict(failed)}
    digest = write_gz(Path(out), document)
    print(json.dumps({"day": day, "results": len(rows), "failed": dict(failed), "sha256": digest[:12]}))


# ------------------------------------------------------------------------------------------ score

def engine_view(rows):
    """Research adapter, in memory only. The engine accepts verified pre-race rows captured before the start.
    A stored card of a past race is presented with a nominal cutoff of one second before the scheduled start,
    so the engine's own checks run unchanged; the bank version is chosen at the real capture time
    (research_bank_cutoff, as in the existing retrospective December review). The stored rows are not
    changed, and every output carries the real capture time and capture_kind."""
    start = rows[0].get("scheduled_start_at")
    if not start:
        return None, None, None
    nominal = (datetime.fromisoformat(start) - timedelta(seconds=1)).isoformat()
    real = rows[0]["captured_at"]
    if rows[0]["record_type"] == "pre_race_snapshot":
        return rows, real, None
    return [dict(r, record_type="pre_race_snapshot", eligibility="verified_pre_race", captured_at=nominal)
            for r in rows], nominal, real


def freeze_cards(root, s_notes, a_notes, challenge_notes, registry, snapshot, bank_at="capture"):
    """scoring.seven.replay.freeze_v30 for any snapshot file name (that module is pinned by the model catalog
    and reads pre-race snapshots only). Same engine, same independent recalculation and order check."""
    from scoring.seven.replay import encoded as canonical, read
    from scoring.v30 import engine as v30, oracle as v30_oracle
    records, seen = [], set()
    for path in sorted(Path(root).rglob(snapshot)):
        rows = read(path)
        active = [r for r in rows if not r["withdrawn"]]
        if not active:
            continue
        grades = {(r["features"].get("grade") or {}).get("value") for r in active}
        if grades == {"A3"}:
            division, notes = "challenge", challenge_notes
        elif grades <= {"A1", "A2"}:
            division, notes = "a12", a_notes
        elif grades <= {"S1", "S2", "SS"}:
            division, notes = "s", s_notes
        else:
            continue
        first = active[0]
        key = first["race_date"], first["venue_code"], first["race_number"]
        if key in seen:
            raise ValueError(f"duplicate stored race {key}")
        seen.add(key)
        note = notes.get(first["capture_id"], {})
        engine_rows, cutoff, bank_cutoff = engine_view(rows)
        if engine_rows is None:
            continue  # no scheduled start: the engine cannot place the race in time; reported as not scored
        # bank_at="start": no research cutoff; the engine chooses the bank version at its own cutoff (one second
        # before the start), so only versions available then are used (time-consistent series).
        options = {"research_bank_cutoff": bank_cutoff if bank_at == "capture" else None}
        if division == "challenge":
            score = lambda ordered: v30.score_challenge(ordered, cutoff, registry, note, **options)  # noqa: E731
        else:
            score = lambda ordered: v30.score_division(division, ordered, cutoff, registry, note, **options)  # noqa: E731
        result = score(engine_rows)
        v30_oracle.compare(result, engine_rows, division, note)
        if canonical(result) != canonical(score(engine_rows[::-1])):
            raise ValueError(f"non-deterministic input order {key}")
        records.append({"division": division, "audit": plain(result)})
    return sorted(records, key=lambda r: (r["audit"]["race_date"], r["audit"]["venue_code"], r["audit"]["race_number"]))


def scaled_registry(factor):
    """The bank versions with every point multiplied by factor (research only, in memory)."""
    from scoring.v30.banks import load_registry
    if factor is None:
        return []
    return [dict(v, scale=str(factor), methods={m: {c: dict(r, points=Fraction(r["points"]) * factor)
                                                    for c, r in table.items()} for m, table in v["methods"].items()})
            for v in load_registry()]


def plain(value):
    """Fractions from a scaled bank -> exact strings ("45/4"); integers stay integers."""
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else str(value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


def score_mode(entries, mode="bank", *, registry=None, bank_at="capture"):
    """Score every stored race of every day under one condition. no_bank scores with no bank version
    (the bank item is 0 and recorded as unavailable), an independent run, not a subtraction. The other modes
    give the engine the 2026-12 version with its points scaled (100 / 75 / 50 / 25 %)."""
    if isinstance(mode, bool):  # earlier callers: True = bank, False = no_bank
        mode = "bank" if mode else "no_bank"
    factor = BANK_MODES[mode]
    from scoring.seven.models import CURRENT
    from scoring.seven.ranks import rank_of
    from scoring.seven.replay import candidate_rows, entries as final_rows
    registry = scaled_registry(factor) if registry is None else registry
    races, candidates = [], []
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        notes = {"s": {}, "a12": {}, "challenge": {}}
        info = {}
        for document in entries:
            for race in document["races"]:
                folder = root / race["race_date"] / race["venue_code"] / str(race["race_number"])
                folder.mkdir(parents=True)
                (folder / race["snapshot"]).write_text(encoded(race["rows"]), encoding="utf-8")
                info[race["capture_id"]] = race
                if race["annotation"]:
                    note = {k: v for k, v in race["annotation"].items() if k != "group"}
                    notes[race["annotation"]["group"]][race["capture_id"]] = note
        records = []
        for snapshot in SNAPSHOTS:
            records += freeze_cards(root, notes["s"], notes["a12"], notes["challenge"], registry, snapshot, bank_at)
    for record in records:
        for row in final_rows(record):
            if row["group"] != "all_final":
                continue
            race = info[row["capture_id"]]
            scored = row["status"] == "scored" and row["model_id"] in CURRENT
            exact = Fraction(str(row["score"])) * 100 / CURRENT[row["model_id"]][1] if scored else None
            races.append({k: row[k] for k in ("race_date", "venue_code", "race_number", "capture_id",
                                             "scheduled_start_at", "model_id", "model_version", "status", "reason",
                                             "adopted_models", "lead", "partner", "raw_sum", "score")} |
                         {"capture_kind": race["capture_kind"], "captured_at": race["captured_at"],
                          "engine_cutoff": row["cutoff"],
                          "score_100": None if exact is None else str(exact),
                          "rank": rank_of(exact) if scored else None,
                          "bank_before_available": race["scheduled_start_at"] is not None and
                          datetime.fromisoformat(race["scheduled_start_at"]) < datetime.fromisoformat(BANK_AVAILABLE)})
        candidates += [dict(c, capture_kind=info[c["capture_id"]]["capture_kind"]) for c in candidate_rows([record])]
    stored = {(r["race_date"], r["venue_code"], r["race_number"]) for d in entries for r in d["races"]}
    scored_keys = {(r["race_date"], r["venue_code"], r["race_number"]) for r in races}
    scale = {} if mode in ("bank", "no_bank") else {"bank_scale": str(factor)}  # December files unchanged
    return scale | {"format": FORMAT_SCORES, "mode": mode, "engine": "3.0",
            "races": sorted(races, key=lambda r: (r["race_date"], r["venue_code"], r["race_number"])),
            "candidates": candidates, "not_scored_division": len(stored - scored_keys)}


def modes_of(store):
    """All five conditions, except for a store that was scored before the scaled conditions existed
    (2026-12: bank / no_bank only), which keeps its stored files unchanged unless KR_ALL_BANK_MODES=1."""
    import os
    if store.name == "2026-12" and os.environ.get("KR_ALL_BANK_MODES") != "1":
        return ("bank", "no_bank")
    return tuple(BANK_MODES)


def score(store):
    entries = [read_gz(p) for p in sorted((store / "entries").glob("*.json.gz"))]
    summary = {}
    for mode in modes_of(store):
        document = score_mode(entries, mode)
        digest = write_gz(store / "scores" / f"{document['mode']}.json.gz", document)
        again = score_mode([read_gz(p) for p in sorted((store / "entries").glob("*.json.gz"))], mode)
        summary[document["mode"]] = {
            "races": len(document["races"]), "candidates": len(document["candidates"]),
            "status": dict(Counter(r["status"] for r in document["races"])),
            "ranks": dict(Counter(r["rank"] for r in document["races"] if r["rank"])),
            "not_scored_division": document["not_scored_division"], "sha256": digest,
            "reproduced_from_store": sha256(encoded(again).encode()).hexdigest() == digest}
    (store / "scores" / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", "utf-8")
    print(json.dumps({mode: {k: v for k, v in s.items() if k != "sha256"} for mode, s in summary.items()},
                     ensure_ascii=False))
    return 0 if all(s["reproduced_from_store"] for s in summary.values()) else 1


def verify(store):
    """Re-score from the stored entries (a fresh checkout of the store) and compare with the stored scores."""
    entries = [read_gz(p) for p in sorted((store / "entries").glob("*.json.gz"))]
    report = {}
    for mode in modes_of(store):
        document = score_mode(entries, mode)
        stored = read_gz(store / "scores" / f"{document['mode']}.json.gz")
        report[document["mode"]] = {"races": len(document["races"]), "identical": encoded(document) == encoded(stored)}
    print(json.dumps(report))
    return 0 if all(r["identical"] for r in report.values()) else 1


# ------------------------------------------------------------------------------------------ analyze

def week_of(day):
    first = date.fromisoformat(day)
    return (first - timedelta(first.weekday())).isoformat()


LIMITATIONS = {
    "after_start_capture": (
        "出走表はすべて発走後に取得した（capture_kind = after_start、品質B）。競走得点・勝率・連対率・決まり手回数・"
        "ライン・注記は取得時点の掲載値で、発走前の値と一致する保証はない。取得が発走から遅いほど、その後の出走や"
        "得点更新が反映されている可能性が高い（11月の過去出走表調査では2サイト間で40件中13件に差）。"
        "この制約はバンク補正0%を含む全条件に共通する。"),
    "bank_future_information": (
        "Ver.3.0のバンク版は2026-12版のみ（観測2026-09-01〜11-30、利用可能2026-12-05 21:11:51 JST）。"
        "それより前に発走したレースではバンク補正100/75/50/25%は事後的な参考値で、10〜11月のレースでは"
        "採点対象レース自身の結果がバンク順位の集計に含まれる。"),
    "no_bank_scope": (
        "バンク補正0%（no_bank）はバンク情報を使わない独立採点で、バンク特性の未来情報は含まない。ただし出走表の"
        "事後取得の制約は残るため、発走前に利用可能だった情報だけによる成績ではない。"),
    "not_official": "研究用の遡及採点であり、正式運用成績・BACK DATAの正式集計とは合算しない。",
}


def bank_table(report):
    """Rows to compare the five bank conditions side by side: condition x purchase x group x ticket type."""
    rows = []
    for mode in BANK_MODES:
        value = report["modes"].get(mode)
        if not value:
            continue
        for purchase in ("flat_100", "policy_retro"):
            groups = value["performance"].get(purchase, {})
            for group in ("all_ranked", *(f"rank:{r}" for r in RANKS)):
                cell = groups.get(group) or {"races": 0}
                both = [cell.get(k) or {} for k in KINDS]
                settled = sum(t.get("settled") or 0 for t in both)
                hits = sum(t.get("hits") or 0 for t in both)
                combined = dict(cell.get("total") or {}, settled=settled, hits=hits,
                                hit_rate=round(100 * hits / settled, 1) if settled else None)
                for kind in (*KINDS, "合算"):
                    t = combined if kind == "合算" else cell.get(kind) or {}
                    rows.append({"condition": mode, "bank_scale": value["bank_scale"] or "0",
                                 "purchase": purchase, "group": group.replace("rank:", ""), "kind": kind,
                                 "races": cell.get("races", 0), "settled": t.get("settled"), "hits": t.get("hits"),
                                 "hit_rate": t.get("hit_rate"), "wager": t.get("wager"), "returned": t.get("returned"),
                                 "profit": t.get("profit"), "return_rate": t.get("return_rate"),
                                 "scorable_rate": value["rates"]["scorable_rate"]})
    return rows


def write_bank_table(report, out):
    import csv
    rows = bank_table(report)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "bank_conditions.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (out / "bank_conditions.json").write_text(json.dumps(
        {"month": report["month"], "limitations": report["limitations"], "bank_note": report["bank_note"],
         "bank_before_available": report["bank_before_available"], "rows": rows},
        ensure_ascii=False, indent=1) + "\n", "utf-8")
    return rows


def retro_stake(policy, kind, rank):
    """The current approved purchase setting applied to past races regardless of its effective date
    (reference only): the rank stake, or the ticket-type stake; None where the setting gives none."""
    if not policy:
        return None
    key = {"ワイド": "wide", "2車複": "quinella"}[kind]
    amount = (policy.get("rank_stakes") or {}).get(rank) if policy.get("rank_stakes") else \
        (policy.get("stakes") or {}).get(key)
    return amount if isinstance(amount, int) and amount > 0 and amount % 100 == 0 else None


def rate(part, whole):
    return round(100 * part / whole, 2) if whole else None


def analyze(store, policy, extra_results=()):
    from backtest.stored_v30 import Tally, outcome, stake
    # results/: collected for research; results_official/: the stored official results (read-only export).
    # The official result is used where both exist, and the overlap is counted.
    results, sources, overlap = {}, Counter(), 0
    for folder in ("results", "results_official"):
        for path in [*sorted((store / folder).glob("*.json.gz")), *(extra_results if folder == "results" else ())]:
            for row in read_gz(path)["races"]:
                key = (row["race_date"], row["venue_code"], row["race_number"])
                overlap += key in results
                results[key] = row
                sources[folder] += 1
    entries = [read_gz(p) for p in sorted((store / "entries").glob("*.json.gz"))]
    conditions = ("flat_100", "policy", "policy_retro")
    report = {"month": store.name, "bank_note": BANK_NOTE, "limitations": LIMITATIONS,
              "conditions": {"flat_100": "各券100円", "policy": policy,
                             "policy_retro": "現行の仮想購入設定を適用開始日に関係なく過去レースへ適用した参考値"},
              "days": [],
              "result_sources": dict(sources), "result_overlap": overlap}
    for document in entries:
        quality = document["quality"]
        gaps = [missing_items(r["rows"]) for r in document["races"]]  # from the stored statuses
        report["days"].append({"day": document["day"], "races": quality.get("races", 0),
                               "riders": quality.get("riders", 0),
                               "races_with_missing_items": sum(bool(g) for g in gaps),
                               "annotated": quality.get("annotated", 0),
                               "failed_entries": document["failed_entries"],
                               "missing_by_item": dict(sum((Counter(g) for g in gaps), Counter())),
                               "annotation_contest": dict(Counter(str((r["annotation"] or {}).get("contest"))
                                                                  for r in document["races"] if r["annotation"])),
                               "capture_kinds": dict(Counter(r["capture_kind"] for r in document["races"])),
                               "results": sum(1 for k in results if k[0] == document["day"])})
    modes = {}
    present = [m for m in BANK_MODES if (store / "scores" / f"{m}.json.gz").is_file()]
    for mode in present:
        scores = read_gz(store / "scores" / f"{mode}.json.gz")
        tallies = {name: defaultdict(Tally) for name in conditions}
        coverage = Counter()
        for race in scores["races"]:
            key = (race["race_date"], race["venue_code"], race["race_number"])
            coverage["races"] += 1
            coverage[f"status:{race['status']}"] += 1
            if race["status"] != "scored":
                continue
            rank = race["rank"]
            result = results.get(key)
            coverage["with_result" if result else "without_result"] += 1
            if not result:
                continue
            groups = [f"rank:{rank}", f"model:{race['model_id']}", f"week:{week_of(race['race_date'])}",
                      "all_ranked" if rank != "ランク外" else "all_outside",
                      "bank_before_available" if race["bank_before_available"] else "bank_available"]
            groups += [f"month:{race['race_date'][:7]}", f"month_rank:{race['race_date'][:7]}:{rank}",
                       f"week_rank:{week_of(race['race_date'])}:{rank}", f"model_rank:{race['model_id']}:{rank}"]
            for kind in KINDS:
                state, yen = outcome(kind, [int(race["lead"]), int(race["partner"])], result)
                for name in conditions:
                    amount = (100 if name == "flat_100" else stake(policy, kind, race["race_date"], rank)
                              if name == "policy" else retro_stake(policy, kind, rank))
                    for group in groups:
                        tallies[name][group].add("/".join(map(str, key)), kind, state, yen, amount)
        scored = coverage["status:scored"]
        rates = {"scorable_rate": rate(scored, coverage["races"]),
                 "result_match_rate": rate(coverage["with_result"], scored),
                 "ranked_SS_to_B": sum(1 for r in scores["races"] if r["rank"] in RANKS[:4]),
                 "not_scored_division": scores["not_scored_division"]}
        modes[mode] = {"bank_scale": scores.get("bank_scale", "1" if mode == "bank" else None),
                       "coverage": dict(coverage), "rates": rates,
                       "performance": {name: {g: t.report() for g, t in sorted(groups.items())}
                                       for name, groups in tallies.items()}}
    def keyed(mode):
        return {(r["race_date"], r["venue_code"], r["race_number"]): r
                for r in read_gz(store / "scores" / f"{mode}.json.gz")["races"]}
    base = keyed("no_bank")
    transitions, adoption = {}, {}
    for mode in present:
        if mode == "no_bank":
            continue
        other = keyed(mode)
        # rank with the bank condition -> rank without it (the December report's direction)
        transitions[mode] = dict(sorted(Counter(
            f"{(other[k]['rank'] or other[k]['status'])}->{(base[k]['rank'] or base[k]['status'])}"
            for k in other if k in base).items()))
        adoption[mode] = dict(Counter(
            "model" if other[k]["model_id"] != base[k]["model_id"] else
            "pair" if (other[k]["lead"], other[k]["partner"]) != (base[k]["lead"], base[k]["partner"]) else
            "same" for k in other if k in base and other[k]["status"] == base[k]["status"] == "scored"))
    races_total = sum(d["races"] for d in report["days"])
    report["coverage_rates"] = {
        "races": races_total,
        "missing_item_rate": rate(sum(d["races_with_missing_items"] for d in report["days"]), races_total),
        "annotated_rate": rate(sum(d["annotated"] for d in report["days"]), races_total),
        "result_rate": rate(sum(d["results"] for d in report["days"]), races_total)}
    bank_scores = keyed(present[0])
    report["bank_before_available"] = {
        "races_scored_before_2026-12_version": sum(1 for r in bank_scores.values() if r["bank_before_available"]),
        "races_scored": len(bank_scores)}
    report |= {"modes": modes, "bank_transitions": transitions["bank"],
               "bank_vs_no_bank_adoption": adoption["bank"],
               "bank_transitions_by_mode": transitions, "adoption_by_mode": adoption}
    out = store / "reports" / "backtest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str) + "\n", "utf-8")
    return report


def export_stats(store, source_commit, code_ref):
    """reports/research_stats_v1.json: the month's aggregates only, in the BACK DATA linkage format
    (docs/research-backdata-linkage.md). No rider names, car numbers, odds or per-race rows."""
    report = json.loads((store / "reports" / "backtest.json").read_text("utf-8"))
    document = {"schema_version": "research_stats_v1", "month": store.name,
                "label": "研究用・遡及採点（発走後取得）", "official_statistics_eligible": False,
                "source_commit": source_commit, "code_ref": code_ref,
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "bank_note": report["bank_note"], "limitations": report["limitations"],
                "bank_before_available": report["bank_before_available"], "conditions": report["conditions"],
                "bank_comparison": bank_table(report),
                "coverage": {"days": [{k: d[k] for k in ("day", "races", "riders", "races_with_missing_items",
                                                         "annotated", "results")} for d in report["days"]],
                             "rates": report["coverage_rates"]},
                "modes": {mode: {"bank_scale": value["bank_scale"], "rates": value["rates"],
                                 **value["performance"]} for mode, value in report["modes"].items()},
                "bank_transitions": report["bank_transitions_by_mode"],
                "adoption_changes": report["adoption_by_mode"]}
    text = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    for banned in ("name", "player_name", "car_number", "odds", "capture_id", "lead", "partner", "rows"):
        if f'"{banned}":' in text:  # exact keys; counts such as "riders" are aggregates
            raise ValueError(f"individual data key in the research statistics: {banned}")
    out = store / "reports" / "research_stats_v1.json"
    out.write_text(text + "\n", "utf-8")
    print(json.dumps({"month": store.name, "bytes": len(text.encode())}))
    return 0


def compare_banks(store, out, policy):
    """All five bank conditions for a store scored with fewer (2026-12): scored and analyzed in a temporary copy,
    written under `out` only, so the store's existing files are not changed."""
    import shutil
    with TemporaryDirectory() as temporary:
        copy = Path(temporary) / store.name
        for folder in ("entries", "results", "results_official"):
            if (store / folder).is_dir():
                shutil.copytree(store / folder, copy / folder)
        entries = [read_gz(p) for p in sorted((copy / "entries").glob("*.json.gz"))]
        digests = {}
        for mode in BANK_MODES:
            digests[mode] = write_gz(copy / "scores" / f"{mode}.json.gz", score_mode(entries, mode))
        for mode in ("bank", "no_bank"):  # the stored two conditions must be reproduced exactly
            if (store / "scores" / f"{mode}.json.gz").is_file() and \
                    encoded(read_gz(store / "scores" / f"{mode}.json.gz")) != encoded(read_gz(copy / "scores" / f"{mode}.json.gz")):
                raise ValueError(f"{mode}: stored scores are not reproduced")
        report = analyze(copy, policy)
        out.mkdir(parents=True, exist_ok=True)
        for mode in BANK_MODES:
            if mode not in ("bank", "no_bank"):
                shutil.copy(copy / "scores" / f"{mode}.json.gz", out / f"scores_{mode}.json.gz")
        (out / "backtest_bank_conditions.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=1, default=str) + "\n", "utf-8")
        write_bank_table(report, out)
        print(json.dumps({"month": store.name, "conditions": {m: report["modes"][m]["rates"] for m in BANK_MODES}},
                         ensure_ascii=False))
    return 0


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)
    entry = sub.add_parser("pack-entry")
    entry.add_argument("--day", required=True)
    entry.add_argument("--raw", type=Path, required=True)
    entry.add_argument("--normalized", type=Path, required=True)
    entry.add_argument("--out", type=Path, required=True)
    result = sub.add_parser("pack-results")
    result.add_argument("--day", required=True)
    result.add_argument("--normalized", type=Path, required=True)
    result.add_argument("--out", type=Path, required=True)
    scoring = sub.add_parser("score")
    scoring.add_argument("--store", type=Path, required=True)
    sub.add_parser("verify").add_argument("--store", type=Path, required=True)
    analysis = sub.add_parser("analyze")
    analysis.add_argument("--store", type=Path, required=True)
    analysis.add_argument("--extra-results", type=Path, action="append", default=[])
    compare = sub.add_parser("compare-banks")
    compare.add_argument("--store", type=Path, required=True)
    compare.add_argument("--out", type=Path, required=True)
    table = sub.add_parser("bank-table")
    table.add_argument("--store", type=Path, required=True)
    stats = sub.add_parser("export-stats")
    stats.add_argument("--store", type=Path, required=True)
    stats.add_argument("--source-commit", default="")
    stats.add_argument("--code-ref", default="")
    args = cli.parse_args(argv)
    if args.command == "pack-entry":
        pack_entry(args.day, args.raw, args.normalized, args.out)
    elif args.command == "pack-results":
        pack_results(args.day, args.normalized, args.out)
    elif args.command == "score":
        return score(args.store)
    elif args.command == "verify":
        return verify(args.store)
    elif args.command in ("compare-banks", "bank-table"):
        config = json.loads((ROOT / "kp-analytics/auth-config.json").read_text("utf-8"))
        if args.command == "compare-banks":
            return compare_banks(args.store, args.out, config.get("approvedVirtualPurchase"))
        report = json.loads((args.store / "reports" / "backtest.json").read_text("utf-8"))
        rows = write_bank_table(report, args.store / "reports")
        print(json.dumps({"month": args.store.name, "rows": len(rows)}))
        return 0
    elif args.command == "export-stats":
        return export_stats(args.store, args.source_commit, args.code_ref)
    else:
        config = json.loads((ROOT / "kp-analytics/auth-config.json").read_text("utf-8"))
        report = analyze(args.store, config.get("approvedVirtualPurchase"), args.extra_results)
        print(json.dumps({"days": len(report["days"]), "coverage": {m: v["coverage"] for m, v in report["modes"].items()},
                          "bank_transitions": report["bank_transitions"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
