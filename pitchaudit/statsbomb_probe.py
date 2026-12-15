import json, hashlib, urllib.request
BASE="https://raw.githubusercontent.com/hudl/open-data/master/data/"
def get(path):
    with urllib.request.urlopen(BASE+path,timeout=40) as r:
        raw=r.read(32*1024*1024+1)
    if len(raw)>32*1024*1024: raise ValueError("oversized response")
    return json.loads(raw),hashlib.sha256(raw).hexdigest()
def main():
    comps,_=get("competitions.json")
    target=[c for c in comps if c["competition_name"] in ("1. Bundesliga","Premier League","La Liga","Serie A","Ligue 1") and c["season_name"] in ("2023/2024","2024/2025","2025/2026")]
    for c in target:
        matches,_=get(f'matches/{c["competition_id"]}/{c["season_id"]}.json')
        print(json.dumps({"competition":c["competition_name"],"season":c["season_name"],"matches":len(matches)}))
    matches,_=get("matches/9/281.json")
    mid=matches[0]["match_id"]
    events,eh=get(f"events/{mid}.json")
    lineups,lh=get(f"lineups/{mid}.json")
    players={p["player_id"] for t in lineups for p in t["lineup"]}
    shots=[e for e in events if e["type"]["name"]=="Shot"]
    assert players and shots and all("statsbomb_xg" in e["shot"] for e in shots)
    print(json.dumps({"match_id":mid,"events":len(events),"lineup_players":len(players),"shots":len(shots),"event_sha256":eh,"lineup_sha256":lh,"production_eligible":0}))
if __name__=="__main__": main()
