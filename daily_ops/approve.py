"""Automatic approval of races that pass every quality check (approved 2026-12-07).

Input: one pre-race run (review draft, scores, normalized records, annotations) and its raw originals.
Output: approved-review.json (the reviewed file the public adapter reads) and approval-history.json
(every race with its decision and the checks behind it).

Public scope: ranks SS/S/A/B only. Tickets: ワイド and 2車複 for the selected lead/partner pair;
2車単 is held until its direction is decided. Lines come from the racecard line forecast,
the breakdown and selection reason from the engine's item audit. Nothing is guessed: a race that
fails any check is not approved and stays in the admin-only internal document.
"""
import argparse
import csv
from datetime import datetime, timezone
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from collection import netkeirin
from collection.kdreams import identity

from daily_ops.annotate import GROUPS, group_of, line_groups
from daily_ops.catalog import load as load_catalog
from daily_ops.periods import classify, explicit
from scoring.seven.models import maximum as model_maximum

VERSION = "auto-approval-1"
PUBLIC_RANKS = ("SS", "S", "A", "B")
STATS = "term score score_rank escape makuri sashi mark first second third other win top2 top3 S H B".split()
FEATURE_STATES = {"ok", "derived"}
ROOT = Path(__file__).resolve().parents[1]
VENUES = ROOT / "scoring" / "seven" / "evidence" / "2026-12" / "bank_characteristics.csv"
MODEL_NAMES = {"challenge": "A級チャレンジ", "a12_escape": "A級1・2班 逃げ", "a12_makuri": "A級1・2班 捲り",
               "a12_sashi": "A級1・2班 差し", "s_escape": "S級 逃げ", "s_makuri": "S級 捲り", "s_sashi": "S級 差し"}
ITEMS = {
    "bank": "バンク補正", "race_type": "レース区分", "main_size": "主力ライン人数",
    "lead_escape": "軸選手の逃げ回数", "lead_escape_rank": "軸選手の逃げ回数順位", "lead_rank": "軸選手の競走得点順位",
    "lead_score_bonus": "軸選手の競走得点", "lead_starts": "軸選手の出走数", "lead_top3": "軸選手の3着内率",
    "lead_win": "軸選手の勝率", "pair_rank": "軸・相手の得点順位", "partner_rank": "相手選手の競走得点順位",
    "partner_score_bonus": "相手選手の競走得点", "partner_top3": "相手選手の3着内率",
    "rival_escape": "他ラインの逃げ", "rival_method": "他ラインの戦法", "rival_rank": "他ラインの得点順位",
    "rival_three": "他ラインの3車構成", "rival_win": "他ラインの勝率", "rival_win_extra": "他ラインの勝率（追加）",
    "rival_young": "他ラインの若手", "second_mark": "2番手のマーク回数", "second_rank": "2番手の得点順位",
    "second_top3": "2番手の3着内率",
    # Ver.3.0 (lead_* = 先頭, second_* = 番手)
    "method_most": "決まり手回数のレース内最多", "second_win": "2番手の勝率", "second_score_bonus": "2番手の競走得点",
    "rival_size": "最長の別線の車数",
}


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def instant(text):
    value = datetime.fromisoformat(text)
    if value.utcoffset() is None:
        raise ValueError("timestamp without timezone")
    return value


def number(value):
    value = Fraction(str(value))
    return int(value) if value.denominator == 1 else float(value)


def venue_names():
    return {row["bank_code"].zfill(2): row["bank_name"] for row in read_csv(VENUES)}


def periods(normalized, pages):
    """Period per (race_date, venue_code): an explicit label on the venue's racecards first, else the
    earliest scheduled start seen for that venue."""
    first, labels = {}, {}
    for name in ("pre_race_snapshot.json", "observed_racecard.json"):
        for path in Path(normalized).rglob(name):
            rows = json.loads(path.read_text(encoding="utf-8"))
            for row in rows:
                if row.get("scheduled_start_at"):
                    key = (row["race_date"], row["venue_code"])
                    start = instant(row["scheduled_start_at"])
                    first[key] = min(first.get(key, start), start)
            if rows and rows[0].get("source_sha256") in pages:
                page = BeautifulSoup(pages[rows[0]["source_sha256"]].read_bytes(), "html.parser", from_encoding="utf-8")
                label = explicit(page)
                if label:
                    labels.setdefault((rows[0]["race_date"], rows[0]["venue_code"]), set()).add(label)
    result = {key: classify(start) for key, start in first.items()}
    result.update({key: found.pop() for key, found in labels.items() if len(found) == 1})
    return result


