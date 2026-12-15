import json, urllib.request, re
def get(url):
    with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"PitchAudit-research"}),timeout=30) as r:
        return r.read(4000000)
def main():
    release=json.loads(get("https://api.github.com/repos/fm-devlab/11footy-dataset/releases/latest"))
    assets=release["assets"]
    schema=get("https://raw.githubusercontent.com/fm-devlab/11footy-dataset/main/schema.sql").decode()
    tables=["matches","shots","match_players","player_absences","player_match_statistics","player_merges"]
    coverage={t:bool(re.search(r'CREATE\s+TABLE\s+(?:IF NOT EXISTS\s+)?["\x60\[]?'+t+r'\b',schema,re.I)) for t in tables}
    print(json.dumps({"tag":release["tag_name"],"published":release["published_at"],"assets":[{"name":a["name"],"size":a["size"]} for a in assets],"schema_tables":coverage,"production_eligible":0}))
    assert all(coverage.values())
    assert any(a["name"]=="SHA256SUMS" for a in assets)
if __name__=="__main__": main()
