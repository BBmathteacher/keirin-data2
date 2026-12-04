import json
from threading import Thread
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.request import urlopen

from serve_analytics import ROOT, create_server, latest_view, view_document


def document(run_id="working"):
    return {
        "run_id": run_id, "schema_version": "0.98", "status": "research_partial",
        "final_score_allowed": False, "published_at": "2026-12-03T08:10:00+00:00",
        "payload": {
            "format": "research_pipeline_v1", "descriptive": [],
            "models": {"a_escape": {"entries": [{
                "race_id": "101", "car": "1", "status": "research_partial",
                "missing": ["win"], "unresolved": ["line"], "score": 120,
            }]}},
            "audit": {
                "summary": {"races": 1, "converted_rows": 2}, "evaluated_rows": 1,
                "races": [{"race_id": "101", "flags": "line_missing", "race_name": "特選",
                           "start_at": "2026-12-03T18:00:00+09:00",
                           "line_prediction": [{"cars": ["1", "2"]}]}],
                "snapshots": [
                    {"race_id": "101", "car": "1", "snapshot_status": "verified_pre_race",
                     "missing_fields": "win", "captured_at": "2026-12-03T08:00:00+00:00"},
                    {"race_id": "101", "car": "2", "snapshot_status": "result_excluded",
                     "missing_fields": "", "captured_at": "2026-12-03T08:05:00+00:00"},
                ],
                "model_statuses": [{"race_id": "101", "car": "1", "status": "research_partial"}],
            },
        },
    }


class ServeAnalyticsTest(unittest.TestCase):
    def test_projection_preserves_audit_and_never_exposes_points(self):
        view = view_document(document(), "working")
        self.assertEqual(view["races"][0]["lines"], [["1", "2"]])
        self.assertEqual(view["races"][0]["models"][0]["missing"], ["win"])
        self.assertNotIn("score", view["races"][0]["models"][0])
        self.assertEqual(view["audit"]["reasons"], {"result_excluded": 1})
        self.assertEqual(view["captured_at"], "2026-12-03T08:05:00+00:00")

    def test_legacy_pipeline_documents_render_missing_metadata(self):
        doc = document()
        info = doc["payload"]["audit"]["races"][0]
        for key in ("race_name", "start_at", "line_prediction"):
            info.pop(key)
        view = view_document(doc, "working")
        self.assertIsNone(view["races"][0]["name"])
        self.assertEqual(view["races"][0]["lines"], [])

    def test_latest_skips_an_invalid_newer_result(self):
        client = Mock()
        query = client.collection.return_value.order_by.return_value
        invalid = Mock()
        invalid.id = "new"
        invalid.to_dict.return_value = dict(document("new"), final_score_allowed=True)
        valid = Mock()
        valid.id = "working"
        valid.to_dict.return_value = document()
        query.stream.return_value = iter((invalid, valid))
        self.assertEqual(latest_view(client)["run_id"], "working")
        client.collection.return_value.order_by.assert_called_once_with(
            "published_at", direction="DESCENDING"
        )

    def test_empty_query(self):
        client = Mock()
        client.collection.return_value.order_by.return_value.stream.return_value = iter(())
        self.assertIsNone(latest_view(client))

    def request(self, load, route="/api/analytics/latest"):
        with create_server("127.0.0.1", 0, load) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                return urlopen(f"http://127.0.0.1:{server.server_port}{route}", timeout=3).read()
            finally:
                server.shutdown()
                thread.join()

    def test_research_server_keeps_original_html_on_both_routes(self):
        content = (ROOT / "research.html").read_bytes()
        self.assertNotEqual(content, (ROOT / "index.html").read_bytes())
        for route in ("/", "/index.html"):
            with self.subTest(route=route):
                self.assertEqual(self.request(lambda: None, route), content)

    def test_empty_api(self):
        self.assertEqual(json.loads(self.request(lambda: None)), {"run": None})

    def test_api_never_exposes_credential_errors(self):
        def read_failure():
            raise RuntimeError("private credential details")

        with self.assertRaises(HTTPError) as failed:
            self.request(read_failure)
        with failed.exception as response:
            self.assertEqual(response.code, 503)
            self.assertNotIn(b"private", response.read())

    def test_api_does_not_serve_repository_files(self):
        with self.assertRaises(HTTPError) as failed:
            self.request(lambda: None, "/../serve_analytics.py")
        with failed.exception as response:
            self.assertEqual(response.code, 404)
