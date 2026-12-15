from statsbomb_probe import get
from collections import Counter, defaultdict
import json, math

N=96
def cell(p):
    if not p or len(p)<2 or not (0<=p[0]<=120 and 0<=p[1]<=80): return None
    return min(7,int(p[1]/10))*12+min(11,int(p[0]/10))
def actions(events):
    for e in events:
        if e.get("period",0)>2 or not e.get("player"): continue
        t=e["type"]["name"]; a=cell(e.get("location"))
        if a is None: continue
        if t=="Shot":
            s=e["shot"]
            if s.get("type",{}).get("name")!="Open Play": continue
            yield e,a,None,"shot",float(s["statsbomb_xg"])
        elif t in ("Pass","Carry") and e.get("play_pattern",{}).get("name") in ("Regular Play","From Counter"):
            d=e[t.lower()]
            b=cell(d.get("end_location"))
            if b is not None:
                yield e,a,b,"failed" if t=="Pass" and d.get("outcome") else "move",0.
def fit(rows):
    counts=Counter(); rewards=Counter(); transitions=Counter()
    for _,a,b,t,x in rows:
        counts[a]+=1
        if t=="shot": rewards[a]+=x
        if t=="move": transitions[a,b]+=1
    v=[0.]*N
    for _ in range(100):
        w=[rewards[i]/(counts[i]+10) for i in range(N)]
        for (a,b),n in transitions.items(): w[a]+=n*v[b]/(counts[a]+10)
        if max(abs(a-b) for a,b in zip(v,w))<1e-9: return w
        v=w
    return v
def main():
    matches,_=get("matches/9/281.json")
    matches=sorted(matches,key=lambda m:(m["match_date"],m["kick_off"],m["match_id"]))
    split=matches[23]["match_date"]
    train=[]; test=[]; manifest=[]
    for m in matches:
        mid=m["match_id"]; ev,h=get(f"events/{mid}.json")
        rows=list(actions(ev))
        (train if m["match_date"]<split else test).extend(rows)
        manifest.append({"match":mid,"date":m["match_date"],"sha256":h,"events":len(ev),"actions":len(rows)})
    assert train and test
    v=fit(train)
    players=defaultdict(Counter)
    for e,a,b,t,x in test:
        p=players[e["player"]["id"]]
        p[t]+=1
        if t=="move": p["net_xt"]+=v[b]-v[a]
        elif t=="failed": p["net_xt"]-=v[a]
        else: p["npxg_open_play"]+=x
    assert all(math.isfinite(x) and 0<=x<=1 for x in v)
    print(json.dumps({"matches":len(matches),"train_matches":sum(m["date"]<split for m in manifest),"test_matches":sum(m["date"]>=split for m in manifest),"split_date":split,"events":sum(m["events"] for m in manifest),"train_actions":len(train),"test_actions":len(test),"test_players":len(players),"grid_min":min(v),"grid_max":max(v),"production_eligible":0}))
    print(json.dumps({"source_manifest":manifest}))
if __name__=="__main__": main()
