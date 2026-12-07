"""Confirm and apply an approved change to the private, local Emulator projection."""
import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import subprocess

from publish_official import DB, Emulator, PUBLIC, unwire, utc_now, wire
from publish_results import COLLECTION, project
from validate_publication import instant

ROOT = 'kr_admin_v1'
KINDS = ('corrections', 'policies')
STAKE_NAMES = {'wide': 'ワイド', 'quinella': '2車複', 'exacta': '2車単'}


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


class ReflectionStore(Emulator):
    writer_claim = 'kr_emulator_reflector'

    def read(self, path, *, optional=False):
        code, raw = self.request('/' + path)
        if code == 404 and optional:
            return None, None
        if code != 200:
            raise ValueError(f'cannot read isolated document ({code})')
        return unwire({'mapValue': {'fields': raw['fields']}}), raw['updateTime']

    def commit_reflection(self, paths, state, event, prior):
        writes = []
        for path, row, update in zip(paths, (state, event), (prior, None)):
            fields = wire(row)['mapValue']['fields']
            if 'approval_at' in row:
                fields['approval_at'] = wire(row['approval_at'], timestamp=True)
            writes.append({
                'update': {'name': f'{DB}/documents/{path}', 'fields': fields},
                'currentDocument': {'updateTime': update} if update else {'exists': False},
                'updateTransforms': [{'fieldPath': 'committed_at', 'setToServerValue': 'REQUEST_TIME'}],
            })
        code, _ = self.request(':commit', {'writes': writes})
        if code != 200:
            raise ValueError(f'confirmation stale or commit rejected ({code})')


def paths(kind, series):
    return f'{ROOT}/{kind}/active/{series}', f'{ROOT}/{kind}/audit'


def identifier(kind, series):
    pattern = r'[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}_(0[1-9]|1[0-2])' if kind == 'corrections' else r'[a-z][a-z0-9_-]{0,39}'
    if kind not in KINDS or not re.fullmatch(pattern, series):
        raise ValueError('invalid series')
    if kind == 'corrections':
        return date.fromisoformat(series.split('_')[0]).isoformat()
    return None


def unpack_correction(artifact, day, series, old, version):
    exported = json.loads(artifact)
    if exported.get('format') != 'kr_approved_results_export_v1' or len(exported['races']) != 1:
        raise ValueError('one approved official race export required')
    result_day, row = project(exported['races'][0], utc_now())
    if result_day != day or f'{day}_{row["venue_code"]}_{row["race_number"]:02d}' != series:
        raise ValueError('approved artifact belongs to another race')
    if instant(row['captured_at']) < instant(old['row']['captured_at']):
        raise ValueError('correction predates active capture')
    return {'version': version, 'sha256': hashlib.sha256(artifact).hexdigest(),
            'row': row | {'revision': version, 'supersedes_revision': old['version']}}


def policy_content(proposal, version, series):
    stakes = proposal.get('stakes')
    if not isinstance(stakes, dict) or set(stakes) != set(STAKE_NAMES) or any(
            type(stake) is not int or not 100 <= stake <= 1000000 or stake % 100 for stake in stakes.values()):
        raise ValueError('unapproved or malformed conditions')
    return {'version': version, 'sha256': proposal['evidence_sha256'], 'policy': {
        'status': 'approved', 'id': f'{series}--{version}', 'unit_yen': 100,
        'stakes': {STAKE_NAMES[name]: stake for name, stake in stakes.items()},
    }}