def manifest_periods(raw):
    """Explicit periods the netkeirin collector read from the meeting tabs (Morning/Nighter/MidNight)."""
    detail = Path(raw) / "detail_raw"
    if not detail.is_dir():
        detail = Path(raw) / "raw" / "detail_raw"
    path = detail / "manifest.json"
    found = {}
    for entry in json.loads(path.read_text(encoding="utf-8")) if path.exists() else []:
        if urlsplit(entry.get("source", "")).netloc == netkeirin.HOST and entry.get("period"):
            key = identity(entry["race_id"])
            found[(key["date"], key["venue_code"])] = entry["period"]
    return found


def snapshots(normalized):
    found = {}
    for path in Path(normalized).rglob("pre_race_snapshot.json"):
        for row in json.loads(path.read_text(encoding="utf-8")):
            found.setdefault(row["capture_id"], []).append(row)
    return found


def originals(raw):
    detail = Path(raw) / "detail_raw"
    if not detail.is_dir():
        detail = Path(raw) / "raw" / "detail_raw"
    return {sha256(p.read_bytes()).hexdigest(): p for p in detail.glob("*.html")}


MISSING_REASONS = ("not_published", "failed", "not_applicable")


def riders(rows):
    """Display riders. A stat the source did not provide is null with its reason (schema 2); a measured
    0 stays 0. Name and grade are always required. Scoring inputs were already checked by the engine,
    which holds a race as unscored when a required input is missing."""
    out = []
    for row in sorted(rows, key=lambda r: r["car_number"]):
        features = row["features"]
        state = lambda k: features.get(k, {}).get("status")
        present = lambda k: state(k) in FEATURE_STATES and features[k].get("value") is not None
        unusable = [k for k in ("name", "grade") if not present(k)]
        unusable += [k for k in STATS if not present(k) and state(k) not in MISSING_REASONS]
        if unusable:
            raise ValueError(f"missing_rider_feature:{row['car_number']}:{','.join(unusable)}")
        rider = {"car_number": row["car_number"], "name": features["name"]["value"],
                 "grade": features["grade"]["value"],
                 "stats": {k: number(features[k]["value"]) if present(k) else None for k in sorted(STATS)}}
        missing = {k: state(k) for k in sorted(STATS) if not present(k)}
        if missing:
            rider["missing"] = missing
        out.append(rider)
    return out


def breakdown(candidate):
    items = json.loads(candidate["item_audit"])
    entries = [{"label": ITEMS.get(key, key), "points": number(item["points"])} for key, item in sorted(items.items())]
    if sum(Fraction(str(e["points"])) for e in entries) != Fraction(candidate["raw_sum"]):
        raise ValueError("breakdown_does_not_sum")
    bank = number(items.get("bank", {}).get("points", 0))
    return entries, bank


def reason(race, entries, lead, partner, maximum):
    plus = sorted((e for e in entries if e["points"] > 0), key=lambda e: -e["points"])[:3]
    parts = "、".join(f"{e['label']}+{e['points']}" for e in plus) or "加点なし"
    return (f"{MODEL_NAMES[race['model_id']]}モデルが最高点（{race['score']}/{maximum}点、100点換算"
            f"{race['score_100_display']}）。軸{lead}番・相手{partner}番。主な加点: {parts}。")


