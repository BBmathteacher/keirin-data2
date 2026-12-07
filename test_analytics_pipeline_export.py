import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from analytics_pipeline_export import export
from run_pipeline import analyze, main


class AnalyticsPipelineExportTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name)
        (self.output / "analysis").mkdir()
        (self.output / "audit").mkdir()

    def prepare(self, verified=True):
        row = {
            "race_id": "101", "car": "1", "grade": "A1", "name": "Private name",
            "meeting_grade": "F1", "record_type": "pre_race",
            "source_status": "verified_pre_race" if verified else "",
            "source_url": "https://example.org/private-source-url",
            "captured_at": "2026-12-02T08:00:00+09:00",
            "start_at": "2026-12-02T09:00:00+09:00",
            "escape": "8", "makuri": "1", "sashi": "1", "mark": "",
            "first": "6", "second": "2", "third": "1", "other": "1",
            "win": "60", "top2": "80", "top3": "90",
        }
        with (self.output / "audit" / "test.log").open("w") as log:
            analyze([row], self.output, log)

    def payload(self):
        return json.loads((self.output / "firebase" / "payload.json").read_text())

    def client(self, mutate=lambda doc: None):
        client = Mock()
        reference = client.collection.return_value.document.return_value
        snap = reference.get.return_value
        snap.exists = True

        def saved():
            doc = copy.deepcopy(reference.create.call_args.args[0])
            mutate(doc)
            return doc

        snap.to_dict.side_effect = saved
        return client, reference

    def test_default_mode_does_not_touch_firestore_and_exports_filtered_records(self):
        self.prepare()
        client = Mock()
        self.assertEqual(export(self.output, "fixture", firestore_client=client)["status"],
                         "validated_without_write")
        self.assertEqual(client.mock_calls, [])
        payload = self.payload()
        self.assertEqual(payload["audit"]["evaluated_rows"], 1)
        self.assertIn("mark", payload["audit"]["snapshots"][0]["missing_fields"])
        model = payload["models"]["a_escape"]["entries"][0]
        self.assertIn("dominant_method", model["unresolved"])
        self.assertNotIn("dominant_method", model["confirmed_components"])
        self.assertNotIn("Private name", json.dumps(payload))
        self.assertNotIn("private-source-url", json.dumps(payload))

    def test_audit_only_export_is_valid(self):
        self.prepare(verified=False)
        export(self.output, "audit-only")
        self.assertEqual(self.payload()["models"], {})
        self.assertEqual(self.payload()["audit"]["evaluated_rows"], 0)

    def test_create_then_verify_full_document(self):
        self.prepare()
        client, reference = self.client()
        result = export(self.output, "live-test", publish=True, firestore_client=client)
        self.assertEqual(result["status"], "verified")
        reference.create.assert_called_once()
        reference.set.assert_not_called()
        reference.get.assert_called_once()
        doc = json.loads((self.output / "firebase" / "readback.json").read_text())
        self.assertEqual(doc["payload"], self.payload())

    def test_valid_schema_with_different_audit_fails_readback(self):
        self.prepare()
        client, _ = self.client(lambda doc: doc["payload"]["audit"].update(evaluated_rows=99))
        with self.assertRaisesRegex(ValueError, "readback differs"):
            export(self.output, "mismatch", publish=True, firestore_client=client)
        self.assertFalse((self.output / "firebase" / "readback.json").exists())

    def test_retry_verifies_an_identical_existing_document_without_overwriting(self):
        from analytics_pipeline_export import build_payload
        from scripts.publish_analytics import build_document

        self.prepare()
        document = build_document(build_payload(self.output), "retry", source="run_pipeline")
        document["published_at"] = "2026-12-03T00:00:00+00:00"
        client = Mock()
        reference = client.collection.return_value.document.return_value
        reference.get.return_value.exists = True
        reference.get.return_value.to_dict.return_value = document
        self.assertEqual(export(self.output, "retry", publish=True, resume=True,
                                firestore_client=client)["status"], "verified")
        reference.create.assert_not_called()
        reference.set.assert_not_called()

    def test_existing_document_is_not_replaced(self):
        self.prepare()
        client, reference = self.client()
        reference.create.side_effect = RuntimeError("simulated duplicate")
        with self.assertRaisesRegex(RuntimeError, "save/read failed"):
            export(self.output, "duplicate", publish=True, firestore_client=client)
        reference.set.assert_not_called()
        reference.get.assert_not_called()

    def test_rejects_unexpected_scoring_fields_before_write(self):
        self.prepare()
        path = self.output / "analysis" / "models.json"
        rows = json.loads(path.read_text())
        rows[0]["models"]["a_escape"]["score"] = 20
        path.write_text(json.dumps(rows))
        client = Mock()
        with self.assertRaisesRegex(ValueError, "Unexpected research model fields"):
            export(self.output, "invalid", publish=True, firestore_client=client)
        self.assertEqual(client.mock_calls, [])

    def test_rejects_oversized_documents_before_write(self):
        self.prepare()
        client = Mock()
        with patch("analytics_pipeline_export.DOCUMENT_BUDGET", 10):
            with self.assertRaisesRegex(ValueError, "size budget"):
                export(self.output, "oversized", publish=True, firestore_client=client)
        self.assertEqual(client.mock_calls, [])

    def test_manual_cli_passes_the_selected_write_mode(self):
        archive = self.output / "archive"
        archive.mkdir()
        out = self.output / "run"
        with (patch("run_pipeline.extract", return_value=[]),
              patch("run_pipeline.analyze"),
              patch("run_pipeline.export", return_value={}) as send):
            def create_firebase(directory, *args, **kwargs):
                (directory / "firebase").mkdir()
                return {}

            send.side_effect = create_firebase
            self.assertEqual(main(["--raw-dir", str(archive), "--out", str(out),
                                   "--run-id", "manual", "--publish-firestore"]), 0)
        send.assert_called_once_with(out, "manual", publish=True)


if __name__ == "__main__":
    unittest.main()
