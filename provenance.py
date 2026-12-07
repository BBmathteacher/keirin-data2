"""Strict snapshot gate; never consumes result fields as features."""
from datetime import datetime
FEATURES=('race_id','car','grade','name','prefecture','age','term','style','gear','score','S','H','B','escape','makuri','sashi','mark','first','second','third','other','win','top2','top3','source_status')
REQUIRED=('score','term','escape','makuri','sashi','mark','win','top3','B')
def timestamp(value):
    t=datetime.fromisoformat(value.replace('Z','+00:00'))
    if t.utcoffset() is None: raise ValueError('timezone required')
    return t

def inspect(row):
    missing=[k for k in REQUIRED if row.get(k) in (None,'')]
    status='unverified'
    if row.get('record_type')=='result': status='result_excluded'
    elif row.get('record_type')=='pre_race' and row.get('source_status')=='verified_pre_race' and row.get('source_url'):
        try: status='verified_pre_race' if timestamp(row['captured_at']) < timestamp(row['start_at']) else 'late_snapshot'
        except (KeyError,ValueError,TypeError,AttributeError): status='invalid_timestamp'
    return dict(snapshot_status=status,missing_fields=';'.join(missing),eligible_for_review=status=='verified_pre_race' and not missing)

def features(row):
    return {k:row[k] for k in FEATURES if k in row}
