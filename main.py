import requests
from bs4 import BeautifulSoup

url = 'https://keirin.kdreams.jp/'
response = requests.get(url, timeout=30)
print('HTTP status:', response.status_code)
response.raise_for_status()
soup = BeautifulSoup(response.content, 'html.parser')
print('URL:', response.url)
print('Title:', soup.title.get_text(strip=True) if soup.title else 'Not found')
print('HTML bytes:', len(response.content))
with open('response.html', 'wb') as f:
    f.write(response.content)
