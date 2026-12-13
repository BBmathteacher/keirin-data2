"""The Pages build's configuration check accepts the site's auth-config.json (keeps PR CI and the manual
Pages run in step: a key added to the site config must also be allowed by the build)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent


class PagesConfig(unittest.TestCase):
    def test_build_check_accepts_the_site_config(self):
        workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "kr-pages.yml").read_text(encoding="utf-8"))
        step = next(s for s in workflow["jobs"]["build"]["steps"] if s.get("name", "").startswith("Check the site"))
        script = step["run"].split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
        with tempfile.TemporaryDirectory() as temporary:
            site = Path(temporary) / "_site" / "kp-analytics"
            site.mkdir(parents=True)
            shutil.copy(ROOT / "kp-analytics" / "auth-config.json", site / "auth-config.json")
            done = subprocess.run([sys.executable, "-c", script], cwd=temporary, capture_output=True, text=True,
                                  env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
