"""Audit exact race/pilot joins from stored normalization outputs without changing them."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from seven_public_adapter import race
from validate_publication import instant

KINDS = ("pre_race_snapshot", "official_result", "payout", "observed_racecard")


def audit(root):
    groups = defaultdict(lambda: defaultdict(dict))
    for kind in KINDS:
        for path in sorted(root.rglob(kind + ".json")):
            for row in json.loads(path.read_bytes()):
                if row.get("record_type") != kind:
                    raise ValueError("mixed archive record types")
                payload = json.dumps(row, sort_keys=True, ensure_ascii=False)
                groups[race(row)][kind][payload] = row
    racing, causes, counts = [], Counter(), Counter()
    for key, values in sorted(groups.items()):
        rows = {kind: list(values[kind].values()) for kind in KINDS}
        counts.update({kind: len(items) for kind, items in rows.items()})
        pre = rows["pre_race_snapshot"]
        result = rows["official_result"]
        drivers = {item["car_number"] for item in pre}
        if not pre:
            reason = "missing_verified_pre_race" if result else "missing_both"
        elif not result:
            reason = "missing_official_result"
        elif len({r["capture_id"] for r in pre}) != 1 or len({r["capture_id"] for r in result}) != 1:
            reason = "conflicting_captures"
        elif any(row["eligibility"] != "verified_pre_race" or
                 instant(row["captured_at"]) >= instant(row["scheduled_start_at"]) for row in pre):
            reason = "pre_race_time_invalid"
        elif any(instant(row["captured_at"]) < max(instant(r["scheduled_start_at"]) for r in pre) for row in result):
            reason = "result_time_invalid"
        elif drivers != {item["car_number"] for item in result} or len(drivers) != len(pre) or len(drivers) != len(result):
            reason = "rider_keys_differ"
        else:
            reason = "joined"
        causes[reason] += 1
        racing.append({"key": key, "reason": reason, "pre_riders": len(pre), "result_riders": len(result)})
    return {"race_count": len(groups), "causes": dict(causes), "row_counts": dict(counts), "races": racing}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("normalization_root", type=Path)
    args = cli.parse_args()
    print(json.dumps(audit(args.normalization_root), ensure_ascii=False, indent=2))
