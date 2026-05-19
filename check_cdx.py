import requests, json

cdx = "https://web.archive.org/cdx/search/cdx"

# Check most recent snapshots of gazette pages
pages = [
    "stationeryprinting.tn.gov.in/gazette/gazette_list.php",
    "stationeryprinting.tn.gov.in/gazette/gazette_list2023.php",
    "stationeryprinting.tn.gov.in/gazette/gazette_list2024.php",
    "stationeryprinting.tn.gov.in/gazette/gazette_list2025.php",
    "stationeryprinting.tn.gov.in/extraordinary/extraord_list.php",
    "stationeryprinting.tn.gov.in/extraordinary/extraord_list2024.php",
    "stationeryprinting.tn.gov.in/extraordinary/extraord_list2025.php",
    "stationeryprinting.tn.gov.in/gazette/gazette_det.php",
    "stationeryprinting.tn.gov.in/gazette/gazette_det2023.php",
    "stationeryprinting.tn.gov.in/gazette/gazette_det2024.php",
]

for page in pages:
    params = {
        "url": page,
        "output": "json",
        "limit": "3",
        "fl": "timestamp,statuscode,original",
        "reverse": "true",
    }
    try:
        r = requests.get(cdx, params=params, timeout=15)
        data = json.loads(r.text)
        if len(data) > 1:
            print(f"\n{page}:")
            for row in data[1:]:
                print(f"  {row[0]} | {row[1]} | {row[2]}")
        else:
            print(f"\n{page}: NO SNAPSHOTS")
    except Exception as e:
        print(f"{page}: ERROR {e}")
