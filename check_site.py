import socket, requests, urllib3
urllib3.disable_warnings()

try:
    ip = socket.getaddrinfo('www.stationeryprinting.tn.gov.in', 80)
    print(f'Resolves to: {ip[0][4]}')
except Exception as e:
    print(f'DNS error: {e}')

for scheme in ['http', 'https']:
    try:
        url = f'{scheme}://www.stationeryprinting.tn.gov.in/gazette/gazette_list.php'
        r = requests.get(url, timeout=15, verify=False)
        print(f'{scheme.upper()} Status: {r.status_code}')
        print(f'Content length: {len(r.content)}')
        print(r.text[:500])
    except Exception as e:
        print(f'{scheme.upper()} Error: {e}')
