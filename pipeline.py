"""Unified descriptive research pipeline for collected CSV snapshots."""
import argparse,csv,json
from pathlib import Path
from collections import Counter
from audit_v06 import load,audit
from model_rules import describe
from a_class import analyze as a_analyze
from s_class import analyze as s_analyze

def run(riders,lines,meetings=None):
    meetings=meetings or {}
    races=audit(riders,lines)
    rows=[]
    for r in riders:
        grade=r['grade']; group='challenge' if grade=='A3' else 'a_class' if grade in ('A1','A2') else 's_class' if grade in ('S1','S2','SS') else 'out_of_scope'
        try:
            if group=='a_class': result=a_analyze(r)
            elif group=='s_class': result=s_analyze(r,meetings.get(r['race_id']))
            elif group=='challenge': result=a_analyze(dict(r,grade='A1'))
            else: result={'status':'out_of_scope'}
        except (ValueError,TypeError) as e: result={'status':'invalid','missing':[str(e)]}
        model=describe(grade,meetings.get(r['race_id']))
        rows.append(dict(model_version=model['version'],models=';'.join(model['models']),race_id=r['race_id'],car=r['car'],grade=grade,group=group,status=result['status'],source_status=r.get('source_status') or 'unverified',meeting_status=result.get('meeting_status','unverified'),missing=';'.join(result.get('missing',[])),total=result.get('total'),**{k+'_share':result.get('shares',{}).get(k) for k in ('escape','makuri','sashi','mark')}))
    return races,rows

def write(path,rows,fields):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)

def main():
    p=argparse.ArgumentParser(); p.add_argument('riders'); p.add_argument('lines'); p.add_argument('--meetings'); p.add_argument('--out',required=True); a=p.parse_args()
    meetings={r['race_id']:r['meeting_grade'] for r in load(a.meetings)} if a.meetings else {}
    races,rows=run(load(a.riders),load(a.lines),meetings); out=Path(a.out); out.mkdir(parents=True,exist_ok=True)
    write(out/'race_audit.csv',races,['race_id','riders','challenge','line_rows','rate_checked','rate_mismatch','rate_unavailable','flags'])
    write(out/'rider_analysis.csv',rows,['model_version','models','race_id','car','grade','group','status','source_status','meeting_status','missing','total','escape_share','makuri_share','sashi_share','mark_share'])
    summary=dict(version='0.91',races=len(races),riders=len(rows),groups=dict(Counter(r['group'] for r in rows)),statuses=dict(Counter(r['status'] for r in rows)),line_missing=sum(not r['line_rows'] for r in races),snapshot_unverified=sum('snapshot_unverified' in r['flags'] for r in races),rate_mismatch=sum(r['rate_mismatch'] for r in races))
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)); print(json.dumps(summary,ensure_ascii=False))
if __name__=='__main__': main()
