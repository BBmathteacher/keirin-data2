import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
from pathlib import Path

URL = "https://keirin.kdreams.jp/"

response = requests.get(URL, timeout=30)
response.raise_for_status()

Path("response.html").write_bytes(response.content)
soup = BeautifulSoup(response.content, "html.parser")

print("=== Ver.0.2 ===")
print("HTTP status:", response.status_code)
print("HTML bytes:", len(response.content))

seen = set()

print("\n=== LINK LIST ===")

for a in soup.find_all("a", href=True):
    url = urljoin(response.url, a["href"])
    parsed = urlparse(url)

    if parsed.hostname != "keirin.kdreams.jp":
        continue

    if url in seen:
        continue

    seen.add(url)

    text = a.get_text(" ", strip=True)
    print(f"{text} | {url}")

print("\n=== TOTAL ===")
print("Unique links:", len(seen))
