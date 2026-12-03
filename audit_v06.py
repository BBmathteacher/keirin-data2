"""Research-only CSV integrity audit; no race recommendations or rankings."""
import csv, argparse, json
from collections import defaultdict, Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

def load(path):
    with open(path, encoding='utf-8-sig', newline='') as f: return list(csv.DictReader(f))

COUNT_FIELDS = ("first", "second", "third", "other")
RATE_FIELDS = {"win": 1, "top2": 2, "top3": 3}


def check_rate(row, field):
    """Return source values, the checked denominator, and the audit outcome."""
    counts = {key: row.get(key) for key in COUNT_FIELDS}
    result = {"reported": row.get(field), "counts": counts, "denominator": None,
              "status": "unavailable", "reason": None, "recalculated": None}
    if any(value in (None, "") for value in counts.values()):
        result["reason"] = "missing_finish_counts"
        return result
    try:
        parsed = [int(value) for value in counts.values()]
        if min(parsed) < 0:
            raise ValueError
    except (TypeError, ValueError):
        result["reason"] = "invalid_finish_counts"
        return result
    result["denominator"] = sum(parsed)
    if not result["denominator"]:
        result["reason"] = "zero_denominator"
        return result
    if result["reported"] in (None, ""):
        result["reason"] = "missing_reported_rate"
        return result
    try:
        reported = Decimal(result["reported"])
        if not reported.is_finite() or not 0 <= reported <= 100:
            raise ValueError
    except (InvalidOperation, TypeError, ValueError):
        result["reason"] = "invalid_reported_rate"
        return result
    expected = Decimal(100) * sum(parsed[:RATE_FIELDS[field]]) / result["denominator"]
    result["recalculated"] = str(expected)
    result["status"] = ("mismatch" if abs(expected - reported) > Decimal("0.1") else "matched")
    if result["status"] == "mismatch":
        result["reason"] = "outside_rate_tolerance"
    return result


def audit(riders, lines):
    races=defaultdict(list); groups=defaultdict(list)
    for r in riders: races[r['race_id']].append(r)
    for l in lines: groups[l['race_id']].append(l)
    output=[]
    for rid, rs in sorted(races.items()):
        cars=[r['car'] for r in rs]; ls=groups.get(rid,[])
        flags=[]; checked=0; mismatch=0; unavailable=0
        if len(set(cars))!=len(cars): flags.append('duplicate_car')
        if not ls: flags.append('line_missing')
        elif Counter(cars)!=Counter(l['car'] for l in ls): flags.append('line_coverage_mismatch')
        if ls and any(l.get('competition_status')!='verified' for l in ls): flags.append('competition_unverified')
        if any(r.get('source_status')!='verified_pre_race' for r in rs): flags.append('snapshot_unverified')
        for r in rs:
            if r.get("withdrawn") in (True, "True"):
                continue
            for field in RATE_FIELDS:
                status = check_rate(r, field)["status"]
                checked += status != "unavailable"
                mismatch += status == "mismatch"
                unavailable += status == "unavailable"
        if mismatch: flags.append('rate_mismatch')
        if unavailable: flags.append('rate_unavailable')
        output.append(dict(race_id=rid,riders=len(rs),challenge=all(r['grade']=='A3' for r in rs),line_rows=len(ls),rate_checked=checked,rate_mismatch=mismatch,rate_unavailable=unavailable,flags=';'.join(flags)))
    return output

def main():
    p=argparse.ArgumentParser(); p.add_argument('riders'); p.add_argument('lines'); p.add_argument('--out',default='audit.csv'); a=p.parse_args()
    rows=audit(load(a.riders),load(a.lines))
    with open(a.out,'w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=['race_id','riders','challenge','line_rows','rate_checked','rate_mismatch','rate_unavailable','flags']); w.writeheader(); w.writerows(rows)
    print(json.dumps(dict(races=len(rows),riders=sum(r['riders'] for r in rows),challenge=sum(r['challenge'] for r in rows),line_missing=sum(not r['line_rows'] for r in rows),checked=sum(r['rate_checked'] for r in rows),mismatch=sum(r['rate_mismatch'] for r in rows),unavailable=sum(r['rate_unavailable'] for r in rows)),ensure_ascii=False))
if __name__=='__main__': main()
