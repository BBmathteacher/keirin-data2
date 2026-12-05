import csv, argparse
from audit_v06 import load
from s_class import analyze

def main():
    p=argparse.ArgumentParser(); p.add_argument('riders'); p.add_argument('--out',default='s_class_audit.csv'); a=p.parse_args()
    rows=[]
    for r in load(a.riders):
        try: result=analyze(r)
        except ValueError as e: result={'status':'invalid','missing':[str(e)]}
        if result['status']=='out_of_scope': continue
        rows.append(dict(race_id=r['race_id'],car=r['car'],grade=r['grade'],status=result['status'],meeting_status=result.get('meeting_status','unverified'),source_status=r.get('source_status','unverified'),total=result.get('total'),missing=';'.join(result.get('missing',[])),**{k+'_share':v for k,v in result.get('shares',{}).items()}))
    fields=['race_id','car','grade','status','meeting_status','source_status','total','missing','escape_share','makuri_share','sashi_share','mark_share']
    with open(a.out,'w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)
    from collections import Counter
    print(len(rows),len({r['race_id'] for r in rows}),Counter(r['status'] for r in rows))
if __name__=='__main__': main()
