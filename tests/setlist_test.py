import pathlib, random, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import numpy as np
import safe_home
_SAFE = safe_home.use_temp_home("sl_setlist_")     # the library folder is a temp one, never yours
from cratedeck import db, setlist, energy
safe_home.verify(db)

con = db.connect(pathlib.Path(tempfile.mkdtemp()) / "t.db")
rng = random.Random(3)
keys = [f"{n}{l}" for n in range(1, 13) for l in "AB"]
ids = []
for i in range(40):
    cur = con.execute("insert into tracks(path,title,artist,key,bpm,energy,genre) values(?,?,?,?,?,?,?)",
                      (f"/x/{i}", f"t{i}", f"a{i % 9}", rng.choice(keys), rng.uniform(122, 134), rng.randint(2, 10), "House"))
    ids.append(cur.lastrowid)
con.commit()
r = setlist.reorganize(con, ids, "arc", False, False, seconds=1.5)
assert sorted(r["order"]) == sorted(ids), "same tracks, no loss or duplicates"
assert r["after"]["flow"] >= r["before"]["flow"] + 25, (r["before"], r["after"])
assert r["after"]["clash"] < r["before"]["clash"]
r2 = setlist.reorganize(con, ids, "build", True, True, seconds=1.5)
assert r2["order"][0] == ids[0] and r2["order"][-1] == ids[-1], "locks hold"
e = [t["energy"] for t in r2["tracks"]]; h = len(e) // 2
assert np.mean(e[h:]) > np.mean(e[:h]), "a steady build rises"
assert "error" in setlist.reorganize(con, ids[:3]), "too few tracks"
# energy: a hand-set rating survives a re-rate (needs analysis data, so only the band features are checked here)
t = np.linspace(0, 1, 150 * 120)
loud = np.clip(.4 + .5 * (np.sin(t * 20) > 0), 0, 1)
f = energy.band_features((loud, loud, loud * .8, loud * .6))
assert f and 0 <= f["sustain"] <= 1 and f["drums"] >= 0
print("setlist + energy tests OK")