def decide(race, context):
    """(decision, checks, reviewed entry or None). decision: approved / internal_only / rejected."""
    # Every check is evaluated for every scored race so the history shows whether a rank-outside race
    # would also have been publishable; the decision itself still requires a public rank.
    checks = {}
    rank = race["rank_proposed"]
    key = (race["race_date"], race["venue_code"], int(race["race_number"]))
    rows = context["snapshots"].get(race["capture_id"], [])
    active = [r for r in rows if not r.get("withdrawn")]
    final = context["finals"].get((*key, race["model_id"]))
    candidate = context["candidates"].get((*key, race["model_id"]))
    note = context["notes"].get(race["capture_id"])
    try:
        checks["unique_race"] = context["race_counts"][key] == 1
        checks["final_matches_draft"] = bool(final) and final["status"] == "scored" and final["group"] == "all_final" \
            and final["capture_id"] == race["capture_id"] and Fraction(final["score"]) == Fraction(str(race["score"]))
        checks["verified_pre_race"] = bool(rows) and all(
            r["record_type"] == "pre_race_snapshot" and r["eligibility"] == "verified_pre_race"
            and r["source_sha256"] == race["source_sha256"] for r in rows)
        start, cutoff = instant(race["scheduled_start_at"]), instant(race["cutoff"])
        checks["capture_before_cutoff_before_start"] = bool(rows) and all(
            instant(r["captured_at"]) <= cutoff < start for r in rows)
        checks["not_started"] = context["now"] < start
        checks["no_withdrawal"] = len(active) == len(rows)
        group = group_of(active) if active else None
        checks["annotation_confirmed"] = bool(note) and note.get("contest") is False and note.get("race_type") \
            is not None and (group == "challenge" or note.get("meeting") is not None)
        display_riders = riders(rows)
        checks["rider_features_complete"] = True
        page = context["pages"].get(race["source_sha256"])
        parsed = BeautifulSoup(page.read_bytes(), "html.parser", from_encoding="utf-8") if page else None
        netkeirin_page = bool(rows) and urlsplit(rows[0]["source_url"]).netloc == netkeirin.HOST
        lines = (netkeirin.line_groups(parsed) if netkeirin_page else line_groups(parsed)) if parsed else []
        lined = [c for line in lines for c in line]
        cars = {r["car_number"] for r in rows}
        checks["line_forecast_complete"] = bool(lines) and len(lined) == len(set(lined)) and set(lined) == cars
        lead, partner = int(candidate["lead"]), int(candidate["partner"])
        checks["pair_valid"] = lead != partner and {lead, partner} <= cars and (
            str(lead), str(partner)) == (final["lead"], final["partner"])
        entries, bank = breakdown(candidate)
        checks["breakdown_sums_to_raw_score"] = True
        venue = context["venues"].get(race["venue_code"])
        checks["venue_known"] = bool(venue)
        period = context["periods"].get(key[:2])
        checks["period_known"] = period is not None
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        checks["error"] = str(error)
        return ("internal_only" if rank not in PUBLIC_RANKS else "rejected"), checks, None
    if not all(v is True for v in checks.values()):
        return ("internal_only" if rank not in PUBLIC_RANKS else "rejected"), checks, None
    if rank not in PUBLIC_RANKS:
        return "internal_only", checks, None
    pair = sorted((lead, partner))
    maximum = model_maximum(race["model_id"], race["model_version"])
    entry = {k: race[k] for k in ("race_date", "venue_code", "capture_id", "model_id", "model_version", "source_sha256")}
    entry.update(race_number=key[2], catalog_sha256=context["catalog"], venue_name=venue,
                 grade="・".join(sorted({r["grade"] for r in display_riders})), period=period, rank=rank,
                 scored_at=race["cutoff"],
                 display={"tickets": [{"kind": "ワイド", "cars": pair}, {"kind": "2車複", "cars": pair}],
                          "lines": [{"cars": line} for line in lines], "riders": display_riders,
                          "breakdown": entries, "bank_adjustment": bank,
                          "selection_reason": reason(race, entries, lead, partner, maximum)})
    return "approved", checks, entry


def race_facts(prerace, raw):
    """Display facts of every captured race for the administrator-only internal document, taken from
    the same sources as approval: venue name from the venue table, period (collector tabs first, then
    racecard labels or the earliest start), grades of the entered riders and the capture time.
    {(venue_code, race_number, capture_id): {venue_name, grade, period, captured_at}}; a fact the
    sources do not give stays None (shown as missing, never guessed)."""
    pages, names = originals(raw), venue_names()
    found = periods(Path(prerace) / "normalized", pages)
    found.update(manifest_periods(raw))
    facts = {}
    for capture, rows in snapshots(Path(prerace) / "normalized").items():
        first = rows[0]
        grades = {r["features"].get("grade", {}).get("value") for r in rows}
        captured = {r.get("captured_at") for r in rows}
        facts[(first["venue_code"], int(first["race_number"]), capture)] = {
            "venue_name": names.get(first["venue_code"]),
            "grade": "・".join(sorted(grades)) if grades and None not in grades else None,
            "period": found.get((first["race_date"], first["venue_code"])),
            "captured_at": captured.pop() if len(captured) == 1 else None}
    return facts


