import argparse, concurrent.futures, csv, hashlib, json, os, pathlib, re, time, urllib.request, urllib.error

BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer/"
LEAGUES = {"EPL":"eng.1","Premier League":"eng.1","La Liga":"esp.1","Serie A":"ita.1","Bundesliga":"ger.1","Ligue 1":"fra.1"}

def fetch(url, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = path.with_suffix(".meta.json")
    if path.exists() and meta.exists():
        raw = path.read_bytes()
        m = json.loads(meta.read_text())
        if m["url"] == url and m["sha256"] == hashlib.sha256(raw).hexdigest():
            return json.loads(raw)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent":"PitchAudit research"}), timeout=30) as r:
                raw = r.read(16*1024*1024+1)
                if len(raw)>16*1024*1024: raise ValueError("response too large")
            data = json.loads(raw)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(raw)
            os.replace(tmp,path)
            meta.write_text(json.dumps({"url":url,"sha256":hashlib.sha256(raw).hexdigest(),"retrieved_utc":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime())}))
            return data
        except urllib.error.HTTPError as e:
            if e.code in (401,403,429): raise
            if attempt==2: raise
        except (OSError,ValueError):
            if attempt==2: raise
        time.sleep(2**attempt)
def collect(row, root):
    lg=LEAGUES.get(row["league"],row["league"])
    if lg not in LEAGUES.values(): raise ValueError("unsupported league")
    date=row["kickoff_utc"][:10].replace("-","")
    key=str(row["fixture_key"])
    if not re.fullmatch(r"[0-9]+",key): raise ValueError("invalid fixture key")
    folder=root/key
    board=fetch(BASE+lg+"/scoreboard?dates="+date,folder/"scoreboard.json")
    def match(c):
        sides={x["homeAway"]:x for x in c["competitors"]}
        return all(sides[s]["team"]["displayName"]==row[s] and str(sides[s]["score"])==str(row[s+"_score"]) for s in ("home","away"))
    kickoff=row["kickoff_utc"].replace(":00Z","Z") if len(row["kickoff_utc"])==20 else row["kickoff_utc"]
    events=[e for e in board["events"] if e["date"]==kickoff and match(e["competitions"][0])]
    if len(events)!=1: raise ValueError("fixture mismatch")
    event=events[0]["id"]
    if not re.fullmatch(r"[0-9]+",event): raise ValueError("invalid event id")
    data=fetch(BASE+lg+"/summary?event="+event,folder/"summary.json")
    c=data["header"]["competitions"][0]
    if c["date"]!=kickoff or not match(c) or len(data.get("rosters",[]))!=2: raise ValueError("summary mismatch")
    (folder/"verified.json").write_text(json.dumps({"fixture_key":key,"espn_event":event,"state":"raw_evidence_only","production_eligible":0}))
def main():
    p=argparse.ArgumentParser()
    p.add_argument("queue",type=pathlib.Path)
    p.add_argument("output",type=pathlib.Path)
    p.add_argument("--limit",type=int,default=20)
    a=p.parse_args()
    if not 1<=a.limit<=100: p.error("limit must be 1-100")
    a.output.mkdir(parents=True,exist_ok=True)
    with a.queue.open() as f: rows=list(csv.DictReader(f))
    pending=[r for r in rows if not (a.output/str(r["fixture_key"])/"verified.json").exists()][:a.limit]
    ok=0
    for row in pending:
        try:
            collect(row,a.output)
            ok+=1
        except urllib.error.HTTPError as e:
            if e.code in (401,403,429): break
        except (OSError,ValueError,KeyError,IndexError): pass
        time.sleep(1)
    print(json.dumps({"attempted_batch":len(pending),"verified":ok,"production_eligible":0}))
    if ok!=len(pending): raise SystemExit(1)
if __name__=="__main__": main()
