import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from build_analytics_pages import build, build_pages_site
from test_serve_analytics import document


class BuildAnalyticsPagesTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.artifacts = self.root / "firebase"
        self.artifacts.mkdir()
        self.out = self.root / "site"
        self.doc = document()
        self.doc["private_key"] = "example-not-for-public-output"
        self.write("readback.json", self.doc)
        self.write("payload.json", self.doc["payload"])
        self.write("status.json", {"status": "verified", "run_id": self.doc["run_id"]})

    def write(self, name, value):
        (self.artifacts / name).write_text(json.dumps(value), encoding="utf-8")

    def test_static_build_only_copies_public_projection(self):
        build(self.artifacts, self.out)
        self.assertIn('name="analytics-mode"', (self.out / "index.html").read_text())
        text = (self.out / "latest.json").read_text()
        run = json.loads(text)["run"]
        self.assertEqual(run["races"][0]["name"], "特選")
        self.assertNotIn("audit", run)
        self.assertNotIn('"score":120', text)
        self.assertNotIn("example-not-for-public-output", text)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()),
                         ["admin.js", "analytics.js", "assets", "index.html", "latest.json"])

    def test_public_counts_do_not_include_model_or_exclusion_totals(self):
        build(self.artifacts, self.out)
        run = json.loads((self.out / "latest.json").read_text())["run"]
        self.assertEqual(run["counts"], {"collected_races": 1, "collected_rows": 2})
        race = run["races"][0]
        self.assertNotIn("flags", race)
        self.assertTrue(all(set(row) == {"car", "missing"} for row in race["snapshots"]))

    def test_full_bundle_rejects_a_non_web_auth_config(self):
        panel = self.root / "base" / "kp-analytics"
        panel.mkdir(parents=True)
        (panel / "auth-config.json").write_text(json.dumps({
            "adminUid": "fixture",
            "firebase": {"apiKey": "web-api-key", "private_key": "not-public"},
        }))
        with self.assertRaisesRegex(ValueError, "Invalid public Firebase web configuration"):
            build_pages_site(self.artifacts, panel.parent, self.out)
        self.assertFalse(self.out.exists())

    def test_readback_must_match_before_any_output_is_written(self):
        self.write("payload.json", {"unrelated": True})
        with self.assertRaisesRegex(ValueError, "matching verified"):
            build(self.artifacts, self.out)
        self.assertFalse(self.out.exists())

    def test_dry_run_status_cannot_be_published(self):
        self.write("status.json", {"status": "validated_without_write", "run_id": self.doc["run_id"]})
        with self.assertRaisesRegex(ValueError, "matching verified"):
            build(self.artifacts, self.out)
        self.assertFalse(self.out.exists())
