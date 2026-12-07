import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from deployment_secrets import load_secrets


class DeploymentSecretsTest(unittest.TestCase):
    def test_secret_is_loaded_from_a_mount(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "admin"
            path.write_text("example-value\n", encoding="utf-8")
            with patch.dict(os.environ, {"ANALYTICS_ADMIN_TOKEN_FILE": str(path)}, clear=True):
                load_secrets()
                self.assertEqual(os.environ["ANALYTICS_ADMIN_TOKEN"], "example-value")

    def test_secret_ambiguity_fails_without_disclosing_the_value(self):
        with patch.dict(os.environ, {"ANALYTICS_ADMIN_TOKEN_FILE": "/not-read",
                                     "ANALYTICS_ADMIN_TOKEN": "example-value"}, clear=True):
            with self.assertRaisesRegex(ValueError, "either ANALYTICS_ADMIN_TOKEN") as failed:
                load_secrets()
            self.assertNotIn("example-value", str(failed.exception))
