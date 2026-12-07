import csv
import time
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import os
import json
import requests
from bs4 import BeautifulSoup
from pathlib import Path
from urllib.parse import urljoin, urlparse
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from daily_ops.periods import SLOTS, classify, explicit, in_slot  # noqa: E402

BASE = "https://keirin.kdreams.jp"
target = datetime.strptime(os.environ.get('TARGET_DATE', datetime.now(ZoneInfo('Asia/Tokyo')).strftime('%Y-%m-%d')), '%Y-%m-%d').date()
# Time slot (approved 2026-12-07): "day" at 07:30 JST, "night" (ナイター・ミッドナイト) at 12:00 JST, "" = all.
SLOT = os.environ.get("KR_SLOT", "")
if SLOT not in SLOTS:
    raise ValueError("KR_SLOT must be empty, day or night")
list_path = target.strftime("/kaisai/%Y/%m/%d/") if os.environ.get("HISTORICAL_LIST") == "1" else "/kaisai/"

print("=== Ver.0.5-alpha2 ===")

# 開催一覧取得
response = requests.get(
    BASE + list_path,
    timeout=30
)
response.raise_for_status()

Path("response.html").write_bytes(response.content)
soup = BeautifulSoup(response.content, "html.parser")

print("HTTP status:", response.status_code)
print("HTML bytes:", len(response.content))

# 出走表リンク抽出
cards = {}

for a in soup.find_all("a", href=True):
    url = urljoin(response.url, a["href"])
    parsed = urlparse(url)

    if parsed.hostname != "keirin.kdreams.jp":
        continue

    if re.search(r"/racecard/\d{14}/", parsed.path):
        clean_url = BASE + parsed.path
        cards[clean_url] = a.get_text(" ", strip=True)

print("\n=== RACE CARDS ===")

for url, text in cards.items():
    print(text, "|", url)

print("Total cards:", len(cards))


print('Target date:', target)
cards = {u:t for u,t in cards.items() if (datetime.strptime(re.search(r'/racecard/(\d{14})/',u).group(1)[2:10], '%Y%m%d').date() + timedelta(days=int(re.search(r'/racecard/(\d{14})/',u).group(1)[10:12])-1)) == target}

rows = {}
errors = []
for card_url in sorted(cards):
    try:
        time.sleep(1)
        r = requests.get(card_url, timeout=30)
        r.raise_for_status()
        card_dir = Path("card_raw")
        card_dir.mkdir(exist_ok=True)
        card_id = re.search(r"/racecard/(\d{14})/", card_url).group(1)
        (card_dir / (card_id + ".html")).write_bytes(r.content)
        page = BeautifulSoup(r.content, "html.parser")
        found = set()
        for a in page.find_all("a", href=True):
            p = urlparse(urljoin(r.url, a["href"]))
            if p.hostname != "keirin.kdreams.jp":
                continue
            m = re.search(r"/racedetail/(\d+)/", p.path)
            if not m:
                continue
            rid = m.group(1)
            print("Candidate:", p.path, "ID length:", len(rid))
            if not rid.startswith(card_id[:12]):
                continue
            suffix = rid[12:]
            if not suffix or not 1 <= int(suffix) <= 12:
                continue
            url = BASE + p.path[:m.end()]
            found.add(url)
            rows[url] = {"race_url": url, "race_id": m.group(1), "card_url": card_url,
                         "collected_at": datetime.now(timezone.utc).isoformat()}
        print(card_url, "race links:", len(found))
        if not found:
            errors.append({"card_url": card_url, "error": "No race detail links"})
    except (requests.RequestException, OSError, ValueError, AttributeError) as e:
        errors.append({"card_url": card_url, "error": str(e)})
for filename, fields, records in [
    ("race_urls.csv", ["race_url","race_id","card_url","collected_at"], rows.values()),
    ("collection_errors.csv", ["card_url","error"], errors)
]:
    with open(filename, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)
print("Unique race URLs:", len(rows), "Errors:", len(errors))
# Partial discovery errors are recorded in collection_errors.csv; collection continues for the rest.
if not cards or not rows:
    raise RuntimeError("No races discovered; inspect collection_errors.csv")

out = Path("detail_raw")
out.mkdir(exist_ok=True)
manifest = []
venues = {}  # card_url -> {"period": ..., "collected": bool}
for row in sorted(rows.values(), key=lambda r: (r["card_url"], int(r["race_id"][12:]))):
    venue = venues.get(row["card_url"])
    if venue is not None and not venue["collected"]:
        continue  # outside this time slot: collected by the other scheduled run
    try:
        time.sleep(1)
        res = requests.get(row["race_url"], timeout=30)
        res.raise_for_status()
        page = BeautifulSoup(res.content, "html.parser")
        rid = row["race_id"]
        if venue is None:
            # The first race of each venue decides its time slot.
            start = page.select_one(".racecard_header .time dt.start + dd")
            period = explicit(page) or (classify(start.get_text(strip=True)) if start else None)
            venue = venues[row["card_url"]] = {"period": period, "collected": in_slot(period, SLOT)}
            if not venue["collected"]:
                print(row["card_url"], "outside slot", SLOT, "period", period)
                continue
        (out / (rid + ".html")).write_bytes(res.content)
        tables = [[[cell.get_text(" ", strip=True) for cell in tr.find_all(["th","td"])] for tr in table.find_all("tr")] for table in page.find_all("table")]
        (out / (rid + ".json")).write_text(json.dumps(tables, ensure_ascii=False), encoding="utf-8")
        manifest.append({"race_id":rid,"source":res.url,"fetched_at":datetime.now(timezone.utc).isoformat(),"tables":len(tables),"status":"raw_only_unverified","period":venue["period"]})
        print(rid, "tables:", len(tables))
    except (requests.RequestException, OSError, ValueError, AttributeError) as e:
        manifest.append({"race_id":row["race_id"],"source":row["race_url"],"status":"error","error":str(e)})
    # Save after every race so an interrupted run keeps everything collected so far.
    tmp = out / "manifest.json.tmp"
    tmp.write_text(json.dumps(manifest, ensure_ascii=False,indent=2),encoding="utf-8")
    tmp.replace(out / "manifest.json")
(out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False,indent=2),encoding="utf-8")
failed = [x for x in manifest if x["status"]=="error" or not x.get("tables")]
skipped = [v for v in venues.values() if not v["collected"]]
status = {"target_date": str(target), "slot": SLOT or "all", "cards": len(cards), "races": len(rows),
          "venues_outside_slot": len(skipped),
          "venue_periods": {url.rstrip("/").rsplit("/", 1)[-1]: v["period"] for url, v in venues.items()},
          "card_errors": len(errors),
          "detail_saved": len(manifest) - len(failed), "detail_failed": len(failed),
          "result": "ok" if not errors and not failed else ("failed" if manifest and len(failed) == len(manifest) else "partial")}
Path("collection_status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
print("Collection status:", status)
if status["result"] == "failed":
    raise RuntimeError("Detail collection failed for every race")
