from http import HTTPStatus
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from admin_runs import Conflict, Runs
from analytics_lock import Busy, FirebaseRunLock, LockUnavailable


class FirebaseRunLockTest(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.lock = FirebaseRunLock(self.client)
        self.reference = self.client.collection.return_value.document.return_value

    def test_atomic_create_with_no_automatic_expiry(self):
        owner = self.lock.acquire("github:1")
        document = self.reference.create.call_args.args[0]
        self.assertEqual(document["owner"], owner)
        self.assertEqual(document["executor"], "github:1")
        self.assertNotIn("expires_at", document)
        self.assertIsNone(self.reference.create.call_args.kwargs["retry"])

    def test_conflict_does_not_change_the_existing_document(self):
        exception = RuntimeError("already exists")
        exception.code = HTTPStatus.CONFLICT
        self.reference.create.side_effect = exception
        with self.assertRaises(Busy):
            self.lock.acquire("admin:test")
        self.reference.delete.assert_not_called()

    def test_outage_fails_closed(self):
        self.reference.create.side_effect = RuntimeError("secret")
        with self.assertRaises(LockUnavailable) as failed:
            self.lock.acquire("admin:test")
        self.assertNotIn("secret", str(failed.exception))

    def test_only_matching_owner_can_release_and_delete_is_conditional(self):
        snap = self.reference.get.return_value
        snap.exists = True
        snap.to_dict.return_value = {"owner": "original"}
        self.assertFalse(self.lock.release("other"))
        self.reference.delete.assert_not_called()
        self.assertTrue(self.lock.release("original"))
        self.client.write_option.assert_called_once_with(last_update_time=snap.update_time)
        self.reference.delete.assert_called_once_with(option=self.client.write_option.return_value,
                                                      retry=None, timeout=15)

    def test_admin_busy_leaves_no_partial_run_record(self):
        with TemporaryDirectory() as directory:
            shared = Mock()
            shared.acquire.side_effect = Busy("runner is active")
            runs = Runs(directory, shared_lock=shared)
            with self.assertRaises(Conflict):
                runs.start("all")
            self.assertEqual(runs.history(), {"runs": [], "busy": False})
            shared.release.assert_not_called()
