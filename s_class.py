"""Descriptive S-class statistics; F1 scope must be explicitly verified."""
from a_class import analyze as analyze_counts

def analyze(rider, meeting_grade=None):
    if rider.get('grade') not in ('S1','S2','SS'):
        return {'status':'out_of_scope'}
    if meeting_grade is not None and meeting_grade != 'F1':
        return {'status':'out_of_scope'}
    result = analyze_counts(dict(rider, grade='A1'))
    result['meeting_status'] = 'verified_f1' if meeting_grade == 'F1' else 'unverified'
    return result
