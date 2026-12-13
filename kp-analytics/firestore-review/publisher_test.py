"""Isolated Firestore and browser integration tests for the public projection."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from publish_official import (ARTIFACT_FORMAT, Emulator, convert, daily, run, stamp, unwire,
                             utc_now)
from validate_publication import STATS, TOKYO

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ui_test


def record(day_offset=1, race_number=1, *, ended=False):
    now = utc_now() - timedelta(days=30) if ended else utc_now()
    start = now - timedelta(minutes=1) if ended else now + timedelta(days=30 + day_offset)
    return {"race_date": start.astimezone(TOKYO).date().isoformat(), "venue_code": "28",
            "venue_name": "隔離テスト開催場", "race_number": race_number, "grade": "A3", "period": "day",
            "scheduled_start_at": stamp(start), "captured_at": stamp(now - timedelta(minutes=5)),
            "cutoff": stamp(now - timedelta(minutes=4, seconds=30)),
            "scored_at": stamp(now - timedelta(minutes=4)), "capture_id": "b" * 64,
            "catalog_sha256": "a" * 64, "eligibility": "verified_pre_race",
            "status": "accepted", "score": 0, "rank": "A", "model_id": "demo-formal",
            "model_version": "2.2", "private_input": "内部メモ", "display": {
                "tickets": [{"kind": "2車単", "cars": [1, 2]}],
                "lines": [{"cars": [1, 2]}],
                "riders": [{"car_number": car, "name": f"隔離選手{car}", "grade": "A3",
                            "stats": {field: 0 for field in sorted(STATS)}} for car in (1, 2)],
                "breakdown": [{"label": "承認済みテスト配点", "points": 0}],
                "bank_adjustment": 0, "selection_reason": "承認済みテスト理由",
            }}


def inputs(*rows):
    artifact = json.dumps({"format": ARTIFACT_FORMAT, "records": rows}, ensure_ascii=False).encode()
    return artifact, {"artifact_sha256": hashlib.sha256(artifact).hexdigest(),
                      "approved_models": [{"name": "demo-formal", "version": "2.2", "catalog_sha256": "a" * 64}]}


def document(store, day):
    code, body = store.get(day, anonymous=True)
    if code != 200:
        raise AssertionError(f"Anonymous read failed: {code}")
    return unwire({"mapValue": {"fields": body["fields"]}})


def reasons(report):
    return [row["reason"] for row in report["rows"]]


class PublisherTest(unittest.TestCase):
    def setUp(self):
        self.store = Emulator()

    def test_valid_publication_and_idempotent_conflicts(self):
        row = record(1)
        day = row["race_date"]
        data = inputs(row)
        self.assertEqual(reasons(run(*data)), ["would_publish"])
        self.assertEqual(self.store.get(day, anonymous=True)[0], 404)
        report = run(*data, self.store)
        self.assertEqual(reasons(report), ["published"])
        self.assertIn("updated_at", report["rows"][0])
        first = document(self.store, day)
        self.assertEqual(first["races"][0]["scoring"]["score"], 0)
        self.assertNotIn("score_100", first["races"][0]["analysis"])
        # Invitation-only: no source detail (rider names/figures, line forecasts) for invited readers.
        self.assertNotIn("lines", first["races"][0]["analysis"])
        self.assertTrue(all(set(r) == {"car_number"} for r in first["races"][0]["analysis"]["riders"]))
        self.assertNotIn("private_input", first["races"][0])
        self.assertEqual(reasons(run(*data, self.store)), ["already_published"])
        self.assertEqual(reasons(run(*inputs(row | {"score": 1}), self.store)), ["conflicting_existing_race"])
        self.assertEqual(document(self.store, day), first)

    def test_missing_unscored_and_duplicate_rows_are_rejected(self):
        valid = record(2)
        bad = deepcopy(valid)
        bad["display"]["riders"][0]["stats"]["H"] = None
        bad["race_number"] = 2
        unscored = valid | {"race_number": 3, "status": "held"}
        result = run(*inputs(valid, bad, unscored, valid), self.store)
        self.assertEqual(result["processed"], 4)
        self.assertEqual(result["published"], 0)
        self.assertEqual(reasons(result), ["duplicate_input_race", "invalid or incomplete rider stats",
                                           "not_accepted_pre_race", "duplicate_input_race"])
        self.assertEqual(self.store.get(valid["race_date"], anonymous=True)[0], 404)

    def test_server_rejects_late_write_even_when_client_calls_commit(self):
        source = record(ended=True)
        artifact, approval = inputs(source)
        day, row = convert(source, approval["approved_models"], utc_now())
        self.assertEqual(reasons(run(artifact, approval, self.store)), ["race_already_started"])
        self.assertEqual(self.store.commit(day, daily(day, [row], utc_now()), None)[0], 403)
        self.assertEqual(self.store.get(day, anonymous=True)[0], 404)

    def test_server_refuses_update_and_duplicate_even_with_publisher_claim(self):
        source = record(3)
        day = source["race_date"]
        self.assertEqual(reasons(run(*inputs(source), self.store)), ["published"])
        original = document(self.store, day)
        _, prior = self.store.get(day)
        modified = deepcopy(original["races"][0])
        modified["scoring"]["score"] = 1
        self.assertEqual(self.store.commit(day, daily(day, [modified], utc_now()), prior)[0], 403)
        self.assertEqual(self.store.commit(day, daily(day, [original["races"][0], modified], utc_now()), prior)[0], 403)
        self.assertEqual(document(self.store, day), original)

    def test_partial_storage_failure_is_retried_without_overwriting(self):
        a = record(4)
        b = a | {"race_number": 2}
        data = inputs(a, b)
        with patch.object(self.store, "commit", wraps=self.store.commit) as commit:
            original = self.store.__class__.commit
            # Disrupt the first race's commit, then allow the next race.
            failures = 4
            def failed_then_healthy(day, doc, prior):
                nonlocal failures
                if failures:
                    failures -= 1
                    return 503, {}
                return original(self.store, day, doc, prior)
            commit.side_effect = failed_then_healthy
            self.assertEqual(reasons(run(*data, self.store)), ["retry_exhausted", "published"])
        self.assertEqual(reasons(run(*data, self.store)), ["published", "already_published"])
        self.assertEqual(len(document(self.store, a["race_date"])["races"]), 2)

    def test_concurrent_race_commits_preserve_both(self):
        a = record(5)
        b = a | {"race_number": 2}
        def publish(row):
            return run(*inputs(row), Emulator())["published"]
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(list(pool.map(publish, (a, b))), [1, 1])
        self.assertEqual(len(document(self.store, a["race_date"])["races"]), 2)

    def test_invalid_approval_cannot_store(self):
        a = record(6)
        artifact, approval = inputs(a)
        with self.assertRaisesRegex(ValueError, "digest"):
            run(artifact + b" ", approval, self.store)
        self.assertEqual(reasons(run(*inputs(a | {"model_version": "unknown"}), self.store)),
                         ["model_not_approved"])
        self.assertEqual(self.store.get(a["race_date"], anonymous=True)[0], 404)

    def test_emulator_write_to_anonymous_browser_display(self):
        row = record(7) | {"score_100": 73.5}
        self.assertEqual(reasons(run(*inputs(row), self.store)), ["published"])
        ui_test.UI.setUpClass()
        try:
            case = ui_test.UI()
            try:
                page = case.open_app(analysis=True, day=row["race_date"],
                                     emulator_reader=lambda day: document(self.store, day))
                ui_test.expect(page.locator(".publication-meta")).to_contain_text("最終更新日時：2")

                ui_test.expect(page.get_by_text("73.5 / 100")).to_be_visible()
                page.locator(".race-open").click()
                ui_test.expect(page.locator(".race-detail .original-score")).to_have_text("0")
                detail = page.locator(".race-detail")
                ui_test.expect(detail.get_by_text("承認済みテスト理由")).to_be_visible()
                ui_test.expect(detail.locator(".car-2").first).to_be_visible()
            finally:
                case.doCleanups()
        finally:
            ui_test.UI.tearDownClass()


if __name__ == "__main__":
    unittest.main()