def page_lines(rows, pages):
    """Line forecast of the captured page ([[car, ...], ...]) or None when the page has none."""
    page = pages.get(rows[0]["source_sha256"]) if rows else None
    if page is None:
        return None
    parsed = BeautifulSoup(page.read_bytes(), "html.parser", from_encoding="utf-8")
    netkeirin_page = urlsplit(rows[0]["source_url"]).netloc == netkeirin.HOST
    lines = netkeirin.line_groups(parsed) if netkeirin_page else line_groups(parsed)
    return lines or None


def source_details(prerace, raw):
    """Administrator-only source detail of every captured race: rider figures (the approval's display
    riders, with missing-value reasons) and the line forecast. {(venue, race_number, capture_id): row}.
    A race whose rider figures cannot be shown keeps riders None with the reason; nothing is filled in."""
    pages, details = originals(raw), {}
    notes = {}
    for group in GROUPS:
        path = Path(prerace) / "annotations" / f"{group}.json"
        if path.exists():
            notes.update(json.loads(path.read_text(encoding="utf-8")))
    for capture, rows in snapshots(Path(prerace) / "normalized").items():
        first, active = rows[0], [r for r in rows if not r.get("withdrawn")]
        try:
            shown, reason = riders(active), None
        except ValueError as error:
            shown, reason = None, str(error).split(":")[0]
        lines = page_lines(rows, pages)
        details[(first["venue_code"], int(first["race_number"]), capture)] = {
            "riders": shown, "riders_status": reason or "ok",
            "lines": [{"cars": line} for line in lines] if lines else None,
            "lines_status": ("ok" if lines else "source_unavailable"
                             if first["source_sha256"] not in pages else "not_published"),
            "withdrawn": sorted(r["car_number"] for r in rows if r.get("withdrawn")),
            # ジカ競り from the same capture's annotation (pre-race line forecast and rider comments):
            # True only for explicit wording, False when every line and comment was read without it,
            # None (unconfirmed) otherwise, with the annotation's basis.
            **contest(notes.get(capture))}
    return details


def contest(note):
    if not note or note.get("contest") not in (True, False, None):
        return {"contest": None, "contest_basis": None}
    evidence = note.get("evidence") or ""
    return {"contest": note.get("contest"),
            "contest_basis": evidence.split("ジカ競り=", 1)[1] if "ジカ競り=" in evidence else None}


def internal_scoring(prerace):
    """Engine evidence for the internal document. Scored races (any rank): the adopted model's breakdown,
    bank adjustment and 100-point value, from the same candidate row approval uses. Unscored races: the
    items the engine recorded as missing. Nothing is derived for a race the engine did not score.
    ({(venue, race_number, capture_id, model_id): analysis}, {(venue, race_number, capture_id): [missing]})"""
    report = Path(prerace) / "scores" / "report"
    finals = {(r["venue_code"], int(r["race_number"]), r["capture_id"], r["model_id"]): r
              for r in (read_csv(report / "final_races.csv") if (report / "final_races.csv").exists() else [])
              if r["group"] == "all_final" and r["status"] == "scored"}
    normalized = {(r["venue_code"], int(r["race_number"]), r["capture_id"], r["model_id"]): r
                  for r in read_csv(report / "normalized.csv")} if (report / "normalized.csv").exists() else {}
    analysis, missing = {}, {}
    for row in read_csv(report / "candidates.csv") if (report / "candidates.csv").exists() else []:
        key = (row["venue_code"], int(row["race_number"]), row["capture_id"], row["model_id"])
        for item in json.loads(row.get("missing") or "[]"):
            missing.setdefault(key[:3], set()).add(str(item))
        final = finals.get(key)
        if final and row["status"] == "scored" and (row["lead"], row["partner"]) == (final["lead"], final["partner"]):
            entries, bank = breakdown(row)
            norm = normalized.get(key, {})
            analysis[key] = {"model": {"name": final["model_id"], "version": final["model_version"]},
                             "maximum": number(model_maximum(final["model_id"], final["model_version"])),
                             "breakdown": entries, "bank_adjustment": bank,
                             "pair": [int(final["lead"]), int(final["partner"])],
                             "score_100": number(norm["normalized_display"]) if norm.get("normalized_display") else None}
    return analysis, {key: sorted(items) for key, items in missing.items()}


