import tempfile, pathlib, json, hashlib
from collector import collect, fetch, BASE

def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=pathlib.Path(tmp)
        board=fetch(BASE+"esp.1/scoreboard?dates=20250330",root/"probe.json")
        event=next(e for e in board["events"] if e["competitions"][0]["status"]["type"]["completed"])
        c=event["competitions"][0]
        sides={x["homeAway"]:x for x in c["competitors"]}
        row={"fixture_key":"1","league":"La Liga","kickoff_utc":event["date"]}
        for s in ("home","away"):
            row[s]=sides[s]["team"]["displayName"]
            row[s+"_score"]=sides[s]["score"]
        collect(row,root)
        for name in ("scoreboard","summary"):
            raw=root/"1"/(name+".json")
            meta=json.loads((root/"1"/(name+".meta.json")).read_text())
            assert hashlib.sha256(raw.read_bytes()).hexdigest()==meta["sha256"]
        marker=json.loads((root/"1"/"verified.json").read_text())
        assert marker["production_eligible"]==0
        print("COLLECTOR_SMOKE_OK: fixture, roster, raw archive, SHA256")
if __name__=="__main__": main()
