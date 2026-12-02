import requests
from bs4 import BeautifulSoup
from pathlib import Path
from urllib.parse import urljoin, urlparse
import re

BASE = "https://keirin.kdreams.jp"

print("=== Ver.0.4 ===")

# 開催一覧取得
response = requests.get(
    BASE + "/kaisai/",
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


import csv
import time
from datetime import datetime, timezone

rows = {}
errors = []
for card_url in sorted(cards):
    try:
        time.sleep(1)
        r = requests.get(card_url, timeout=30)
        r.raise_for_status()
        page = BeautifulSoup(r.content, "html.parser")
        found = set()
        for a in page.find_all("a", href=True):
            p = urlparse(urljoin(r.url, a["href"]))
            if p.hostname != "keirin.kdreams.jp":
                continue
            m = re.search(r"/racedetail/(\d+)/", p.path)
            if not m:
                continue
            url = BASE + p.path[:m.end()]
            found.add(url)
            rows[url] = {"race_url": url, "race_id": m.group(1), "card_url": card_url,
                         "collected_at": datetime.now(timezone.utc).isoformat()}
        print(card_url, "race links:", len(found))
        if not found:
            errors.append({"card_url": card_url, "error": "No race detail links"})
    except requests.RequestException as e:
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
if not cards or not rows or errors:
    raise RuntimeError("Incomplete discovery; inspect collection_errors.csv")
