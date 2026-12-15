import argparse,hashlib,json,lzma,sqlite3,tempfile,pathlib,urllib.request,re,os
from footy_release_probe import get
PARTS=("england.premier-league","spain.la-liga","italy.serie-a","germany.bundesliga","france.ligue-1","european-cups.champions-league","european-cups.europa-league","european-cups.conference-league","players")
CORE=("matches","shots","match_players","player_absences","player_match_statistics")
def ingest(root,release,part,assets,sums):
    name=part+".db.xz"
    a=assets[name]
    p=root/name; db=p.with_suffix("")
    h=hashlib.sha256()
    tmp=p.with_suffix(".partial")
    with urllib.request.urlopen(a["browser_download_url"],timeout=90) as src,tmp.open("wb") as out:
        size=0
        while chunk:=src.read(1024*1024):
            size+=len(chunk)
            if size>a["size"]: raise ValueError("size mismatch")
            h.update(chunk);out.write(chunk)
    if size!=a["size"] or h.hexdigest()!=sums[name]: raise ValueError("checksum mismatch")
    os.replace(tmp,p)
    tmp=db.with_suffix(".partial")
    with lzma.open(p) as src,tmp.open("wb") as out:
        size=0
        while chunk:=src.read(1024*1024):
            size+=len(chunk)
            if size>2*1024**3: raise ValueError("expanded size limit")
            out.write(chunk)
    with sqlite3.connect(tmp.as_uri()+"?mode=ro",uri=True) as c:
        if c.execute("pragma quick_check").fetchone()[0]!="ok": raise ValueError("SQLite integrity failed")
        tables={r[0] for r in c.execute("select name from sqlite_master where type='table'")}
        required=("players","player_merges") if part=="players" else CORE[:3]+("player_match_statistics",)
        missing=set(required)-tables
        if missing: raise ValueError("missing tables "+str(sorted(missing)))
        counts={t:c.execute("select count(*) from "+t).fetchone()[0] for t in (*CORE,"players","player_merges") if t in tables}
        result={"release":release,"part":part,"sha256":h.hexdigest(),"rows":counts,"missing_optional":[t for t in (*CORE,"player_merges") if t not in tables],"production_eligible":0}
        if part!="players":
            result["latest_completed_kickoff"]=c.execute("select max(kickoff_utc) from matches where status='played' and home_goals is not null and away_goals is not null").fetchone()[0]
            result["latest_absence_record"]=c.execute("select max(recorded_at) from player_absences").fetchone()[0] if "player_absences" in tables else None
            result["season_coverage"]=c.execute("""select s.season,count(*),sum(case when x.match_id is not null then 1 else 0 end),sum(case when p.match_id is not null then 1 else 0 end)
                from matches m join seasons s on s.season_id=m.season_id
                left join (select distinct match_id from shots where xg is not null) x on x.match_id=m.match_id
                left join (select distinct match_id from match_players) p on p.match_id=m.match_id
                where m.status='played' and m.home_goals is not null and m.away_goals is not null and s.season>=2023
                group by s.season order by s.season""").fetchall()
            result["season_coverage_columns"]=["season","completed","any_shot_xg","any_lineup"]
    os.replace(tmp,db)
    p.unlink()
    print(json.dumps(result),flush=True)
    return result
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=pathlib.Path)
    parser.add_argument("--parts",nargs="+",choices=PARTS,default=list(PARTS))
    args=parser.parse_args()
    r=json.loads(get("https://api.github.com/repos/fm-devlab/11footy-dataset/releases/latest"))
    tag=r["tag_name"]
    if not re.fullmatch(r"[A-Za-z0-9._-]+",tag) or tag in (".",".."): raise ValueError("invalid release tag")
    assets={a["name"]:a for a in r["assets"]}
    sums={line.split()[1].lstrip("*"):line.split()[0] for line in get(assets["SHA256SUMS"]["browser_download_url"]).decode().splitlines() if len(line.split())==2}
    def run(root):
        root.mkdir(parents=True,exist_ok=True)
        results=[]
        for part in args.parts:
            results.append(ingest(root,tag,part,assets,sums))
        (root/"manifest.json").write_text(json.dumps({"release":tag,"parts":results,"production_eligible":0},indent=2))
    if args.output: run(args.output.resolve()/tag)
    else:
        with tempfile.TemporaryDirectory() as tmp: run(pathlib.Path(tmp))
if __name__=="__main__": main()
