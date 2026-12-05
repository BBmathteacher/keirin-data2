"""Ver.0.95 evidence-aware partner/line/bank/race evaluators.

Only numeric points explicitly specified by the source are emitted. Other
components remain unresolved rather than being silently scored as zero.
"""
from __future__ import annotations

VALID_MODELS = {f'{g}_{m}' for g in ('a','s') for m in ('escape','makuri','sashi')}


def _nonneg_int(data, key):
    v=data.get(key)
    if v is None or v == '': return None
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise ValueError(key)
    return v


def evaluate_partner(model_id, partner):
    if model_id not in VALID_MODELS: raise ValueError('model_id')
    if not isinstance(partner, dict): raise ValueError('partner')
    # Ver.0.2 defines role and metric priorities, but not thresholds/point steps.
    priorities = {
      'escape':['sashi','mark','score','top3'],
      'makuri':['mark','sashi','score','top3'],
      'sashi':['escape','makuri','B','score','top3']}
    method=model_id.split('_')[1]
    role='lead' if method=='sashi' else 'second'
    available={k:partner.get(k) for k in priorities[method]}
    return {'component':'partner','role':role,'priority':priorities[method],
            'observed':available,'points':None,'status':'unresolved_source_has_no_partner_point_thresholds'}


def evaluate_line(model_id, line):
    if model_id not in VALID_MODELS: raise ValueError('model_id')
    if not isinstance(line, dict): raise ValueError('line')
    size=_nonneg_int(line,'main_line_size')
    contest=line.get('direct_contest')
    if contest is not None and not isinstance(contest,bool): raise ValueError('direct_contest')
    points=-20 if contest is True else None
    # The documented -20 direct contest is the only numeric line deduction
    # with a fully explicit trigger. Other line/strong-opponent definitions
    # are intentionally left unresolved pending thresholds.
    return {'component':'line','main_line_size':size,'direct_contest':contest,
            'known_points':points,'unresolved':['line_size_points','strong_opponent_thresholds',
            'opponent_penalty_activation','remaining_line_points'],
            'status':'partial' if points is not None else 'unresolved'}


def evaluate_bank(model_id, bank):
    if model_id not in VALID_MODELS: raise ValueError('model_id')
    if not isinstance(bank,dict): raise ValueError('bank')
    method=model_id.split('_')[1]
    rank=bank.get('method_rank')
    if rank is not None and (isinstance(rank,bool) or not isinstance(rank,int) or rank<1):
        raise ValueError('method_rank')
    tier='top7' if rank is not None and rank<=7 else 'bottom3' if rank is not None and rank>0 and bank.get('is_bottom3') is True else None
    return {'component':'bank','method':method,'bank':bank.get('name'),
            'method_rank':rank,'tier_candidate':tier,'points':None,
            'status':'unresolved_bank_points_and_verified_rankings_required'}


def evaluate_race_type(model_id, race_type):
    if model_id not in VALID_MODELS: raise ValueError('model_id')
    if race_type is not None and not isinstance(race_type,str): raise ValueError('race_type')
    # Ver.0.2 allocates a race-type cap, but does not specify point mapping.
    known_labels={'予選','準決勝','決勝','初日特選','一般','選抜'}
    return {'component':'race_type','value':race_type,
            'recognized_label':race_type in known_labels if race_type else None,
            'points':None,'status':'unresolved_source_has_no_race_type_point_mapping'}


def evaluate_context(model_id, partner=None, line=None, bank=None, race_type=None):
    return {
      'model':model_id,
      'partner':evaluate_partner(model_id,partner or {}),
      'line':evaluate_line(model_id,line or {}),
      'bank':evaluate_bank(model_id,bank or {}),
      'race_type':evaluate_race_type(model_id,race_type),
      'final_score_allowed':False,
      'note':'Research-only. Unspecified scoring rules are not inferred.'
    }
