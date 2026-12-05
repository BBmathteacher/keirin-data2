"""Freeze pre-race audits, then join saved official results in a separate command."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path

from backtest.engine import join_outcome, key, result_index
from scoring.a12.engine import HERE, score_race
from scoring.a12.oracle import comparable, expected
from scoring.formal import feature
from scoring.v22.official.banks import load_registry
from scoring.v22.official.engine import score_race as challenge
from scoring.v22.official.oracle import reference as challenge_reference
from scoring.v22.official.validate import compare as compare_challenge

CHALLENGE = HERE.parent / "v22" / "official"
MODELS = ("challenge", "escape", "makuri", "sashi", "integrated")
BANDS = ("<70", "70–79", "80–89", "90–99", "100–109", "110+")
STATUSES = ("scored", "unscored", "excluded", "rejected")


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def freeze(paths, notes, registry, *, challenge_notes=None, challenge_banks=None, allow_empty=False,
           research_bank_cutoff=None):
    if challenge_notes is None:
        challenge_notes = read(CHALLENGE / "evidence" / "annotations.json")
    if challenge_banks is None:
        challenge_banks = load_registry([CHALLENGE / "banks"])
    bank_options = {"research_bank_cutoff": research_bank_cutoff}
    records, used, seen = [], set(), set()
    for path in paths:
        for snapshot in sorted(path.rglob("pre_race_snapshot.json")):
            rows = read(snapshot)
            active = [r for r in rows if not r["withdrawn"]]
            grades = {feature(r, "grade") for r in active}
            if not active or not (grades == {"A3"} or grades <= {"A1", "A2"}):
                continue
            first = active[0]
            capture, decision = first["capture_id"], first["captured_at"]
            day = first["race_date"], first["venue_code"], first["race_number"]
            if day in seen:
                raise ValueError(f"duplicate archived race {day}")
            seen.add(day)
            if grades == {"A3"}:
                note = challenge_notes.get(capture, {})
                result = challenge(rows, decision, challenge_banks, note, **bank_options)
                differences = [diff for diff in compare_challenge(
                    result, challenge_reference(rows, decision, challenge_banks, note, **bank_options)) if diff[2] != diff[3]]
                if differences:
                    raise ValueError(f"challenge regression {day}: {differences}")
                records.append({"division": "challenge", "audit": result})
            else:
                used.add(capture)
                note = notes.get(capture, {})
                result = score_race(rows, decision, registry, note, **bank_options)
                if comparable(result) != expected(rows, decision, registry, note, **bank_options):
                    raise ValueError(f"A1/A2 independent recalculation differs {day}")
                if encoded(result) != encoded(score_race(rows[::-1], decision, registry, note, **bank_options)):
                    raise ValueError(f"non-deterministic input order {day}")
                records.append({"division": "a12", "audit": result})
    if set(notes) - used or (not records and not allow_empty):
        raise ValueError("annotation corpus and replay input do not match")
    return sorted(records, key=lambda r: (r["audit"]["race_date"], r["audit"]["venue_code"],
                                          r["audit"]["race_number"]))


def band(score):
    return BANDS[0] if score < 70 else BANDS[-1] if score >= 110 else BANDS[1+(score-70)//10]


def score_rows(record):
    a = record["audit"]
    if record["division"] == "challenge":
        yield "challenge", a, a["score"], a["selected_car_number"], next(
            (c.get("second_car_number") for c in a["candidates"] if c["car_number"] == a["selected_car_number"]), None)
    else:
        for model, outcome in [*a["models"].items(), ("integrated", a["integrated"])]:
            w = outcome["winner"] or {}
            yield model, outcome, w.get("score"), w.get("lead"), w.get("partner")


def evaluate(records, official):
    index = result_index(official)
    summary = {m: {"total": 0, **dict.fromkeys(STATUSES, 0),
                   "bank_missing": 0, "bank_overlap": 0,
                   "bands": {b: {"scored": 0, "matched": 0, "lead_wins": 0, "pair_top2": 0,
                                  "lead_win_evaluable": 0, "pair_top2_evaluable": 0} for b in BANDS},
                   "matched": 0, "unmatched": 0, "unmatched_reasons": Counter(), "score_distribution": Counter()}
               for m in MODELS}
    rows=[]
    for rec in records:
        a = rec["audit"]
        identity = {k:a[k] for k in ("race_date","venue_code","race_number","scheduled_start_at")}
        for model, state, score, lead, partner in score_rows(rec):
            item = summary[model]
            item["total"] += 1
            item[state["status"]] += 1
            row = {k: identity[k] for k in ("race_date","venue_code","race_number")}
            row.update(pre_capture_id=a["capture_id"], cutoff=a["cutoff"],
                       model=model,status=state["status"],reason=state["reason"],score=score,band=None,
                       lead=lead,partner=partner,lead_place=None,partner_place=None,
                       outcome="not_scored",outcome_reason=None,
                       lead_result_capture_id=None, partner_result_capture_id=None,
                       lead_result_source_sha256=None, partner_result_source_sha256=None,
                       lead_result_captured_at=None, partner_result_captured_at=None)
            if state["status"] == "scored":
                b=band(score)
                item["score_distribution"][str(score)] += 1
                item["bands"][b]["scored"] += 1
                if model=="challenge":
                    missing, overlap = a["bank_missing"], a["bank_overlap"]
                else:
                    bank=state["winner"]["items"]["bank"]["inputs"]
                    missing, overlap = bank["missing"], bank["overlap"]
                item["bank_missing"] += bool(missing)
                item["bank_overlap"] += bool(overlap)
                partners = [identity | {"car_number":number,"selected":True} for number in (lead,partner)]
                outcomes=[]
                for role, p in zip(("lead", "partner"), partners, strict=True):
                    seen = {encoded(record): record for record in index.get(key(p), [])}
                    outcome = join_outcome(p, list(seen.values()))
                    outcomes.append(outcome)
                    for field in ("capture_id", "source_sha256", "captured_at"):
                        row[f"{role}_result_{field}"] = outcome.get(f"outcome_{field}")
                row["band"]=b
                if all(r["status"]=="matched" for r in outcomes):
                    item["matched"]+=1
                    item["bands"][b]["matched"]+=1
                    lead_place, partner_place = (r["place"] for r in outcomes)
                    row.update(outcome="matched",lead_place=lead_place,partner_place=partner_place)
                    if outcomes[0]["hit"] is not None:
                        item["bands"][b]["lead_win_evaluable"] += 1
                        item["bands"][b]["lead_wins"] += bool(outcomes[0]["hit"])
                    if all(r["hit"] is not None for r in outcomes):
                        item["bands"][b]["pair_top2_evaluable"] += 1
                        item["bands"][b]["pair_top2"] += {lead_place,partner_place}=={1,2}
                else:
                    reason="+".join(sorted({r["reason"] for r in outcomes if r["status"]!="matched"}))
                    row.update(outcome="unmatched",outcome_reason=reason)
                    item["unmatched"]+=1
                    item["unmatched_reasons"][reason]+=1
            rows.append(row)
    for item in summary.values():
        for b in item["bands"].values():
            b["lead_win_rate"] = b["lead_wins"]/b["lead_win_evaluable"] if b["lead_win_evaluable"] else None
            b["pair_top2_rate"] = b["pair_top2"]/b["pair_top2_evaluable"] if b["pair_top2_evaluable"] else None
    return summary,rows


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    sub=cli.add_subparsers(dest="action",required=True)
    prepare=sub.add_parser("freeze")
    prepare.add_argument("--archive",type=Path,required=True,action="append")
    prepare.add_argument("--annotations",type=Path,default=HERE/"evidence"/"annotations.json")
    prepare.add_argument("--bank-dir",type=Path,default=[],action="append")
    prepare.add_argument("--challenge-annotations", type=Path,
                         help="capture-ID keyed notes for a new Challenge archive")
    prepare.add_argument("--challenge-bank-dir", type=Path, default=[], action="append")
    prepare.add_argument("--out",type=Path,required=True)
    outcomes=sub.add_parser("evaluate")
    outcomes.add_argument("--frozen",type=Path,required=True)
    outcomes.add_argument("--expected-sha256",required=True)
    outcomes.add_argument("--outcomes",type=Path,required=True,action="append")
    outcomes.add_argument("--out",type=Path,required=True)
    a=cli.parse_args()
    if a.action=="freeze":
        records=freeze(a.archive,read(a.annotations),load_registry([HERE/"banks",*a.bank_dir]),
                       challenge_notes=read(a.challenge_annotations) if a.challenge_annotations else None,
                       challenge_banks=load_registry([CHALLENGE/"banks",*a.challenge_bank_dir]))
        payload="".join(encoded(record)+"\n" for record in records).encode()
        with a.out.open("xb") as handle:
            handle.write(payload)
        print(sha256(payload).hexdigest())
        return
    payload=a.frozen.read_bytes()
    digest=sha256(payload).hexdigest()
    if digest!=a.expected_sha256:
        cli.error("frozen score digest mismatch")
    data=[json.loads(line) for line in payload.splitlines()]
    original=[path for base in a.outcomes for path in sorted(base.rglob("official_result.json"))]
    official=[row for file in original for row in read(file)]
    summary,rows=evaluate(data,official)
    a.out.mkdir(parents=True,exist_ok=True)
    text={"frozen_sha256":digest,"independent_race_matches":len(data),"official_result_rows":len(official),
          "official_result_races":len({key(row)[:3] for row in official}),"models":summary}
    (a.out/"backtest.json").write_text(json.dumps(text,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    with (a.out/"backtest.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


if __name__=="__main__":
    main()
