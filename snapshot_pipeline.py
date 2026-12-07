import argparse,json
from pathlib import Path
from collections import Counter
from provenance import inspect,features
from pipeline import run,write
from audit_v06 import load

def main():
    p=argparse.ArgumentParser(); p.add_argument('riders'); p.add_argument('lines'); p.add_argument('--out',required=True); a=p.parse_args()
    rows=load(a.riders); lines=load(a.lines); out=Path(a.out); out.mkdir(parents=True,exist_ok=True)
    checks=[dict(race_id=r.get('race_id'),car=r.get('car'),**inspect(r)) for r in rows]
    research=[features(r) for r,c in zip(rows,checks) if c['snapshot_status']!='result_excluded']
    races,analysis=run(research,lines)
    write(out/'snapshot_audit.csv',checks,['race_id','car','snapshot_status','missing_fields','eligible_for_review'])
    write(out/'research_analysis.csv',analysis,['model_version','models','race_id','car','grade','group','status','source_status','meeting_status','missing','total','escape_share','makuri_share','sashi_share','mark_share'])
    summary=dict(version='0.92',races=len(races),rows=len(rows),snapshot_status=dict(Counter(c['snapshot_status'] for c in checks)),missing_rows=sum(bool(c['missing_fields']) for c in checks),eligible_for_review=sum(c['eligible_for_review'] for c in checks),official_scores=0)
    (out/'snapshot_summary.json').write_text(json.dumps(summary,indent=2)); print(summary)
if __name__=='__main__': main()
