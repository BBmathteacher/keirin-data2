"""Run offline replay twice and export only aggregate validation results."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from collection.replay import replay


def output_hashes(directory):
    hashes = {}
    for path in directory.rglob("*"):
        if path.is_file():
            with path.open("rb") as handle:
                hashes[path.relative_to(directory)] = hashlib.file_digest(handle, "sha256").hexdigest()
    return hashes


def check(source, report):
    report.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        first, second = root / "first", root / "second"
        first_status = replay(source, first)
        second_status = replay(source, second)
        hashes = output_hashes(first)
        identical = hashes == output_hashes(second)
        for name in ("summary.json", "coverage.json"):
            shutil.copyfile(first / name, report / name)
        summary = json.loads((first / "summary.json").read_text(encoding="utf-8"))
        result = {"identical": identical, "files": len(hashes), "replay_statuses": [first_status, second_status],
                  "saved_races": summary["totals"].get("saved_races", 0)}
        (report / "determinism.json").write_text(json.dumps(result) + "\n", encoding="utf-8")
        print(json.dumps(result))
        return int(not identical or first_status != 0 or second_status != 0 or not result["saved_races"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--raw-dir", type=Path, required=True)
    cli.add_argument("--report", type=Path, required=True)
    args = cli.parse_args()
    if args.report.resolve().is_relative_to(args.raw_dir.resolve()):
        cli.error("report must be outside the archive")
    return check(args.raw_dir, args.report)


if __name__ == "__main__":
    raise SystemExit(main())
