"""Automatic race annotations from the pre-race racecard (approved 2026-12-07).

- meeting (FⅠ/FⅡ): the grade badge of the original pre-race page
- race_type: the race title of the same page (for example "A級特予選")
- contest (ジカ競り): True only when the page states it explicitly; otherwise None (unconfirmed).
  Unconfirmed races follow the existing engines (held / unscored) and are listed for administrators,
  who can supply a confirmed value through an override file.

Annotations use the existing engine schema and are keyed by capture_id, split by grade group, so the
A1/A2 engine receives only A1/A2 captures. The original HTML is matched by its SHA-256.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata

from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from collection import netkeirin

VERSION = "auto-annotation-1"
FIELDS = ("capture_id", "source_sha256", "meeting", "race_type", "contest", "evidence")
CHALLENGE_FIELDS = ("capture_id", "source_sha256", "race_type", "contest", "evidence")
# Explicit statements of a planned direct contest. Generic wording is never read as a contest.
CONTEST = re.compile(r"ジカ競り|ジカ|競り込み|競り込む")
# Wording that may describe a contest but is not explicit: the race is held for an administrator.
AMBIGUOUS = re.compile(r"競り|競る|番手勝負|番手を主張")
GROUPS = {"s": {"S1", "S2", "SS"}, "a12": {"A1", "A2"}, "challenge": {"A3"}}
MEETINGS = {"FI": "F1", "FII": "F2"}


def nfkc(text):
    return unicodedata.normalize("NFKC", text or "").strip()


def line_groups(page):
    """Line forecast of the racecard as ordered car lists (same reading as run_pipeline)."""
    line = page.select_one(".racecard_footer-contents .line_position")
    groups, group = [], []
    for marker in line.select(":scope > .icon_p") if line else []:
        if "space" in marker.get("class", []):
            if group:
                groups.append(group)
                group = []
            continue
        car = marker.find("span", class_=re.compile(r"^p00[1-9]$"))
        if car and re.fullmatch(r"[1-9]", car.get_text(strip=True)):
            group.append(int(car.get_text(strip=True)))
    if group:
        groups.append(group)
    return groups


def line_cars(page):
    line = page.select_one(".racecard_footer-contents .line_position")
    return {c for g in line_groups(page) for c in g}, nfkc(line.get_text(" ")) if line else ""


SCORE = re.compile(r"\d{2,3}\.\d{1,2}")


def comments(tables):
    """Rider comments by car number from the saved comment table.

    Rows do not line up with the header (bracket cells span rows), so the comment is located by
    content: it is the cell right after the competition score (two or three digit decimal), and the
    car number is five cells before the score (車番, 選手名, 級班, 脚質, ギヤ倍数, 競走得点)."""
    found = {}
    for table in tables or []:
        if not table or not any("選手コメント" in nfkc(cell) for cell in table[0]):
            continue
        for row in table[1:]:
            cells = [nfkc(cell) for cell in row]
            score = next((i for i, c in enumerate(cells) if SCORE.fullmatch(c)), None)
            if score is None or score < 5 or score + 1 >= len(cells) or not re.fullmatch(r"[1-9]", cells[score - 5]):
                continue
            found[int(cells[score - 5])] = cells[score + 1]
    return found


def page_facts(html, tables, cars, group, source="kdreams"):
    """meeting, race_type, contest (True / False / None) and the evidence wording."""
    page = BeautifulSoup(html, "html.parser", from_encoding="utf-8")
    if source == "netkeirin":
        meeting, race_type, line_text = netkeirin.facts(page)
        race_type = race_type or ""
        lined = {c for g in netkeirin.line_groups(page) for c in g}
        said = netkeirin.comments(page)
    else:
        badge = page.select_one(".raceinfo_contents-title .icon_grade")
        meeting = nfkc(badge.get_text(strip=True)) if badge else ""
        meeting = MEETINGS.get(meeting, meeting) or None
        # The race class label of the racecard header (for example A級特予選, S級準決勝, チャレンジ予選).
        status = page.select_one(".racecard_header span.status")
        race_type = nfkc(status.get_text(strip=True)) if status else ""
        lined, line_text = line_cars(page)
        said = comments(tables)
    if group == "challenge":
        # The challenge engine reads the bare round (予選, 一般, 選抜, 準決勝, 決勝).
        # netkeirin writes A級チャレンジ rounds as "A級チ一般" and the like.
        race_type = race_type.removeprefix("A級").removeprefix("チャレンジ").removeprefix("チ").strip()
    texts = [line_text, *said.values()]
    explicit = sorted({m.group(0) for t in texts for m in CONTEST.finditer(t)})
    vague = sorted({m.group(0) for t in texts for m in AMBIGUOUS.finditer(t)})
    complete = cars <= lined and all(said.get(car) for car in cars)
    if explicit:
        contest, reason = True, f"明示記載「{'・'.join(explicit)}」"
    elif vague:
        contest, reason = None, f"明示ではない記載「{'・'.join(vague)}」のため未確認"
    elif complete:
        # Same standard as the confirmed corpus: every line forecast and rider comment was read
        # and none states a direct contest.
        contest, reason = False, "全車の並び予想と選手コメントに記載なし"
    else:
        contest, reason = None, "並び予想または選手コメントが揃わず判定材料不足のため未確認"
    evidence = (f"{VERSION}: 発走前原本から自動抽出。開催区分=グレード表示「{meeting}」、"
                f"レース区分=出走表見出し「{race_type}」、ジカ競り={reason}")
    return meeting, race_type or None, contest, evidence


def snapshots(normalized, snapshot="pre_race_snapshot.json"):
    for path in sorted(Path(normalized).rglob(snapshot)):
        rows = json.loads(path.read_text(encoding="utf-8"))
        active = [r for r in rows if not r.get("withdrawn")]
        if active:
            yield active


def group_of(rows):
    grades = {(r["features"].get("grade") or {}).get("value") for r in rows}
    if grades == {"A3"}:
        return "challenge"
    for group, allowed in GROUPS.items():
        if group != "challenge" and grades <= allowed:
            return group
    return None


def originals(raw):
    detail = Path(raw) / "detail_raw"
    if not detail.is_dir():
        detail = Path(raw) / "raw" / "detail_raw"
    return {sha256(p.read_bytes()).hexdigest(): p for p in detail.glob("*.html")}


def annotate(raw, normalized, overrides=None, snapshot="pre_race_snapshot.json"):
    """Return ({group: {capture_id: note}}, rows an administrator must confirm)."""
    pages = originals(raw)
    notes = {group: {} for group in GROUPS}
    pending = []
    overrides = dict(overrides or {})
    for rows in snapshots(normalized, snapshot):
        first = rows[0]
        group = group_of(rows)
        page = pages.get(first["source_sha256"])
        if group is None or page is None:
            continue
        tables_path = page.with_suffix(".json")
        tables = json.loads(tables_path.read_text(encoding="utf-8")) if tables_path.exists() else []
        cars = {row["car_number"] for row in rows}
        source = "netkeirin" if urlsplit(first.get("source_url") or "").netloc == netkeirin.HOST else "kdreams"
        meeting, race_type, contest, evidence = page_facts(page.read_bytes(), tables, cars, group, source)
        note = dict(capture_id=first["capture_id"], source_sha256=first["source_sha256"], meeting=meeting,
                    race_type=race_type, contest=contest, evidence=evidence)
        override = overrides.pop(first["capture_id"], None)
        if override is not None:
            if (set(override) - {"contest", "meeting", "race_type", "confirmed_by", "reason"}
                    or not override.get("reason") or not override.get("confirmed_by")
                    or ("contest" in override and override["contest"] is not None
                        and type(override["contest"]) is not bool)):
                raise ValueError(f"invalid override for {first['capture_id']}")
            note.update({k: override[k] for k in ("contest", "meeting", "race_type") if k in override})
            note["evidence"] += f" / 管理者確認({override['confirmed_by']}): {override['reason']}"
        fields = CHALLENGE_FIELDS if group == "challenge" else FIELDS
        notes[group][first["capture_id"]] = {k: note[k] for k in fields}
        unknown = [k for k in ("meeting", "race_type", "contest")
                   if note[k] is None and not (k == "meeting" and group == "challenge")]
        if unknown:
            pending.append(dict(group=group, race_date=first["race_date"], venue_code=first["venue_code"],
                                race_number=first["race_number"], capture_id=first["capture_id"],
                                meeting=note["meeting"], race_type=note["race_type"], contest=note["contest"],
                                unconfirmed=unknown, evidence=note["evidence"]))
    if overrides:
        raise ValueError(f"overrides name captures that are not in this run: {sorted(overrides)}")
    return notes, pending


def compare(notes, reference):
    """Agreement with confirmed annotations, by field (counts only, no page text)."""
    report = {}
    for group, data in notes.items():
        shared = set(data) & set(reference.get(group, {}))
        report[group] = {"auto": len(data), "confirmed": len(reference.get(group, {})), "shared": len(shared),
                         **{f"{k}_agree": sum(data[c].get(k) == reference[group][c].get(k) for c in shared)
                            for k in ("meeting", "race_type", "contest")}}
        # A contest the reference rules out must never be guessed the other way.
        report[group]["contest_opposite"] = sum(
            None not in (data[c]["contest"], reference[group][c]["contest"])
            and data[c]["contest"] != reference[group][c]["contest"] for c in shared)
    return report


def diagnose(raw, normalized, reference):
    """Structure only (labels, header names, counts): no rider names, comments or figures."""
    from collections import Counter
    pages = originals(raw)
    pairs, reasons, headers, titles = Counter(), Counter(), Counter(), Counter()
    spans, rowshape, fills, slot = Counter(), Counter(), Counter(), Counter()
    for rows in snapshots(normalized, snapshot):
        first, group = rows[0], group_of(rows)
        page = pages.get(first["source_sha256"])
        if group is None or page is None:
            continue
        tables_path = page.with_suffix(".json")
        tables = json.loads(tables_path.read_text(encoding="utf-8")) if tables_path.exists() else []
        for table in tables:
            if table and any("コメント" in nfkc(c) for row in table[:2] for c in row):
                headers[(tuple(nfkc(c) for c in table[0]), len(table))] += 1
        soup = BeautifulSoup(page.read_bytes(), "html.parser", from_encoding="utf-8")
        title = soup.select_one(".racecard_header h2.title")
        titles[repr([(c.name or "text") for c in title.children]) if title else "none"] += 1
        from daily_ops.periods import classify, explicit
        start = soup.select_one(".racecard_header .time dt.start + dd")
        slot[(explicit(soup), "first race" if first["race_number"] == 1 else "later race",
              classify(start.get_text(strip=True)) if start else None)] += 1
        # Labels around the title that look like a race class (級, 予選, 決勝, 選抜, 特選, 一般).
        header = soup.select_one(".racecard_header")
        for node in header.find_all(True) if header else []:
            own = nfkc(" ".join(t for t in node.find_all(string=True, recursive=False)))
            if own and re.search(r"級|予選|決勝|選抜|特選|一般|チャレンジ", own) and len(own) <= 20:
                spans[(node.name, " ".join(node.get("class", [])), own)] += 1
        for table in tables:
            if table and any("選手コメント" in nfkc(c) for c in table[0]):
                shape = tuple(len(row) for row in table[1:])
                cars = tuple(next((i for i, c in enumerate(row) if re.fullmatch(r"[1-9]", nfkc(c))), None)
                             for row in table[1:])
                filled = tuple(sum(1 for c in row if nfkc(c)) for row in table[1:])
                rowshape[(shape, cars)] += 1
                fills[filled] += 1
        _, race_type, _, evidence = page_facts(page.read_bytes(), tables, {r["car_number"] for r in rows}, group)
        pairs[(group, race_type, (reference.get(group, {}).get(first["capture_id"]) or {}).get("race_type"))] += 1
        reasons[evidence.split("ジカ競り=")[-1][:12]] += 1
    for name, counter in (("race_type auto/confirmed", pairs), ("contest reason", reasons),
                          ("comment tables", headers), ("title children", titles),
                          ("header class labels", spans), ("comment rows: lengths and first single-digit cell", rowshape),
                          ("comment rows: non-empty cells", fills),
                          ("period: explicit label / race / start-time rule", slot)):
        print("##", name)
        for key, count in counter.most_common(25):
            print(count, key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path, required=True)
    parser.add_argument("--normalized", type=Path, required=True)
    parser.add_argument("--overrides", type=Path, help="Administrator confirmations keyed by capture_id")
    parser.add_argument("--compare", nargs=3, type=Path, metavar=("S", "A12", "CHALLENGE"),
                        help="Confirmed annotation files to report agreement against")
    parser.add_argument("--diagnose", action="store_true", help="With --compare: print structure-only diagnostics")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    overrides = json.loads(args.overrides.read_text(encoding="utf-8")) if args.overrides else None
    notes, pending = annotate(args.raw_dir, args.normalized, overrides)
    args.out.mkdir(parents=True, exist_ok=True)
    for group, data in notes.items():
        (args.out / f"{group}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (args.out / "unconfirmed.json").write_text(json.dumps(pending, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {g: len(d) for g, d in notes.items()} | {"unconfirmed": len(pending)}
    if args.compare:
        reference = {g: json.loads(p.read_text(encoding="utf-8")) for g, p in zip(GROUPS, args.compare)}
        summary["agreement"] = compare(notes, reference)
        (args.out / "agreement.json").write_text(json.dumps(summary["agreement"], indent=2) + "\n", encoding="utf-8")
        if args.diagnose:
            diagnose(args.raw_dir, args.normalized, reference)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
