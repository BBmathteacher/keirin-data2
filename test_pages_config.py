"""The Pages build's configuration check accepts the site's auth-config.json (keeps PR CI and the manual
Pages run in step: a key added to the site config must also be allowed by the build)."""
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class PagesConfig(unittest.TestCase):
    def test_build_check_accepts_the_site_config(self):
        # Plain text (no YAML dependency in CI): the python heredoc of the build's config check.
        text = (ROOT / ".github" / "workflows" / "kr-pages.yml").read_text(encoding="utf-8")
        body = text.split("<<'PY'\n", 1)[1]
        script = textwrap.dedent(body[:body.index("\n          PY\n")])
        with tempfile.TemporaryDirectory() as temporary:
            site = Path(temporary) / "_site" / "kp-analytics"
            site.mkdir(parents=True)
            shutil.copy(ROOT / "kp-analytics" / "auth-config.json", site / "auth-config.json")
            done = subprocess.run([sys.executable, "-c", script], cwd=temporary, capture_output=True, text=True,
                                  env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
