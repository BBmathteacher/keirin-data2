"""Emulator-only permission, approval reflection, recalculation and rollback tests."""
from copy import deepcopy
import unittest

from admin_test import Reviewer
from emulator_test import request
from publish_official import PUBLIC, utc_now
from publish_results import COLLECTION, ResultStore
from reflect_admin import ReflectionStore, digest, paths, prepare, recalculation, reflect
from results_test import DAY, export, fixture, previous_race, project, read


def propose(kind, series, version, proof, author, reviewer, **payload):
    target = f'kr_admin_v1/{kind}'
    ref = f'{series}--{version}'
    assert author.send(f'{target}/proposals/{ref}', {
        'series': series, 'version': version, 'evidence_sha256': proof,
        'submitted_by': 'author-reflection', **payload,
    }, 'submitted_at') == 200
    approval = f'{target}/approvals/{ref}'
    assert author.send(approval, {'approved_by': 'author-reflection'}, 'approved_at') == 403
    assert reviewer.send(approval, {'approved_by': 'reviewer-reflection'}, 'approved_at') == 200


class Reflection(unittest.TestCase):
    def setUp(self):
        self.store = ReflectionStore()
        self.author = Reviewer('author-reflection')
        self.reviewer = Reviewer('reviewer-reflection')

    def apply(self, kind, series, version, artifact=None):
        change = prepare(self.store, kind, series, 'apply', version, artifact)
        reflect(self.store, change, digest(change))
        return change

    def test_policy_requires_approval_and_rollback_preserves_evidence(self):
        key = 'team-reflection'
        target = f'kr_admin_v1/policies/proposals/{key}--1'
        payload = {'series': key, 'version': 1, 'evidence_sha256': '5' * 64,
                   'submitted_by': 'author-reflection',
                   'stakes': {'wide': 100, 'quinella': 200, 'exacta': 100}}
        self.assertEqual(self.author.send(target, payload, 'submitted_at'), 200)
        with self.assertRaisesRegex(ValueError, 'cannot read'):
            prepare(self.store, 'policies', key, 'apply', 1)
        approval = f'kr_admin_v1/policies/approvals/{key}--1'
        self.assertEqual(self.reviewer.send(approval, {'approved_by': 'reviewer-reflection'}, 'approved_at'), 200)
        first = self.apply('policies', key, 1)
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            prepare(self.store, 'policies', key, 'apply', 1)
        undo = prepare(self.store, 'policies', key, 'rollback')
        with self.assertRaisesRegex(ValueError, 'differs'):
            reflect(self.store, undo, '0' * 64)
        reflect(self.store, undo, digest(undo))
        state_path, audit_base = paths('policies', key)
        self.assertIsNone(self.store.read(state_path)[0]['value'])
        self.assertEqual(self.store.read(f'{audit_base}/{digest(first)}')[0]['after']['policy']['stakes']['2車複'], 200)
        self.assertEqual(request(state_path), 403)
        self.assertEqual(self.author.send(state_path, {'value': None}, 'committed_at', exists=True), 403)
        with self.assertRaisesRegex(ValueError, 'stale'):
            reflect(self.store, undo, digest(undo))

    def test_correction_recalculates_and_keeps_public_version_and_score_immutable(self):
        day = '2026-11-25'
        series = day + '_28_06'
        raw_result = fixture(day=day)
        _, baseline = project(raw_result, utc_now())
        results = ResultStore()
        self.assertEqual(results.append(day, baseline), 'saved')
        public_before = read(results, day)
        pre_race = previous_race(6)
        pre_race['analysis'].pop('private_note', None)
        for name in ('scheduled_start_at', 'captured_at'):
            pre_race[name] = pre_race[name].replace(DAY, day)
        pre_race['scoring']['scored_at'] = pre_race['scoring']['scored_at'].replace(DAY, day)
        public_score = {'schema_version': '1', 'race_date': day,
                        'publication_status': 'approved_official_v1', 'races': [pre_race]}
        self.assertEqual(request(f'{PUBLIC}/{day}', 'PATCH', public_score, token='owner'), 200)
        official_score, _ = self.store.read(f'{PUBLIC}/{day}')
        corrected = deepcopy(raw_result)
        corrected['payout'][0]['combination'] = '2=3'
        artifact, proof = export(corrected)
        propose('corrections', series, 2, proof, self.author, self.reviewer, previous_sha256=digest(baseline))
        with self.assertRaisesRegex(ValueError, 'hash differs'):
            prepare(self.store, 'corrections', series, 'apply', 2, artifact + b' ')
        first = self.apply('corrections', series, 2, artifact)
        report = recalculation(self.store, series)
        self.assertEqual((report['before']['overall']['hits'], report['after']['overall']['hits']), (1, 0))
        self.assertEqual(report['active_revision'], 2)
        self.assertIsNone(report['after']['overall']['returnRate'])
        policy_series = 'reflection-statistics'
        propose('policies', policy_series, 1, '7'*64, self.author, self.reviewer,
                stakes={'wide': 100, 'quinella': 200, 'exacta': 100})
        self.apply('policies', policy_series, 1)
        approved_report = recalculation(self.store, series, policy_series)
        self.assertEqual(approved_report['approval_policy'], f'{policy_series}--1')
        self.assertAlmostEqual(approved_report['after']['overall']['returnRate'], 200/3)
        undo = prepare(self.store, 'corrections', series, 'rollback')
        reflect(self.store, undo, digest(undo))
        self.assertEqual(recalculation(self.store, series)['after']['overall']['hits'], 1)
        self.assertEqual(read(results, day), public_before)
        self.assertEqual(self.store.read(f'{PUBLIC}/{day}')[0], official_score)
        self.assertEqual(self.store.read(f'{paths("corrections", series)[1]}/{digest(first)}')[0]['after']['version'], 2)


if __name__ == '__main__':
    unittest.main()
