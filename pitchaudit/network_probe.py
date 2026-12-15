import json
import urllib.request
import hashlib

URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/esp.1/scoreboard?dates=20250330"

def main():
    request = urllib.request.Request(URL, headers={"User-Agent": "PitchAudit research connectivity test"})
    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read(8 * 1024 * 1024)
        status = response.status
    data = json.loads(raw)
    events = data.get("events")
    if status != 200 or not isinstance(events, list) or not events:
        raise RuntimeError("Invalid scoreboard response")
    print(json.dumps({"status": status, "events": len(events), "sha256": hashlib.sha256(raw).hexdigest()}))

if __name__ == "__main__":
    main()
