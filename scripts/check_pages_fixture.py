"""Build the reviewed Pages layout using a synthetic Firestore readback."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from build_analytics_pages import build_pages_site
from scripts.check_pages_preview import check
from test_serve_analytics import document


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--browser")
    args = parser.parse_args()
    fixture = document()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        artifacts = root / "firebase"
        artifacts.mkdir()
        files = {
            "readback.json": fixture,
            "payload.json": fixture["payload"],
            "status.json": {"status": "verified", "run_id": fixture["run_id"]},
        }
        for name, data in files.items():
            (artifacts / name).write_text(json.dumps(data), encoding="utf-8")
        site = root / "keirin-data2"
        build_pages_site(artifacts, args.baseline, site)
        check(site, args.browser)


if __name__ == "__main__":
    main()
