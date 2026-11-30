import requests
from bs4 import BeautifulSoup
from pathlib import Path
from urllib.parse import urljoin, urlparse
import re

BASE = "https://keirin.kdreams.jp"

print("=== Ver.0.3 ===")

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

# 熊本出走表の取得テスト
test_url = next(
    (url for url in cards if "/kumamoto/" in url),
    None
)

if not test_url:
    test_url = next(iter(cards), None)

if not test_url:
    raise RuntimeError("No race cards found")

r = requests.get(test_url, timeout=30)
r.raise_for_status()

race = BeautifulSoup(r.content, "html.parser")

print("\n=== RACE CARD TEST ===")
print("URL:", test_url)
print("HTTP status:", r.status_code)
print("HTML bytes:", len(r.content))

print("\n=== RACE LINKS ===")

seen = set()

for a in race.find_all("a", href=True):
    url = urljoin(r.url, a["href"])
    parsed = urlparse(url)

    if parsed.hostname != "keirin.kdreams.jp":
        continue

    if "/racedetail/" in parsed.path:
        clean_url = BASE + parsed.path

        if clean_url not in seen:
            seen.add(clean_url)
            print(a.get_text(" ", strip=True), "|", clean_url)

print("\n=== TABLES ===")

for i, table in enumerate(race.find_all("table")):
    print("TABLE", i + 1)
    print(table.get_text(" ", strip=True)[:3000])

print("\n=== PAGE TEXT ===")
print(race.get_text("\n", strip=True)[:15000])

print("\n=== FINISHED ===")
