"""Dragging songs/playlists onto a drive: everything already there stays, songs on the drive are referenced in place (not copied),
songs from elsewhere are copied, a second drop keeps the first, and dropping the same songs again changes nothing."""
import os, pathlib, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
os.environ["CRATEDECK_HOME"] = tempfile.mkdtemp()
import autocue_test as T
from cratedeck import analyze, anlz, db, newtracks, usbadd

tmp = pathlib.Path(tempfile.mkdtemp()); stick = tmp / "stick"; (stick / "Music").mkdir(parents=True); mac = tmp / "mac"; mac.mkdir()
con = db.connect()
def add(path, title):
    x, _ = T.make(126, .2, [("intro", 4), ("groove", 4)], 1); T.wav(path, x)
    con.execute("insert into tracks(path,title,artist,size,missing,bpm,key,duration) values(?,?,?,?,0,126,'8A',60)", (str(path), title, "A", path.stat().st_size))
    return con.execute("select last_insert_rowid()").fetchone()[0]
a = add(stick / "Music" / "a.wav", "on the stick"); b = add(mac / "b.wav", "mac b"); c = add(mac / "c.wav", "mac c"); d = add(mac / "d.wav", "mac d")
con.commit()
for tid in (a, b, c, d):
    analyze.analyze_and_store(con, tid, db.HOME)           # analysis (waveform, grid) so there is something to recolor
pl = con.execute("insert into playlists(parent_id,name,is_folder,seq) values(0,'Drop me',0,1)").lastrowid
for i, t in enumerate((c, d)):
    con.execute("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", (pl, t, i))
con.commit()
S = str(stick)
p = usbadd.plan(con, S, [a, b], [])
assert p["to_add"] == 2 and p["already"] == 0 and not p["blockers"], p
assert p["need_bytes"] == (mac / "b.wav").stat().st_size, "only the file that must be copied counts"
r = usbadd.add(con, S, [a, b], [])
assert r["copied"] == 1 and r["skipped"] == 1 and r["verify"]["ok"], r
assert (stick / "Music" / "a.wav").exists() and not any(f.name == "a.wav" for f in (stick / "Contents").rglob("*") if (stick / "Contents").exists()), "no duplicate of a file already on the drive"
r2 = usbadd.add(con, S, [], [pl])                              # a playlist: its songs join, the earlier ones stay
st = newtracks.stick_state(con, S)
assert st["stick_tracks"] == 4 and r2["kept"] == 2 and r2["new_tracks"] == 2 and r2["verify"]["ok"], (st["stick_tracks"], r2)
assert "Drop me" in [x["name"] for x in st["playlists"]]
p3 = usbadd.plan(con, S, [a, b, c], [])
assert p3["to_add"] == 0 and p3["already"] == 3, p3          # nothing new: dropping again changes nothing
# recolor every song already on the drive: test pattern -> all green; "Rekordbox original" (empty) -> exactly as before
import numpy as np
def colors():
    out = {}
    for f in sorted(stick.rglob("ANLZ0000.EXT")):
        if f.name.startswith("._"):
            continue
        data = f.read_bytes()
        for tg, o, h, tt in anlz.iter_chunks(data):
            if tg == b"PWV5":
                out[str(f.relative_to(stick))] = np.frombuffer(data[o + h:o + tt], ">u2") & 0xFF80
    return out
before = colors()
usbadd.add(con, S, [], [], colorway="testgreen")
green = colors()
assert before.keys() == green.keys() and len(before) == 4
for k, v in green.items():
    assert (((v >> 13) & 7) == 0).all() and (((v >> 7) & 7) == 0).all(), "every column is pure green"
usbadd.add(con, S, [], [], colorway=None)
back = colors()
assert all((back[k] == before[k]).all() for k in before), "the original colours come back exactly"
assert newtracks.stick_state(con, S)["stick_tracks"] == 4, "nothing was added or lost"
print("usb drag-and-drop add test OK")
