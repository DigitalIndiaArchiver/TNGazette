import requests

# Check the Wayback Machine CDX API for available snapshots
url = "https://web.archive.org/cdx/search/cdx"
params = {
    "url": "stationeryprinting.tn.gov.in/gazette/gazette_list.php",
    "output": "json",
    "limit": "5",
    "fl": "timestamp,statuscode,original"
}
try:
    r = requests.get(url, params=params, timeout=15)
    print("CDX response:")
    print(r.text)
except Exception as e:
    print(f"CDX Error: {e}")

# Also check if the current year page exists on Wayback
print("\n--- Trying Wayback cached page ---")
wb_url = "https://web.archive.org/web/2024/http://www.stationeryprinting.tn.gov.in/gazette/gazette_list.php"
try:
    r = requests.get(wb_url, timeout=15, allow_redirects=True)
    print(f"Status: {r.status_code}, Length: {len(r.content)}, URL: {r.url}")
    if r.status_code == 200 and len(r.content) > 100:
        print(r.text[:1500])
except Exception as e:
    print(f"Wayback Error: {e}")
