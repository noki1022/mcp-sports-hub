import hashlib,json,lzma,sqlite3,shutil,tempfile,pathlib,urllib.request
from footy_release_probe import get
def main():
    r=json.loads(get("https://api.github.com/repos/fm-devlab/11footy-dataset/releases/latest"))
    assets={a["name"]:a for a in r["assets"]}
    sums={line.split()[1].lstrip("*"):line.split()[0] for line in get(assets["SHA256SUMS"]["browser_download_url"]).decode().splitlines() if len(line.split())==2}
    name="england.premier-league.db.xz"
    a=assets[name]
    with tempfile.TemporaryDirectory() as tmp:
        p=pathlib.Path(tmp)/name
        h=hashlib.sha256()
        with urllib.request.urlopen(a["browser_download_url"],timeout=90) as src,p.open("wb") as out:
            size=0
            while chunk:=src.read(1024*1024):
                size+=len(chunk)
                if size>a["size"]: raise ValueError("size mismatch")
                h.update(chunk);out.write(chunk)
        assert size==a["size"] and h.hexdigest()==sums[name]
        db=p.with_suffix("")
        with lzma.open(p) as src,db.open("wb") as out:
            size=0
            while chunk:=src.read(1024*1024):
                size+=len(chunk)
                if size>2*1024**3: raise ValueError("expanded size limit")
                out.write(chunk)
        with sqlite3.connect(db.as_uri()+"?mode=ro",uri=True) as c:
            assert c.execute("pragma quick_check").fetchone()[0]=="ok"
            tables=["matches","shots","match_players","player_absences","player_match_statistics","player_merges"]
            counts={t:c.execute("select count(*) from "+t).fetchone()[0] for t in tables}
            columns={t:[x[1] for x in c.execute("pragma table_info("+t+")")] for t in tables}
            print(json.dumps({"release":r["tag_name"],"sha256":h.hexdigest(),"rows":counts,"columns":columns,"production_eligible":0}))
if __name__=="__main__": main()