def prepare(store, kind, series, action, version=None, artifact=None, *, solo_rehearsal=False):
    day = identifier(kind, series)
    active_path, audit_base = paths(kind, series)
    prior, update = store.read(active_path, optional=True)
    before = prior['value'] if prior else None
    last = prior['last_version'] if prior else (1 if day else 0)
    audit_key = None
    approval_audit = {}
    if action == 'rollback':
        if not prior or prior['action'] != 'apply':
            raise ValueError('latest change cannot be rolled back')
        event, _ = store.read(f'{audit_base}/{prior["audit_id"]}')
        if event['after'] != before:
            raise ValueError('audit state mismatch')
        after = event['before']
        audit_key = prior['audit_id']
    else:
        if type(version) is not int or not 1 <= version <= 999 or version != last + 1:
            raise ValueError('duplicate or nonconsecutive version')
        if prior and prior['action'] == 'rollback':
            raise ValueError('rollback requires a separately approved reconciliation')
        identity = f'{series}--{version}'
        proposal, _ = store.read(f'{ROOT}/{kind}/proposals/{identity}')
        approval_path = 'solo_approvals' if solo_rehearsal else 'approvals'
        approval, _ = store.read(f'{ROOT}/{kind}/{approval_path}/{identity}')
        same_person = proposal['submitted_by'] == approval['approved_by']
        if (proposal['series'], proposal['version']) != (series, version) or same_person != solo_rehearsal:
            raise ValueError('approval does not match the required mode')
        if solo_rehearsal:
            if (approval['mode'] != 'solo_rehearsal' or approval['proposal_sha256'] != proposal['evidence_sha256']
                    or approval['previous_sha256'] != proposal.get('previous_sha256')):
                raise ValueError('solo approval does not match proposal evidence')
            approval_audit = {'approval_mode': 'solo_rehearsal', 'approval_reason': approval['reason'],
                              'approval_actor': approval['approved_by'], 'approval_at': approval['approved_at']}
        audit_key = identity
        if day:
            if before is None:
                published, _ = store.read(f'{COLLECTION}/{day}')
                matches = [r for r in published['races'] if f'{day}_{r["venue_code"]}_{r["race_number"]:02d}' == series]
                if len(matches) != 1 or matches[0].get('revision', 1) != 1:
                    raise ValueError('approved correction requires one version-1 result')
                before = {'version': 1, 'sha256': digest(matches[0]), 'row': matches[0]}
            if artifact is None or hashlib.sha256(artifact).hexdigest() != proposal['evidence_sha256']:
                raise ValueError('artifact hash differs from approved proposal')
            if before['sha256'] != proposal['previous_sha256']:
                raise ValueError('previous version hash differs')
            after = unpack_correction(artifact, day, series, before, version)
        else:
            after = policy_content(proposal, version, series)
        last = version
    change = {'action': action, 'kind': kind, 'series': series, 'before': before, 'after': after,
              'audit_reference': audit_key, 'previous_update': update, 'last_version': last,
              'actor': 'kr-demo-publisher', **approval_audit}
    return change


def reflect(store, change, confirmation):
    if digest(change) != confirmation:
        raise ValueError('confirmation differs from current preview')
    change_id = confirmation
    active_path, audit_base = paths(change['kind'], change['series'])
    state = {'value': change['after'], 'last_version': change['last_version'],
             'action': change['action'], 'audit_id': change_id}
    store.commit_reflection((active_path, f'{audit_base}/{change_id}'), state, change, change['previous_update'])


def recalculation(store, series, policy_series=None):
    day = identifier('corrections', series)
    scoring, _ = store.read(f'{PUBLIC}/{day}')
    results, _ = store.read(f'{COLLECTION}/{day}')
    state, _ = store.read(paths('corrections', series)[0], optional=True)
    policy = None
    if policy_series:
        identifier('policies', policy_series)
        approval, _ = store.read(paths('policies', policy_series)[0], optional=True)
        policy = approval['value']['policy'] if approval and approval['value'] else None
    before = results['races']
    selected = [r for r in before if f'{day}_{r["venue_code"]}_{r["race_number"]:02d}' == series]
    if len(selected) != 1:
        raise ValueError('exactly one baseline result required')
    row = state['value']['row'] if state and state['value'] else selected[0]
    # The active row was already validated against the version chain. The statistics
    # collector accepts only contiguous chains, so feed this isolated effective view
    # as a single baseline and attach the actual revision separately in the report.
    effective = {key: value for key, value in row.items() if key not in ('revision', 'supersedes_revision')}
    after = [effective if r is selected[0] else r for r in before]
    source = {'day': day, 'pre': scoring['races'], 'before': before, 'after': after, 'policy': policy}
    script = Path(__file__).with_name('reflection-statistics.mjs')
    proc = subprocess.run(['node', str(script)], input=encode(source), capture_output=True, check=True)
    return json.loads(proc.stdout) | {'active_revision': row.get('revision', 1),
                                     'approval_policy': policy['id'] if policy else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('apply', 'rollback', 'statistics'))
    parser.add_argument('kind', choices=KINDS)
    parser.add_argument('series')
    parser.add_argument('--version', type=int)
    parser.add_argument('--artifact', type=Path)
    parser.add_argument('--policy')
    parser.add_argument('--confirm-sha256')
    parser.add_argument('--solo-rehearsal', action='store_true',
                        help='Read an explicitly enabled, isolated solo approval; default uses two reviewers.')
    args = parser.parse_args()
    if args.solo_rehearsal and args.action != 'apply':
        parser.error('--solo-rehearsal is available for apply only')
    store = ReflectionStore()
    if args.action == 'statistics':
        if args.kind != 'corrections':
            parser.error('statistics requires a race correction series')
        result = recalculation(store, args.series, args.policy)
    else:
        change = prepare(store, args.kind, args.series, args.action, args.version,
                         args.artifact.read_bytes() if args.artifact else None,
                         solo_rehearsal=args.solo_rehearsal)
        if args.confirm_sha256:
            reflect(store, change, args.confirm_sha256)
            result = {'committed': args.confirm_sha256}
        else:
            result = {'preview': change, 'confirm_sha256': digest(change)}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
