"""Build the versioned bank database from collected race evidence."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, time, timedelta
from fractions import Fraction
import json
from pathlib import Path
from zoneinfo import ZoneInfo

GROUPS = {"challenge": "A級チャレンジ", "a12": "A級1・2班", "s": "S級", "men": "全級班（男子）"}
METHODS = {"escape": "逃げ", "makuri": "捲り", "sashi": "差し"}
JST = ZoneInfo("Asia/Tokyo")
SUSPENDED = {
    "32": "https://www.city.chiba.jp/keizainosei/keizai/koeijigyo/saikaijiki.html",
    "54": "https://kyoto-mukomachikeirin.com/57454/",
}


def save(out, stem, rows):
    (out / f"{stem}.json").write_text(
        json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    if rows:
        with (out / f"{stem}.csv").open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def venue_record(bank, held_codes, chiba):
    code = bank["bank_code"]
    row = {key: value for key, value in bank.items() if key != "error"}
    row.update(bank_status="suspended" if code in SUSPENDED else "listed",
               status_source_url=SUSPENDED.get(code, "https://www.keirin.jp/pc/jyolist"),
               held_in_period=code in held_codes, cant_reference="center")
    if code == "32":
        # The provider's 500 m dimensions are for the demolished original bank.
        row.update(chiba, effective_straight_m=None, cant_dms=None, cant_reference="maximum")
    return row


def aggregate(evidence):
    races_by_bank = defaultdict(list)
    for race in evidence["races"]:
        if race["status"] != "girls":
            races_by_bank[race["bank_code"]].append(race)
    held_codes = {race["bank_code"] for race in evidence["races"]}
    venues = [venue_record(bank, held_codes, evidence["chiba_track"])
              for bank in evidence["banks"]]
    rows = []
    timestamps = [
        row[key]
        for row in [*venues, evidence["official_bank_record"], *evidence["calendars"],
                    *evidence["result_calendars"], *evidence["races"]]
        for key in ("bank_fetched_at", "fetched_at", "listing_fetched_at", "result_fetched_at")
        if row.get(key)
    ]
    available_at = max(max(timestamps), evidence["built_at"], datetime.combine(
        date.fromisoformat(evidence["end"]) + timedelta(days=1), time.min, JST
    ).isoformat())
    for bank in venues:
        for group in GROUPS:
            races = races_by_bank[bank["bank_code"]]
            selected = [r for r in races if group == "men" or r["group"] == group]
            observed = [r for r in selected if r["status"] == "ok"]
            missing = sum(r["status"] in {"missing", "unknown_group"} for r in selected)
            if group != "men":
                missing += sum(r["group"] is None and r["status"] != "cancelled" for r in races)
            cancelled = sum(r["status"] == "cancelled" for r in selected)
            counts = Counter(method for r in observed for method in r["methods"])
            denominator = counts.total()
            status = ("incomplete" if missing else "complete" if observed else
                      "bank_suspended" if bank["bank_status"] == "suspended" else
                      "no_races_in_group" if races else "no_meeting_in_period")
            measured = missing == 0 and bool(observed)
            row = dict(bank, group=group, group_name=GROUPS[group],
                       period_start=evidence["start"], period_end=evidence["end"],
                       available_at=available_at, result_source="楽天Kドリームス",
                       result_index_url="https://keirin.kdreams.jp/raceresult/",
                       result_fetched_at=max((r["result_fetched_at"] for r in observed), default=None),
                       statistics_status=status,
                       observed_race_count=len(observed), race_count=len(observed) if measured else None,
                       missing_race_count=missing, cancelled_race_count=cancelled,
                       winner_count=denominator if measured else None)
            for method in (*METHODS, "other"):
                row[f"{method}_wins"] = counts[method] if measured else None
                row[f"{method}_pct"] = round(100 * counts[method] / denominator, 6) if measured else None
            rows.append(row)
    return rows


def rank(rows):
    output = []
    for group in GROUPS:
        eligible = [row for row in rows if row["group"] == group and row["statistics_status"] == "complete"]
        for method in METHODS:
            def share(row):
                return Fraction(row[f"{method}_wins"], row["winner_count"])

            frequencies = Counter(map(share, eligible))
            ordered = sorted(eligible, key=lambda row: (-share(row), row["bank_code"]))
            position = 0
            for ratio, ties in sorted(frequencies.items(), reverse=True):
                for row in ordered[position:position + ties]:
                    output.append(dict(
                        group=group, group_name=GROUPS[group], method=method, method_name=METHODS[method],
                        bank_code=row["bank_code"], bank_name=row["bank_name"],
                        rank=position + 1, bottom_rank=len(eligible) - position - ties + 1,
                        tied_banks=ties, ranked_banks=len(eligible), wins=row[f"{method}_wins"],
                        race_count=row["race_count"], winner_count=row["winner_count"],
                        pct=round(float(100 * ratio), 6), top7=position < 7,
                        bottom3=len(eligible) - position - ties < 3,
                        period_start=row["period_start"], period_end=row["period_end"],
                        available_at=row["available_at"],
                    ))
                position += ties
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    evidence = json.loads(args.evidence.read_text(encoding="utf-8"))
    args.output.mkdir(parents=True, exist_ok=True)
    evidence.setdefault("built_at", datetime.now(JST).isoformat(timespec="seconds"))
    rows = aggregate(evidence)
    rankings = rank(rows)
    save(args.output, "bank_characteristics", rows)
    save(args.output, "national_rankings", rankings)
    save(args.output, "top7_bottom3", [row for row in rankings if row["top7"] or row["bottom3"]])
    save(args.output, "retired_banks", evidence["official_bank_record"]["retired"])
    (args.output / "race_evidence.json").write_text(
        json.dumps(evidence, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
