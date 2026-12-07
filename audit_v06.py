"""Research-only CSV integrity audit; no race recommendations or rankings."""
import csv, argparse, json
from collections import defaultdict, Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

def load(path):
    with open(path, encoding='utf-8-sig', newline='') as f: return list(csv.DictReader(f))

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
            for field,n in [('win',1),('top2',2),('top3',3)]:
                try:
                    counts=[int(r[k]) for k in ('first','second','third','other')]; rate=Decimal(r[field]); total=sum(counts)
                    if min(counts)<0 or not total or not rate.is_finite() or not 0<=rate<=100: raise ValueError()
                    checked+=1
                    if abs(100*Decimal(sum(counts[:n]))/total-rate)>Decimal('0.1'): mismatch+=1
                except (ValueError,InvalidOperation,KeyError,TypeError): unavailable+=1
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
