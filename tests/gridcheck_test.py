"""Grid check: detects a grid that sits off the beat or at the wrong tempo, fix repairs it (keeping the originals), undo restores them."""
import os, pathlib, struct, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
os.environ["CRATEDECK_HOME"] = tempfile.mkdtemp()
import autocue_test as T
from cratedeck import analyze, anlz, db, gridcheck

tmp = pathlib.Path(tempfile.mkdtemp()); con = db.connect()
x, _ = T.make(126, .25, [("intro", 8), ("groove", 24)], 3); p = tmp / "t.wav"; T.wav(p, x)
con.execute("insert into tracks(path,title,artist,size,missing,bpm,key,duration) values(?,?,?,?,0,126,'8A',90)", (str(p), "t", "a", p.stat().st_size))
tid = con.execute("select last_insert_rowid()").fetchone()[0]; con.commit()
analyze.analyze_and_store(con, tid, db.HOME)
d = pathlib.Path(con.execute("select anlz from tracks where id=?", (tid,)).fetchone()[0])
good = gridcheck.check_file(str(p), str(d)); assert good["status"] == "ok", good

def rewrite(offset_ms=0, scale=1.0, bpm_mult=1.0):
    dat = d / "ANLZ0000.DAT"; header, chunks = anlz.split(dat.read_bytes()); g = anlz.beat_grid(dat.read_bytes())
    ticks = b"".join(struct.pack(">HHI", b, int(round(bpm * 100 * bpm_mult)), int(round(t * scale + offset_ms))) for b, bpm, t in g)
    pq = analyze._tag(b"PQTZ", struct.pack(">III", 0, 0x80000, len(g)), ticks)
    dat.write_bytes(anlz.build(header, [pq if tag == b"PQTZ" else raw for tag, raw in chunks]))
orig_dat = (d / "ANLZ0000.DAT").read_bytes()
rewrite(offset_ms=70)                                                   # the whole grid sits 70 ms late
bad = gridcheck.check_file(str(p), str(d)); assert bad["status"] == "problem" and "off-beat" in bad["problems"], bad
assert 55 < bad["offset_ms"] + 0 or bad["offset_ms"] < -55, bad
(d / "ANLZ0000.DAT").write_bytes(orig_dat)
rewrite(bpm_mult=2.0)                                                   # the grid says double the tempo
bad2 = gridcheck.check_file(str(p), str(d)); assert bad2["status"] == "problem" and any(x in bad2["problems"] for x in ("double-time", "wrong tempo")), bad2
r = gridcheck.fix(con, tid)
assert (d / "ANLZ0000.DAT.orig").exists()
fixed = gridcheck.check_file(str(p), str(d)); assert fixed["status"] == "ok", fixed
gridcheck.revert(con, tid)
assert not (d / "ANLZ0000.DAT.orig").exists()
back = gridcheck.check_file(str(p), str(d)); assert back["status"] == "problem", "undo returned the faulty grid we had before the fix"
print("grid check test OK")
