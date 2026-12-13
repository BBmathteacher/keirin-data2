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


def freeze_cards(root, s_notes, a_notes, challenge_notes, registry, snapshot):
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
        options = {"research_bank_cutoff": bank_cutoff}
        if division == "challenge":
            score = lambda ordered: v30.score_challenge(ordered, cutoff, registry, note, **options)  # noqa: E731
        else:
            score = lambda ordered: v30.score_division(division, ordered, cutoff, registry, note, **options)  # noqa: E731
        result = score(engine_rows)
        v30_oracle.compare(result, engine_rows, division, note)
        if canonical(result) != canonical(score(engine_rows[::-1])):
            raise ValueError(f"non-deterministic input order {key}")
        records.append({"division": division, "audit": result})
    return sorted(records, key=lambda r: (r["audit"]["race_date"], r["audit"]["venue_code"], r["audit"]["race_number"]))


def score_mode(entries, bank):
    """Score every stored race of every day under one condition. bank=False scores with no bank version
    (the bank item is 0 and recorded as unavailable), an independent run, not a subtraction."""
    from scoring.seven.models import CURRENT
    from scoring.seven.ranks import rank_of
    from scoring.seven.replay import candidate_rows, entries as final_rows
    from scoring.v30.banks import load_registry
    registry = load_registry() if bank else []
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
            records += freeze_cards(root, notes["s"], notes["a12"], notes["challenge"], registry, snapshot)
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
    return {"format": FORMAT_SCORES, "mode": "bank" if bank else "no_bank", "engine": "3.0",
            "races": sorted(races, key=lambda r: (r["race_date"], r["venue_code"], r["race_number"])),
            "candidates": candidates, "not_scored_division": len(stored - scored_keys)}


def score(store):
    entries = [read_gz(p) for p in sorted((store / "entries").glob("*.json.gz"))]
    summary = {}
    for bank in (True, False):
        document = score_mode(entries, bank)
        digest = write_gz(store / "scores" / f"{document['mode']}.json.gz", document)
        again = score_mode([read_gz(p) for p in sorted((store / "entries").glob("*.json.gz"))], bank)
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
    for bank in (True, False):
        document = score_mode(entries, bank)
        stored = read_gz(store / "scores" / f"{document['mode']}.json.gz")
        report[document["mode"]] = {"races": len(document["races"]), "identical": encoded(document) == encoded(stored)}
    print(json.dumps(report))
    return 0 if all(r["identical"] for r in report.values()) else 1


# ------------------------------------------------------------------------------------------ analyze

def week_of(day):
    first = date.fromisoformat(day)
    return (first - timedelta(first.weekday())).isoformat()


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
    report = {"days": [], "conditions": {"flat_100": "各券100円", "policy": policy},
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
    for mode in ("bank", "no_bank"):
        scores = read_gz(store / "scores" / f"{mode}.json.gz")
        tallies = {name: defaultdict(Tally) for name in ("flat_100", "policy")}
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
                for name in ("flat_100", "policy"):
                    amount = 100 if name == "flat_100" else stake(policy, kind, race["race_date"], rank)
                    for group in groups:
                        tallies[name][group].add("/".join(map(str, key)), kind, state, yen, amount)
        modes[mode] = {"coverage": dict(coverage),
                       "performance": {name: {g: t.report() for g, t in sorted(groups.items())}
                                       for name, groups in tallies.items()}}
    bank = {(r["race_date"], r["venue_code"], r["race_number"]): r for r in read_gz(store / "scores/bank.json.gz")["races"]}
    plain = {(r["race_date"], r["venue_code"], r["race_number"]): r for r in read_gz(store / "scores/no_bank.json.gz")["races"]}
    transitions = Counter(f"{(bank[k]['rank'] or bank[k]['status'])}->{(plain[k]['rank'] or plain[k]['status'])}"
                          for k in bank if k in plain)
    changed = Counter("model" if bank[k]["model_id"] != plain[k]["model_id"] else
                      "pair" if (bank[k]["lead"], bank[k]["partner"]) != (plain[k]["lead"], plain[k]["partner"]) else
                      "same" for k in bank if k in plain and bank[k]["status"] == plain[k]["status"] == "scored")
    report |= {"modes": modes, "bank_transitions": dict(sorted(transitions.items())),
               "bank_vs_no_bank_adoption": dict(changed)}
    out = store / "reports" / "backtest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str) + "\n", "utf-8")
    return report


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
    args = cli.parse_args(argv)
    if args.command == "pack-entry":
        pack_entry(args.day, args.raw, args.normalized, args.out)
    elif args.command == "pack-results":
        pack_results(args.day, args.normalized, args.out)
    elif args.command == "score":
        return score(args.store)
    elif args.command == "verify":
        return verify(args.store)
    else:
        config = json.loads((ROOT / "kp-analytics/auth-config.json").read_text("utf-8"))
        report = analyze(args.store, config.get("approvedVirtualPurchase"), args.extra_results)
        print(json.dumps({"days": len(report["days"]), "coverage": {m: v["coverage"] for m, v in report["modes"].items()},
                          "bank_transitions": report["bank_transitions"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