def approve(prerace, raw, now):
    draft = json.loads((prerace / "review" / "review-draft.json").read_text(encoding="utf-8"))
    report = prerace / "scores" / "report"
    history = {"version": VERSION, "decided_at": now.astimezone(timezone.utc).isoformat(), "races": []}
    if draft.get("approval_state") != "unapproved_draft" or draft.get("source_mode") != "strict" or (
            draft["final_sha256"], draft["normalized_sha256"]) != (
            digest(report / "final_races.csv"), digest(report / "normalized.csv")):
        raise ValueError("review draft does not match the scored files")
    catalog, models = load_catalog()
    notes = {}
    for group in GROUPS:
        path = prerace / "annotations" / f"{group}.json"
        if path.exists():
            notes.update(json.loads(path.read_text(encoding="utf-8")))
    ident = lambda r: (r["race_date"], r["venue_code"], int(r["race_number"]), r["model_id"])
    counts = {}
    for race in draft["races"]:
        key = (race["race_date"], race["venue_code"], int(race["race_number"]))
        counts[key] = counts.get(key, 0) + 1
    context = dict(now=now, catalog=catalog, notes=notes, race_counts=counts, venues=venue_names(),
                   snapshots=snapshots(prerace / "normalized"), pages=originals(raw),
                   finals={ident(r): r for r in read_csv(report / "final_races.csv") if r["group"] == "all_final"})
    context["periods"] = periods(prerace / "normalized", context["pages"])
    context["periods"].update(manifest_periods(raw))
    # Candidates: the scored row whose pair matches the final row of the same model.
    context["candidates"] = {}
    for row in read_csv(report / "candidates.csv"):
        final = context["finals"].get(ident(row))
        if final and row["status"] == "scored" and (row["lead"], row["partner"]) == (final["lead"], final["partner"]) \
                and row["capture_id"] == final["capture_id"]:
            context["candidates"][ident(row)] = row
    approved = []
    for race in draft["races"]:
        decision, checks, entry = decide(race, context)
        history["races"].append({"race_key": [race["race_date"], race["venue_code"], int(race["race_number"])],
                                 "capture_id": race["capture_id"], "model_id": race["model_id"],
                                 "rank": race["rank_proposed"], "decision": decision, "checks": checks})
        if entry:
            approved.append(entry)
    for race in draft.get("unscored", []):
        history["races"].append({"race_key": [race["race_date"], race["venue_code"], int(race["race_number"])],
                                 "capture_id": race.get("capture_id"), "decision": "unscored",
                                 "checks": {"status": race.get("status"), "reason": race.get("reason")}})
    reviewed = {"approval_state": "auto_approved", "approved_by": VERSION, "approved_at": history["decided_at"],
                "source_mode": "strict", "final_sha256": draft["final_sha256"],
                "normalized_sha256": draft["normalized_sha256"], "approved_models": models, "races": approved}
    history["counts"] = {d: sum(r["decision"] == d for r in history["races"])
                         for d in ("approved", "internal_only", "rejected", "unscored")}
    history["counts"]["ranks"] = {rank: sum(r.get("rank") == rank for r in history["races"] if r["decision"] != "unscored")
                                  for rank in (*PUBLIC_RANKS, "ランク外")}
    history["counts"]["all_checks_passed"] = sum(
        r["decision"] != "unscored" and bool(r["checks"]) and all(v is True for v in r["checks"].values())
        for r in history["races"])
    return reviewed, history


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prerace", type=Path, required=True, help="Output folder of daily_ops.run prerace")
    parser.add_argument("--raw-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--now", help="Decision time (ISO 8601, tests only)")
    args = parser.parse_args()
    now = instant(args.now) if args.now else datetime.now(timezone.utc)
    reviewed, history = approve(args.prerace, args.raw_dir, now)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "approved-review.json").write_text(json.dumps(reviewed, ensure_ascii=False, indent=2) + "\n",
                                                   encoding="utf-8")
    (args.out / "approval-history.json").write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n",
                                                    encoding="utf-8")
    print(json.dumps(history["counts"]))


if __name__ == "__main__":
    main()
