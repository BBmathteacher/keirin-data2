"""STEP 7. Freeze research-only scores, then settle from private exports."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter
from types import FunctionType
from unicodedata import normalize

RELEASE = "8bb3749bd09e60fe01eec94f0a17ad858480715b"
KEY = ("race_date", "venue_code", "race_number")
SCOPES = {("challenge", "F2"), ("a12", "F1"), ("a12", "F2"), ("s", "F1")}
GROUPS = ("challenge", "a12", "s", "a12_F1", "a12_F2")
MODES = ("ordinary", "conditional_no_contest")
NUMERIC = ("score", "term", "escape", "makuri", "sashi", "mark", "win", "top3",
           "first", "second", "third", "other")


def load_reference(path):
    def git(*args):
        return subprocess.check_output(("git", "-C", str(path), *args), text=True).strip()
    if git("rev-parse", "HEAD") != RELEASE or git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("expected clean pinned scoring release checkout")
    sys.path.insert(0, str(path.resolve()))


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def save_csv(path, rows, fields=()):
    with path.open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, list(fields or rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def key(row):
    day, venue, race = (row[k] for k in KEY)
    if not day.startswith("2026-11-") or not re.fullmatch(r"[0-9]{2}", venue):
        raise ValueError("expected November 2026 race key")
    return date.fromisoformat(day).isoformat(), venue, str(int(race))


def canonical_name(value):
    return "".join(normalize("NFKC", value).split())


def card_rows(rows, scheduled_start):
    from provenance import timestamp

    sources = {(r["source_url"], r["source_sha256"], r["retrieved_at"]) for r in rows}
    if not rows or {r["quality"] for r in rows} != {"B"} or len(sources) != 1:
        raise ValueError("quality_or_provenance_unavailable")
    url, source_sha, retrieved = sources.pop()
    day, venue, race = key(rows[0])
    expected = f"https://keirin.netkeiba.com/race/entry/?race_id={day.replace('-', '')}{venue}{int(race):02}"
    if url != expected or not re.fullmatch("[a-f0-9]{64}", source_sha):
        raise ValueError("invalid_card_provenance")
    timestamp(retrieved)
    timestamp(scheduled_start)
    capture = sha256(f"{url}|{source_sha}|{retrieved}".encode()).hexdigest()
    context = dict(zip(KEY, (day, venue, int(race)))) | dict(
        capture_id=capture, source_sha256=source_sha, source_url=url,
        scheduled_start_at=scheduled_start, cutoff=scheduled_start)
    cars = {int(r["car_number"]): canonical_name(r["name"]) for r in rows}
    if (len(cars) != len(rows) or not set(cars) <= set(range(1, 10)) or not all(cars.values())
            or any(int(r["listed_riders"]) != len(rows) for r in rows)):
        raise ValueError("invalid_card_roster")
    values = []
    for row in rows:
        fields = {k: row[k] or None for k in NUMERIC}
        fields = {k: float(v) if v is not None else None for k, v in fields.items()}
        fields.update(grade=row["rider_class"] or None,
                      line=f"{row['line']}:{row['line_position']}" if row["line"] and row["line_position"] else None)
        values.append(context | dict(car_number=int(row["car_number"]), withdrawn=False,
                                     features={k: {"status": "ok", "value": v} for k, v in fields.items()}))
    contest = {r["direct_contest"] for r in rows}
    if contest not in ({""}, {"True"}, {"False"}):
        raise ValueError("inconsistent_direct_contest")
    return values, context, cars, {"": None, "True": True, "False": False}[contest.pop()], retrieved


def with_research_context(official, context):
    # Each scoring call gets a private copy of the name bindings. The official
    # function and its rules stay intact, and no module globals are replaced.
    def accept_research_context(rows, cutoff):
        if cutoff != context["cutoff"] or any(row["capture_id"] != context["capture_id"] for row in rows):
            raise ValueError("research context mismatch")
        return context
    run = FunctionType(official.__code__, official.__globals__ | {"snapshot_context": accept_research_context},
                       official.__name__, official.__defaults__)
    run.__kwdefaults__ = official.__kwdefaults__
    return run


def score(division, rows, context, meeting, label, contest, registry):
    from scoring.a12 import engine, oracle
    from scoring.s_official.engine import RULES as s_rules
    from scoring.v22.official import engine as challenge
    from scoring.v22.official.oracle import reference
    from scoring.v22.official.validate import compare

    label = normalize("NFKC", label).strip()
    annotation = {k: context[k] for k in ("capture_id", "source_sha256")} | {
        "contest": contest, "race_type": label, "evidence": "Quality B historical racecard research context"}
    cutoff = context["cutoff"]
    if division == "challenge":
        annotation["race_type"] = label.removeprefix("A級").removeprefix("チャレンジ").strip()
        run = with_research_context(challenge.score_race, context)
        result = run(rows, cutoff, registry, annotation)
        expected = reference(rows, cutoff, registry, annotation)
        if any(a != b for _, _, a, b in compare(result, expected)):
            raise RuntimeError("Challenge independent recalculation differs")
    else:
        annotation["meeting"] = meeting
        run = with_research_context(engine.score_race, context)
        result = run(rows, cutoff, registry, annotation, rules=s_rules if division == "s" else engine.RULES)
        if oracle.comparable(result) != oracle.expected(rows, cutoff, registry, annotation, s_grade=division == "s"):
            raise RuntimeError("Independent recalculation differs")
    return result


def freeze(ledger_path, card_path, output):
    from scoring.seven.replay import entries, candidate_rows
    from scoring.seven.metrics import band, display, normalize_score
    from scoring.v22.official.banks import load_registry
    import scoring

    root = Path(scoring.__file__).parent
    registries = {name: load_registry([root / folder / "banks"]) for name, folder in
                  (("challenge", "v22/official"), ("a12", "a12"), ("s", "s_official"))}
    cards = defaultdict(list)
    for row in read_csv(card_path):
        cards[key(row)].append(row)
    records, breakdown, model_races, counts = [], [], [], Counter()
    seen = set()
    for race in read_csv(ledger_path):
        identity = key(race)
        if identity in seen:
            raise ValueError(f"duplicate race {identity}")
        seen.add(identity)
        division, meeting = race["rider_group"], race["grade"]
        source = cards.pop(identity, [])
        base = dict(zip(KEY, identity)) | dict(division=division, grade=meeting,
                                              quality=source[0]["quality"] if source else None)
        for mode in MODES:
            row = base | dict(mode=mode, status="excluded", reason="out_of_scope",
                              model_id=None, model_version=None, score=None, normalized=None,
                              score_band=None, lead=None, partner=None, adopted_models=None,
                              normalized_exact=None, scheduled_start_at=race["scheduled_start_at"],
                              observed_contest=None, contest_assumption=None, retrieved_at=None,
                              capture_id=None, source_sha256=None, roster={})
            individual = {}
            if race["cancelled"] == "True":
                row["reason"] = "cancelled"
            elif (division, meeting) in SCOPES:
                row.update(status="unscored", reason="missing_card")
                if source:
                    try:
                        riders, context, roster, observed, retrieved = card_rows(source, race["scheduled_start_at"])
                        assumption = mode == "conditional_no_contest" and observed is None
                        used = False if assumption else observed
                        audited = score(division, riders, context, meeting, race["race_class"], used, registries[division])
                    except (ValueError, TypeError) as error:
                        row["reason"] = str(error)
                    else:
                        counts[mode] += 1
                        record = dict(division=division, audit=audited)
                        individual = {item["group"]: item for item in entries(record)}
                        final = individual["all_final"]
                        for field in ("status", "reason", "model_id", "model_version", "score", "lead", "partner",
                                      "adopted_models"):
                            row[field] = final[field]
                        ratio = normalize_score(final["model_id"], final["score"]) if final["score"] is not None else None
                        row.update(normalized=display(ratio), normalized_exact=str(ratio) if ratio is not None else None,
                                   score_band=band(ratio), observed_contest=observed,
                                   contest_assumption="assume_absent" if assumption else None,
                                   roster=roster, retrieved_at=retrieved, capture_id=context["capture_id"],
                                   source_sha256=context["source_sha256"])
                        breakdown.extend(item | dict(mode=mode, contest_assumption=row["contest_assumption"])
                                         for item in candidate_rows([record]))
            records.append(row)
            if row["reason"] != "cancelled" and (division, meeting) in SCOPES:
                models = ("challenge",) if division == "challenge" else tuple(
                    f"{division}_{name}" for name in ("escape", "makuri", "sashi"))
                for model in models:
                    model_row = row | {"model_id": model, "model_version": "2.2" if model == "challenge" else "1.0"}
                    if model in individual:
                        model_row.update({field: individual[model][field]
                                          for field in ("status", "reason", "lead", "partner", "score")})
                    points = model_row["score"]
                    ratio = normalize_score(model, points) if points is not None else None
                    model_row.update(normalized=display(ratio), normalized_exact=str(ratio) if ratio is not None else None,
                                     score_band=band(ratio))
                    model_races.append(model_row)
    if cards:
        raise ValueError("racecard rows outside ledger")
    result = dict(reference=RELEASE, independent_matches=dict(counts), races=records, breakdown=breakdown, model_races=model_races)
    with output.open("xb") as file:
        payload = json.dumps(result, ensure_ascii=False, sort_keys=True).encode()
        file.write(payload)
    return sha256(payload).hexdigest()


def settle_race(row, finishers, payouts):
    from scoring.seven.metrics import TICKETS, settle

    roster = {str(int(r["car_number"])): canonical_name(r["name"]) for r in finishers}
    if len(roster) != len(finishers) or roster != row["roster"]:
        return {ticket: ("result_missing" if not finishers else "roster_mismatch", None) for ticket in TICKETS}
    provenance = ("source_url", "source_sha256", "retrieved_at")
    captures = {tuple(record[k] for k in provenance) for record in finishers}
    if len(captures) != 1 or not all(next(iter(captures))) or any(
            tuple(record[k] for k in provenance) not in captures for record in payouts):
        return dict.fromkeys(TICKETS, ("outcome_provenance_mismatch", None))
    if any(r["place_status"] == "unresolved_published_status" for r in finishers):
        return dict.fromkeys(TICKETS, ("finish_status_unknown", None))
    finishes = [r | {"car_number": int(r["car_number"]), "place": int(r["place"]) if r["place"] else None}
                for r in finishers]
    payments = [r | {"status": {"paid": "ok", "not_sold": "not_applicable"}.get(
        r["payout_status"], r["payout_status"]), "yen": int(r["yen"]) if r["yen"] else None} for r in payouts]
    if {str(r["car_number"]) for r in finishes if r["place_status"] == "withdrawn"} & {
            str(row["lead"]), str(row["partner"])}:
        return dict.fromkeys(TICKETS, ("withdrawn_selection", None))
    return {ticket: settle(ticket, row["lead"], row["partner"], finishes, payments) for ticket in TICKETS}


def groups(row):
    division = row["division"]
    if (division, row["grade"]) not in SCOPES:
        return []
    return [division, f"a12_{row['grade']}"] if division == "a12" else [division]


def evaluate(frozen, digest, outcomes, output):
    from scoring.seven.metrics import TICKETS, percent, wilson

    payload = frozen.read_bytes()
    if sha256(payload).hexdigest() != digest:
        raise ValueError("frozen SHA-256 mismatch")
    score_data = json.loads(payload)
    if score_data["reference"] != RELEASE:
        raise ValueError("frozen model version mismatch")
    races = score_data["races"]
    if len({(key(r), r["mode"]) for r in races}) != len(races):
        raise ValueError("duplicate frozen race and mode")
    results, payouts = (defaultdict(list) for _ in range(2))
    for index, file in ((results, "results.csv"), (payouts, "payouts.csv")):
        for row in read_csv(outcomes / file):
            index[key(row)].append(row)
    output.mkdir(parents=True, exist_ok=False)
    public_rows, settlement, bins, totals, quality = [], [], defaultdict(list), defaultdict(Counter), Counter()
    for row in races:
        identity = key(row)
        settled = (settle_race(row, results[identity], payouts[identity])
                   if row["status"] == "scored" else {})
        settlement.extend(dict(zip(KEY, identity)) | dict(mode=row["mode"], ticket=t,
                                                          status=status, yen=yen)
                          for t, (status, yen) in settled.items())
        public_rows.append({k: v for k, v in row.items() if k != "roster"})
        quality[row["mode"], row["quality"] or "missing", row["status"]] += 1
        for group in groups(row):
            if row["reason"] == "cancelled":
                continue
            totals[row["mode"], group][row["status"]] += 1
            bins[row["mode"], group, row["score_band"]].append((row, settled))
    stats, comparison = [], []
    for mode in MODES:
        for group in GROUPS:
            totals_for_group = totals[mode, group]
            comparison.append(dict(mode=mode, group=group, target=sum(totals_for_group.values()),
                                   scored=totals_for_group["scored"], unscored=totals_for_group["unscored"],
                                   excluded=totals_for_group["excluded"]))
            for bucket in (*range(19, -1, -1), None):
                selected = bins[mode, group, bucket]
                models = Counter(row["model_id"] for row, _ in selected if row["status"] == "scored")
                for ticket in TICKETS:
                    paid = [s[ticket] for _, s in selected if ticket in s]
                    valid = [yen for status, yen in paid if status in ("hit", "miss")]
                    hits = sum(status == "hit" for status, _ in paid)
                    low, high = wilson(hits, len(valid))
                    label = "95〜100" if bucket == 19 else "未付番" if bucket is None else f"{5*bucket}〜{5*bucket+5}未満"
                    stats.append(dict(mode=mode, group=group, band=label, target=len(selected),
                                      scored=sum(models.values()), unscored=len(selected)-sum(models.values()),
                                      models=json.dumps(models, ensure_ascii=False, sort_keys=True), ticket=ticket,
                                      valid=len(valid), hits=hits, hit_pct=percent(hits, len(valid)),
                                      ci95_low=low, ci95_high=high, stake_yen=100*len(valid),
                                      paid_yen=sum(valid), roi_pct=percent(sum(valid), 100*len(valid))))
    save_csv(output / "races.csv", public_rows)
    save_csv(output / "unscored.csv", [r for r in public_rows if r["status"] != "scored"], tuple(public_rows[0]))
    fieldnames = ("race_date", "venue_code", "race_number", "capture_id", "cutoff", "model_version",
                  "model_id", "lead", "partner", "status", "reason", "raw_sum", "score", "missing",
                  "item_audit", "mode", "contest_assumption")
    save_csv(output / "model_breakdown.csv", score_data["breakdown"], fieldnames)
    save_csv(output / "settlement.csv", settlement, (*KEY, "mode", "ticket", "status", "yen"))
    save_csv(output / "bands.csv", stats)
    save_csv(output / "a12_comparison.csv", [r for r in comparison if r["group"].startswith("a12")])
    save_csv(output / "quality.csv", [dict(mode=m, quality=q, status=s, races=n) for (m,q,s),n in sorted(quality.items())])
    report = {"reference": RELEASE, "models": {"challenge": "2.2", "a12": "1.0", "s": "1.0"},
              "frozen_sha256": digest, "independent_matches": score_data["independent_matches"],
              "counts": comparison}
    (output / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = ["# 2026年11月 研究用バックテスト", "", "| 条件 | 区分 | 対象 | 採点 | 未採点 | 対象外 |",
             "|---|---|---:|---:|---:|---:|"]
    lines.extend(f"| {r['mode']} | {r['group']} | {r['target']} | {r['scored']} | {r['unscored']} | {r['excluded']} |"
                 for r in comparison)
    lines.extend(["", "品質Bの出走表の値が発走前に存在したかは未確認。競り未確認の参考採点は採点上だけ競りなしと仮定。",
                  "11月集計のバンク補正は使用しない。券種別に有効な仮想100円購入のみを分母とし、2車単は方向別。",
                  f"独立検算件数 {json.dumps(score_data['independent_matches'])}。", ""])
    (output / "report.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path)
    actions = parser.add_subparsers(dest="phase", required=True)
    scoring = actions.add_parser("freeze")
    scoring.add_argument("--ledger", type=Path, required=True)
    scoring.add_argument("--cards", type=Path, required=True)
    scoring.add_argument("--out", type=Path, required=True)
    statistics = actions.add_parser("evaluate")
    statistics.add_argument("--frozen", type=Path, required=True)
    statistics.add_argument("--digest", required=True)
    statistics.add_argument("--outcomes", type=Path, required=True)
    statistics.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    load_reference(args.reference)
    start = perf_counter()
    if args.phase == "freeze":
        print(freeze(args.ledger, args.cards, args.out))
        print(json.dumps(dict(seconds=perf_counter()-start, output_bytes=args.out.stat().st_size,
                              collection_requests=0)), file=sys.stderr)
    else:
        evaluate(args.frozen, args.digest, args.outcomes, args.out)
        (args.out / "resources.json").write_text(json.dumps(dict(
            evaluate_seconds=perf_counter()-start,
            output_bytes=sum(p.stat().st_size for p in args.out.iterdir() if p.is_file()),
            collection_requests=0, paid_data_cost_yen=0), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
