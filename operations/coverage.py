"""Calculate observed roster coverage in the imported archive cohort."""
from collections import Counter, defaultdict
import csv

from backtest.engine import fraction, key
from backtest.parallel import normalized_sources, pre_candidates

DIMENSIONS = ("dimension", "race_date", "venue_code", "grade")
FIELDS = ("reference_riders", "racecard_riders", "pre_race_riders", "result_riders", "paired_riders")


def aggregate(roots, diagnostics):
    inputs, _ = normalized_sources(roots)
    groups = defaultdict(Counter)
    paired_races = {tuple(row[name] for name in ("race_date", "venue_code", "race_number"))
                    for row in diagnostics["races"] if row["status"] == "matched"}
    for race, records in inputs.items():
        pre = records.get("pre_race_snapshot", [])
        observed = records.get("observed_racecard", [])
        results = records.get("official_result", [])
        candidates, _, _, _ = pre_candidates(pre)
        eligible = {key(row) for _, rows, _ in candidates.values() for row in rows}
        grades = defaultdict(set)
        for row in pre + observed:
            grade = row.get("features", {}).get("grade", {})
            if grade.get("status") == "ok" and grade.get("value") in ("A1", "A2", "A3", "S1", "S2", "SS", "L1"):
                grades[key(row)].add(grade["value"])
        cards = {key(row) for row in pre + observed}
        outcomes = {key(row) for row in results}
        for entry in cards | outcomes:
            values = grades.get(entry, set())
            label = next(iter(values)) if len(values) == 1 else "unknown"
            for group in (("all", "", "", ""), ("date", race[0], "", ""),
                          ("venue", "", race[1], ""), ("grade", "", "", label),
                          ("date_venue_grade", *race[:2], label)):
                counts = groups[group]
                counts.update(reference_riders=1, racecard_riders=int(entry in cards),
                              pre_race_riders=int(entry in eligible), result_riders=int(entry in outcomes),
                              paired_riders=int(race in paired_races and entry in eligible and entry in outcomes))
    rows = []
    for group, counts in sorted(groups.items()):
        rows.append(dict(zip(DIMENSIONS, group)) | dict(counts) | {
            "racecard_collection_rate": fraction(counts["racecard_riders"], counts["reference_riders"]),
            "pre_race_collection_rate": fraction(counts["pre_race_riders"], counts["reference_riders"]),
            "result_collection_rate": fraction(counts["result_riders"], counts["reference_riders"]),
            "match_rate": fraction(counts["paired_riders"], counts["pre_race_riders"]),
        })
    return rows


def write_csv(output, rows):
    columns = (*DIMENSIONS, *FIELDS, "racecard_collection_rate", "pre_race_collection_rate",
               "result_collection_rate", "match_rate")
    with output.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, columns)
        writer.writeheader()
        writer.writerows(rows)
