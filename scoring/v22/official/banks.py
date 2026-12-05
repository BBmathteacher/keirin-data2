"""Publish immutable A3 escape rankings from validated bank-characteristic exports."""
import argparse
from datetime import date, datetime, timedelta
from fractions import Fraction
from hashlib import sha256
import json
from os import link
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from provenance import timestamp

JST = ZoneInfo("Asia/Tokyo")
INITIAL = "2026-11"


def bank_adjustment(ranks, policy):
    upper = next((points for threshold, points in policy["top"] if ranks["rank"] <= threshold), 0)
    bottom = ranks["bottom_rank"] <= policy["bottom"]
    if upper and bottom:
        return 0, True
    return (policy["bottom_points"] if bottom else upper), False


def period_for(month):
    y, m = map(int, month.split("-"))
    first = date(y, m, 1)
    if first.strftime("%Y-%m") != month:
        raise ValueError("version must use YYYY-MM")
    absolute = y * 12 + m - 4
    start = date(absolute // 12, absolute % 12 + 1, 1)
    return start.isoformat(), (first - timedelta(days=1)).isoformat()


def build_version(path, version, *, initial=False, published_at=None):
    raw = path.read_bytes()
    rows = [row for row in json.loads(raw) if row["group"] == "challenge"]
    if (not rows or len({row["bank_code"] for row in rows}) != len(rows)
            or any(not re.fullmatch(r"[0-9]{2}", row["bank_code"]) for row in rows)):
        raise ValueError("expected one row per A3 bank")
    period = ("2026-11-01", "2026-11-30") if initial and version == INITIAL else period_for(version)
    if initial and version != INITIAL:
        raise ValueError("only November 2026 is a bootstrap snapshot")
    if {(row["period_start"], row["period_end"]) for row in rows} != {period}:
        raise ValueError("source period differs from requested calendar window")
    source_available = max(timestamp(row["available_at"]) for row in rows)
    if source_available.astimezone(JST).date() <= date.fromisoformat(period[1]):
        raise ValueError("bank data predates end of observation window")
    if published_at is None:
        if not initial:
            raise ValueError("monthly publication time is required")
        available = source_available
    else:
        available = max(source_available, timestamp(published_at))
    ratios, venues = {}, {}
    for row in rows:
        if row["statistics_status"] != "complete":
            continue
        wins, denominator = row["escape_wins"], row["winner_count"]
        if type(wins) is not int or type(denominator) is not int or not 0 <= wins <= denominator or denominator == 0:
            raise ValueError("invalid escape wins or denominator")
        ratios[row["bank_code"]] = Fraction(wins, denominator)
        venues[row["bank_code"]] = {"wins": wins, "winner_count": denominator}
    if not venues:
        raise ValueError("no complete A3 banks")
    policy = json.loads(Path(__file__).with_name("rules.json").read_text(encoding="utf-8"))["bank"]
    for code, value in ratios.items():
        venues[code].update(rank=1 + sum(other > value for other in ratios.values()),
                            bottom_rank=1 + sum(other < value for other in ratios.values()))
        points, overlap = bank_adjustment(venues[code], policy)
        venues[code].update(points=points, overlap=overlap)
    return dict(version=version, period_start=period[0], period_end=period[1],
                available_at=available.astimezone(JST).isoformat(), source_sha256=sha256(raw).hexdigest(),
                point_policy=policy, venues=dict(sorted(venues.items())))


def publish(directory, version, artifact):
    if artifact["version"] != version:
        raise ValueError("bank version and filename differ")
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as temporary:
        staged = Path(temporary) / "snapshot.json"
        staged.write_text(json.dumps(artifact, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        link(staged, directory / f"{version}.json")


def load_registry(directories):
    seen = {}
    for directory in directories:
        for path in sorted(directory.glob("????-??.json")):
            artifact = json.loads(path.read_text(encoding="utf-8"))
            version = artifact["version"]
            if version != path.stem:
                raise ValueError("bank version and filename differ")
            if version in seen and seen[version] != artifact:
                raise ValueError(f"conflicting saved version: {version}")
            seen[version] = artifact
    return list(seen.values())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="mode", required=True)
    window = modes.add_parser("period")
    window.add_argument("version")
    new = modes.add_parser("publish")
    new.add_argument("version")
    new.add_argument("--source", type=Path, required=True)
    new.add_argument("--out", type=Path, required=True)
    new.add_argument("--initial", action="store_true")
    args = cli.parse_args()
    if args.mode == "period":
        print(*period_for(args.version))
    else:
        value = build_version(args.source, args.version, initial=args.initial,
                              published_at=None if args.initial else datetime.now(JST).isoformat(timespec="seconds"))
        publish(args.out, args.version, value)


if __name__ == "__main__":
    main()
