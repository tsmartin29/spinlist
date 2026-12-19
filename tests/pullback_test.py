"""Sync back from a drive: a cue changed on the drive, a higher play count and a new rating come back into the library, only what is chosen."""
import os, pathlib, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
os.environ["CRATEDECK_HOME"] = tempfile.mkdtemp()
import autocue_test as T
from cratedeck import analyze, anlz, db, pullback, usbadd

tmp = pathlib.Path(tempfile.mkdtemp()); stick = tmp / "stick"; (stick / "Music").mkdir(parents=True)
con = db.connect()
ids = []
for i in range(3):
    x, _ = T.make(126, .2, [("intro", 4), ("groove", 4)], i); p = stick / "Music" / f"t{i}.wav"; T.wav(p, x)
    con.execute("insert into tracks(path,title,artist,size,missing,bpm,key,duration,play_count,rating) values(?,?,?,?,0,126,'8A',60,5,0)", (str(p), f"track {i}", "A", p.stat().st_size))
    ids.append(con.execute("select last_insert_rowid()").fetchone()[0])
con.commit()
for t in ids:
    analyze.analyze_and_store(con, t, db.HOME)
    con.execute("delete from cues where track_id=?", (t,))
    con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)", (t, "hot", 1, 1000, -1, 0xFF0000, "mine"))
con.commit()
S = str(stick)
usbadd.add(con, S, ids, [])
r0 = pullback.scan(con, S)
assert not r0["cues"] and not r0["plays"] and not r0["ratings"], r0               # right after an export, nothing differs
# "the player" moves a cue, adds a memory cue, and the library falls behind on play counts
tid = ids[0]
ext = next(f for f in stick.rglob("ANLZ0000.EXT") if not f.name.startswith("._") and f.stat().st_mtime > 0)
for f in stick.rglob("ANLZ0000.EXT"):
    if f.name.startswith("._"):
        continue
    header, chunks = anlz.split(f.read_bytes()); new = []; seen = 0
    for tag, raw in chunks:
        if tag == b"PCO2":
            raw = anlz.build_pco2("hot", [dict(kind="hot", num=1, start_ms=2500, end_ms=-1, color=0xFF0000, comment="moved")]) if seen == 0 else anlz.build_pco2("memory", [dict(kind="memory", num=0, start_ms=9000, end_ms=-1, color=-1, comment="")])
            seen += 1
        new.append(raw)
    f.write_bytes(anlz.build(header, new))
con.execute("update tracks set play_count=2 where id=?", (tid,)); con.commit()
r = pullback.scan(con, S)
assert len(r["cues"]) == 3 and len(r["plays"]) == 1 and r["plays"][0]["drive"] == 5, r
n = pullback.apply(con, S, play_ids=[tid], cue_ids=[tid])                                 # take only the first song's cue change and the play count
assert n["cues"] == 1 and n["plays"] == 1
got = sorted((k, s) for k, s in con.execute("select kind,start_ms from cues where track_id=?", (tid,)))
assert got == [("hot", 2500), ("memory", 9000)], got
assert con.execute("select play_count from tracks where id=?", (tid,)).fetchone()[0] == 5
other = con.execute("select start_ms from cues where track_id=?", (ids[1],)).fetchall()
assert [x[0] for x in other] == [1000], "songs that were not chosen are untouched"
r2 = pullback.scan(con, S)
assert len(r2["cues"]) == 2 and not r2["plays"], r2
print("pull-back test OK")
