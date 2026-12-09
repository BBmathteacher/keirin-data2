"""Freeze all seven official scores and evaluate separately captured outcomes."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path

from scoring.a12.replay import encoded, freeze as freeze_a, read
from scoring.a12.oracle import comparable, expected
from scoring.formal import feature
from scoring.s_official.engine import HERE as S_HOME, score_race
from scoring.v22.official.banks import load_registry
from scoring.seven.metrics import MODELS, GROUPS, normalize_score, display, summarize
from scoring.seven import ranks as rank_policy
from scoring.seven.models import maximum
from scoring.v30 import engine as v30, oracle as v30_oracle
from scoring.v30.banks import load_registry as v30_banks

HERE = Path(__file__).parent
EVIDENCE = HERE / "evidence"


def freeze(archives, s_notes, s_banks, a_notes=None, a_banks=None, challenge_notes=None, challenge_banks=None,
           *, research_bank_cutoff=None):
    bank_options = {"research_bank_cutoff": research_bank_cutoff}
    a_home = HERE.parent / "a12"
    records = freeze_a(archives, a_notes if a_notes is not None else read(a_home / "evidence/annotations.json"),
                       load_registry([a_home / "banks"]) if a_banks is None else a_banks,
                       challenge_notes=challenge_notes, challenge_banks=challenge_banks, allow_empty=True,
                       **bank_options)
    for root in archives:
        for path in sorted(root.rglob("pre_race_snapshot.json")):
            rows = read(path)
            active = [r for r in rows if not r["withdrawn"]]
            if not active or not {feature(r, "grade") for r in active} <= {"S1", "S2", "SS"}:
                continue
            first = active[0]
            cutoff = first["captured_at"]
            note = s_notes.get(first["capture_id"], {})
            result = score_race(rows, cutoff, s_banks, note, **bank_options)
            if comparable(result) != expected(rows, cutoff, s_banks, note, s_grade=True, **bank_options):
                raise ValueError(f"S-class independent comparison differs: {first['source_url']}")
            if encoded(result) != encoded(score_race(rows[::-1], cutoff, s_banks, note, **bank_options)):
                raise ValueError("S-class replay differs under reversed rider order")
            records.append({"division": "s", "audit": result})
    def identity(record):
        a = record["audit"]
        return a["race_date"], a["venue_code"], a["race_number"]
    if not records or len({identity(r) for r in records}) != len(records):
        raise ValueError("expected nonempty, unique pre-race captures")
    return sorted(records, key=identity)


def freeze_v30(archives, s_notes, a_notes, challenge_notes, registry=None, *, research_bank_cutoff=None):
    """Ver.3.0 (current production scoring). Each scored race is checked against the independent
    recalculation (scoring/v30/oracle.py) and against a reversed rider order before it is frozen."""
    registry = v30_banks() if registry is None else registry
    options = {"research_bank_cutoff": research_bank_cutoff}
    records, seen = [], set()
    for root in archives:
        for path in sorted(root.rglob("pre_race_snapshot.json")):
            rows = read(path)
            active = [r for r in rows if not r["withdrawn"]]
            grades = {feature(r, "grade") for r in active}
            if not active:
                continue
            if grades == {"A3"}:
                division, notes = "challenge", challenge_notes
            elif grades <= {"A1", "A2"}:
                division, notes = "a12", a_notes
            elif grades <= {"S1", "S2", "SS"}:
                division, notes = "s", s_notes
            else:
                continue
            first = active[0]
            day = first["race_date"], first["venue_code"], first["race_number"]
            if day in seen:
                raise ValueError(f"duplicate archived race {day}")
            seen.add(day)
            note = notes.get(first["capture_id"], {})
            cutoff = first["captured_at"]
            if division == "challenge":
                score = lambda ordered: v30.score_challenge(ordered, cutoff, registry, note, **options)  # noqa: E731
            else:
                score = lambda ordered: v30.score_division(division, ordered, cutoff, registry, note, **options)  # noqa: E731
            result = score(rows)
            v30_oracle.compare(result, rows, division, note)
            if encoded(result) != encoded(score(rows[::-1])):
                raise ValueError(f"non-deterministic input order {day}")
            records.append({"division": division, "audit": result})
    return sorted(records, key=lambda r: (r["audit"]["race_date"], r["audit"]["venue_code"], r["audit"]["race_number"]))


def entries(record):
    division, audit = record["division"], record["audit"]
    base = {k: audit[k] for k in ("race_date", "venue_code", "race_number", "capture_id", "cutoff", "scheduled_start_at")}
    if division == "challenge":
        candidate = next((c for c in audit["candidates"] if c["car_number"] == audit["selected_car_number"]), {})
        models = {"challenge": (audit, {"lead": audit["selected_car_number"], "partner": candidate.get("second_car_number"),
                                        "raw_sum": audit["raw_sum"], "score": audit["score"]})}
    else:
        models = {f"{division}_{m}": (result, result["winner"] or {}) for m, result in audit["models"].items()}
    for model, (state, candidate) in models.items():
        yield base | dict(group=model, model_id=model, model_version=audit["model_version"],
                          status=state["status"], reason=state["reason"],
                          adopted_models=None,
                          **{name: candidate.get(name) for name in ("lead", "partner", "raw_sum", "score")})
    if division != "challenge":
        integrated = audit["integrated"]
        candidate = integrated["winner"] or {}
        representative = integrated.get("representative")
        combined = base | dict(group=f"{division}_integrated",
                               model_id=f"{division}_{representative}" if representative else None,
                               model_version=audit["model_version"], status=integrated["status"],
                               reason=integrated["reason"],
                               adopted_models=encoded([f"{division}_{m}" for m in integrated["models"]]),
                               **{name: candidate.get(name) for name in ("lead", "partner", "raw_sum", "score")})
        yield combined
        yield combined | {"group": "all_final"}
    else:
        yield base | dict(group="all_final", model_id="challenge", model_version=audit["model_version"],
                          status=audit["status"], reason=audit["reason"],
                          adopted_models=encoded(["challenge"] if audit["status"] == "scored" else []), **candidate)


def candidate_rows(records):
    for rec in records:
        a = rec["audit"]
        base = {k: a[k] for k in ("race_date", "venue_code", "race_number", "capture_id", "cutoff", "model_version")}
        models = {"challenge": a} if rec["division"] == "challenge" else {
            f"{rec['division']}_{m}": v for m, v in a["models"].items()}
        for model, value in models.items():
            for item in value["candidates"]:
                yield base | dict(model_id=model, lead=item.get("lead", item.get("car_number")),
                                  partner=item.get("partner", item.get("second_car_number")),
                                  status=item["status"], reason=item["reason"], raw_sum=item.get("raw_sum"),
                                  score=item["score"], missing=encoded(item.get("missing", [])),
                                  item_audit=encoded(item["items"]))


def table(directory, name, rows, *, fields=None):
    with (directory / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as file:
        if rows or fields:
            writer = csv.DictWriter(file, fields or list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def evaluate(records, official, payouts, directory):
    all_rows = [row for record in records for row in entries(record)]
    scored = [row for row in all_rows if row["status"] == "scored"]
    bands, tickets, audit = summarize(scored, official, payouts)
    normalized = []
    for row in all_rows:
        if row["group"] not in MODELS:
            continue
        ratio = normalize_score(row["model_id"], row["score"], row["model_version"])
        normalized.append(row | dict(model_maximum=maximum(row["model_id"], row["model_version"]), normalized_exact=str(ratio) if ratio is not None else None,
                                     normalized_display=display(ratio), conversion_version="1.0"))
    directory.mkdir(parents=True, exist_ok=True)
    table(directory, "candidates", list(candidate_rows(records)))
    table(directory, "final_races", [r for r in scored if r["group"] == "all_final"])
    table(directory, "normalized", normalized)
    table(directory, "bands", bands)
    table(directory, "tickets", tickets)
    # Rank totals (provisional policy) are added beside the unchanged 5-point bands.
    by_rank, rank_tickets = rank_policy.aggregate(bands, tickets)
    table(directory, "ranks", by_rank)
    table(directory, "rank_tickets", rank_tickets)
    audit_fields = [*audit]
    for row in all_rows:
        if row["status"] != "scored":
            audit_fields.append(row | {k: None for k in audit[0] if k not in row} if audit else row)
    table(directory, "audit", audit_fields)
    summary = {group: Counter(row["status"] for row in all_rows if row["group"] == group) for group in GROUPS}
    counts = dict(independent_race_matches=len(records), records_by_grade=Counter(r["division"] for r in records),
                  results=len(official), payouts=len(payouts),
                  result_races=len({(r["race_date"], r["venue_code"], r["race_number"]) for r in official}),
                  payout_races=len({(r["race_date"], r["venue_code"], r["race_number"]) for r in payouts}),
                  by_group=summary,
                  matched_by_group={group: sum(r["matched"] for r in bands if r["group"] == group) for group in GROUPS},
                  valid_virtual_bets=sum(r["valid"] for r in tickets))
    (directory / "validation.json").write_text(json.dumps(counts, ensure_ascii=False, indent=2) + "\n")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    pre = sub.add_parser("freeze")
    pre.add_argument("--archive", action="append", required=True, type=Path)
    pre.add_argument("--s-annotations", default=EVIDENCE/"s-annotations.json", type=Path)
    pre.add_argument("--a12-annotations", type=Path)
    pre.add_argument("--challenge-annotations", type=Path)
    for group in ("s", "a12", "challenge"):
        pre.add_argument(f"--{group}-bank-dir", type=Path, action="append", default=[])
    pre.add_argument("--v30-bank-dir", type=Path, action="append", default=[],
                     help="Additional Ver.3.0 bank versions (monthly versions from the administrator-only store)")
    pre.add_argument("--engine", choices=("3.0", "legacy"), default="3.0",
                     help="3.0: current scoring; legacy: preserved Ver.2.2/1.0 engines (restore and comparison)")
    pre.add_argument("--out", required=True, type=Path)
    result = sub.add_parser("evaluate")
    result.add_argument("--frozen", required=True, type=Path)
    result.add_argument("--sha256", required=True)
    result.add_argument("--outcome", action="append", required=True, type=Path)
    result.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.action == "freeze" and args.engine == "3.0":
        records = freeze_v30(args.archive, read(args.s_annotations),
                             read(args.a12_annotations) if args.a12_annotations else {},
                             read(args.challenge_annotations) if args.challenge_annotations else {},
                             v30_banks([HERE.parent / "v30" / "banks", *args.v30_bank_dir]))
    elif args.action == "freeze":
        records = freeze(args.archive, read(args.s_annotations), load_registry([S_HOME/"banks", *args.s_bank_dir]),
                         a_notes=read(args.a12_annotations) if args.a12_annotations else None,
                         a_banks=load_registry([HERE.parent/"a12/banks", *args.a12_bank_dir]),
                         challenge_notes=read(args.challenge_annotations) if args.challenge_annotations else None,
                         challenge_banks=load_registry([HERE.parent/"v22/official/banks", *args.challenge_bank_dir]))
    if args.action == "freeze":
        payload = "".join(encoded(r) + "\n" for r in records).encode()
        with args.out.open("xb") as file:
            file.write(payload)
        print(sha256(payload).hexdigest())
    else:
        payload = args.frozen.read_bytes()
        if sha256(payload).hexdigest() != args.sha256:
            parser.error("frozen score digest mismatch")
        records = [json.loads(line) for line in payload.splitlines()]
        data = [[row for archive in args.outcome for path in sorted(archive.rglob(name)) for row in read(path)]
                for name in ("official_result.json", "payout.json")]
        summary = evaluate(records, *data, args.out)
        (args.out/"frozen.sha256").write_text(args.sha256 + "\n")
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
