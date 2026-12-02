import json
from pathlib import Path
from decimal import Decimal
from math import isfinite

def evaluate(lead, second=None, rules=None):
    rules = rules if rules is not None else json.loads(Path(__file__).with_name('rules.json').read_text())
    second = second or {}
    checks = {}
    def read(data, field, maximum=None, integer=False):
        v=data.get(field)
        if v is None: return None
        if isinstance(v,bool) or not isinstance(v,(int,float)) or not isfinite(v) or v<0 or (maximum is not None and v>maximum) or (integer and int(v)!=v): raise ValueError(field)
        return v
    for name,data,field in [('lead_top3',lead,'top3'),('lead_win',lead,'win'),('second_top3',second,'top3')]:
        v=read(data,field,100); r=rules['metrics'][name]
        delta=None if v is None else int((Decimal(str(v))-Decimal(str(r['threshold'])))/Decimal(str(r['step'])))
        pts=None if v is None else (0 if name.startswith('lead') and v<r['threshold'] else r['base']+max(r['min_adjust'],min(r['max_adjust'],delta)))
        checks[name]={'value':v,'threshold':r['threshold'],'points':pts}
    v=read(lead,'escape',integer=True)
    checks['lead_escape']={'value':v,'threshold':rules['minimum_escape'],'met':None if v is None else v>=rules['minimum_escape'],'points':None}
    rank=read(second,'rank',integer=True)
    if rank==0: raise ValueError('rank')
    p=rules['second_rank_points']
    checks['second_rank']={'value':rank,'points':None if rank is None else p.get(str(int(rank)),p['other'])}
    missing=[k for k,v in checks.items() if v['value'] is None]
    return {'version':rules['version'],'checks':checks,'missing':missing,'provisional_subtotal':None if missing else sum(v['points'] for v in checks.values() if v['points'] is not None),'score':None,'status':'missing_data' if missing else 'rules_incomplete'}


def evaluate_v03(lead, second=None, line=None, rules=None):
    """Line inputs are verified aggregate observations, not inferred facts."""
    rules = rules if rules is not None else json.loads(Path(__file__).with_name('rules.json').read_text())
    result = evaluate(lead, second, rules)
    line = line or {}
    r = rules['line']
    checks = {}
    def add(key, points, kind='bool'):
        v = line.get(key)
        if v is not None:
            if kind == 'bool' and type(v) is not bool: raise ValueError(key)
            if kind == 'count' and (type(v) is not int or v < 0): raise ValueError(key)
            if kind == 'rate' and (isinstance(v,bool) or not isinstance(v,(int,float)) or not isfinite(v) or not 0 <= v <= 100): raise ValueError(key)
        checks[key] = {'value':v,'points':None if v is None else points(v)}
    add('main_size',lambda v:r['four_plus'] if v>=4 else r['three'] if v==3 else 0,'count')
    if line.get('main_size') == 0: raise ValueError('main_size')
    add('rival_escape_max',lambda v:r['escape_max'] if v else 0)
    add('rival_rank_first',lambda v:r['rank_first'] if v else 0)
    add('rival_win_highest',lambda v:0) # context flag for win penalty
    add('rival_win',lambda v:0,'rate')
    w=line.get('rival_win'); highest=line.get('rival_win_highest')
    if w is not None and highest is not None:
        checks['rival_win']['points'] = r['win_base']-min(r['win_extra_cap'],max(0,int((Decimal(str(w))-Decimal(str(r['win_threshold'])))/Decimal(str(r['win_step']))))) if highest or w>r['win_threshold'] else 0
    else: checks['rival_win']['points']=None
    add('other_young_count',lambda v:v*r['young_each'],'count')
    add('solo',lambda v:r['solo'] if v else 0)
    add('contest',lambda v:r['contest'] if v else 0)
    if line.get('main_size') is not None and line.get('solo') is not None and (line['main_size']==1)!=line['solo']: raise ValueError('solo/main_size mismatch')
    result['checks'].update(checks)
    result['missing'] += [k for k,v in checks.items() if v['value'] is None]
    result['provisional_subtotal'] = None if result['missing'] else sum(v['points'] for v in result['checks'].values() if v['points'] is not None)
    result['status']='missing_data' if result['missing'] else 'rules_incomplete'
    return result


def evaluate_v04(lead, second=None, line=None, context=None, rules=None):
    """Evaluate context using explicit bank mappings; unknowns remain missing."""
    rules = rules if rules is not None else json.loads(Path(__file__).with_name('rules.json').read_text())
    result = evaluate_v03(lead, second, line, rules)
    context = context or {}
    cfg = rules['context']
    bank = context.get('bank')
    race = context.get('race_type')
    for name, value in [('bank', bank), ('race_type', race)]:
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(name)
    bank = bank.strip() if bank is not None else None
    race = race.strip() if race is not None else None
    tier = cfg['bank_tiers'].get(bank)
    points = cfg['bank_tier_points'].get(tier)
    race_points = cfg['race_points'].get(race)
    result['checks'].update(bank={'value':bank,'tier':tier,'points':points}, race_type={'value':race,'points':race_points})
    result['missing'] += [k for k,v in [('bank',points),('race_type',race_points)] if v is None]
    result['provisional_subtotal'] = None if result['missing'] else sum(v['points'] for v in result['checks'].values() if v['points'] is not None)
    result['status'] = 'missing_data' if result['missing'] else 'rules_incomplete'
    return result


def evaluate_v05(lead, second=None, line=None, context=None, rules=None):
    """Research-only aggregate: no wagering recommendation or rank."""
    rules = rules if rules is not None else json.loads(Path(__file__).with_name('rules.json').read_text())
    result = evaluate_v04(lead, second, line, context, rules)
    scored = {k: v['points'] for k,v in result['checks'].items() if v['points'] is not None}
    result['audit'] = {'scored_components': scored, 'observed_subtotal': sum(scored.values()),
                       'missing_components': list(result['missing']), 'rules_complete': False}
    result['score'] = None
    result['rank'] = None
    result['status'] = 'missing_data' if result['missing'] else 'rules_incomplete'
    return result
