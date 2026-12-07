"""Descriptive A1/A2 analysis; no betting scores or predictions."""
from math import isfinite

FIELDS = ('escape','makuri','sashi','mark')
def analyze(rider):
    if rider.get('grade') not in ('A1','A2'):
        return {'status':'out_of_scope'}
    counts = {}
    for key in FIELDS:
        v = rider.get(key)
        if v is None or v == '':
            counts[key] = None
            continue
        if isinstance(v,bool): raise ValueError(key)
        n = float(v)
        if not isfinite(n) or n < 0 or not n.is_integer(): raise ValueError(key)
        counts[key] = int(n)
    missing = [k for k,v in counts.items() if v is None]
    total = None if missing else sum(counts.values())
    shares = {k: (v/total if total else None) for k,v in counts.items()}
    return {'status':'missing_data' if missing else 'descriptive_only', 'counts':counts,'missing':missing,'total':total,'shares':shares,'score':None,'rank':None}
