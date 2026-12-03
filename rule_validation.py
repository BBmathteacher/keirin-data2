"""Validate research rule definitions, not race predictions or betting scores."""
import json
from pathlib import Path

from model_rules import load_models

def validate_models(config=None):
    config=load_models() if config is None else config
    reports=[]
    for name, rule in config['models'].items():
        issues=[]
        if name=='challenge_escape':
            runtime_rules = json.loads(Path(__file__).with_name("rules.json").read_text(encoding="utf-8"))
            if rule["rules"] != runtime_rules:
                raise ValueError("Challenge rule definitions disagree with evaluator configuration")
            issues.extend(rule.get('unresolved', []))
            if rule['rules']['aggregation']['allow_final']:
                raise ValueError('final evaluation enabled')
            total=None
        else:
            total=sum(rule['caps'].values())
            if total!=110: raise ValueError(name+' cap mismatch')
            conditions=rule['lead_full_conditions']
            points=sum(v['points'] if isinstance(v,dict) else v for v in conditions.values())
            if points!=rule['caps']['lead']: raise ValueError(name+' lead cap mismatch')
            if rule['allow_final']: raise ValueError('final evaluation enabled')
            issues.extend(rule.get('unresolved',[]))
        reports.append(dict(model=name, nominal_cap=total, unresolved=issues, status='research_only'))
    return reports

if __name__=='__main__':
    import json
    print(json.dumps(validate_models(),ensure_ascii=False,indent=2))
