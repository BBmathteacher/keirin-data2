"""Versioned descriptive research configuration; no final scores."""
import json
from pathlib import Path

def load_models():
    return json.loads(Path(__file__).with_name('model_rules.json').read_text(encoding='utf-8'))

def models_for(grade, meeting=None):
    if grade=='A3': return ['challenge_escape']
    if meeting not in (None,'','F1'): return []
    prefix='a' if grade in ('A1','A2') else 's' if grade in ('S1','S2','SS') else None
    return [prefix+'_'+m for m in ('escape','makuri','sashi')] if prefix else []

def describe(grade, meeting=None):
    config=load_models()
    return {'version':config['version'],'models':models_for(grade,meeting),'status':'provisional_rules','score':None}
