"""CDJ colourways must change only the colour bits of the PWV5 waveform: every other chunk, the PWV5 header, the heights and the
entry count stay byte-for-byte what the analysis produced."""
import os, pathlib, random, shutil, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import numpy as np
import safe_home
TMP = safe_home.use_temp_home("sl_cdjcolor_")             # before cratedeck is imported: the real library is never opened directly
from cratedeck import anlz, cdjwave, db, exporter
safe_home.verify(db)

LIB = safe_home.copy_real_library(TMP)                      # SQLite's read-only backup of your library
if LIB is None:
    print("no library: skipped"); shutil.rmtree(TMP, ignore_errors=True); sys.exit(0)
con = db.connect(LIB)
rows = [dict(r) for r in con.execute("select id, anlz from tracks where anlz is not null and missing=0")]
random.seed(11); random.shuffle(rows)
safe_home.copy_analysis(con, [r["id"] for r in rows[:40]], TMP / "anlz")    # copies of just the analysis folders used below
for r in rows[:40]:
    r["anlz"] = con.execute("select anlz from tracks where id=?", (r["id"],)).fetchone()[0]
keys = ["ember", "neon", "ocean", "spectrum", "mono"]
n = changed = 0
for r in rows[:40]:
    item = dict(track_id=r["id"], anlz_src=r["anlz"], dev_path="/Contents/A/B/x.wav")
    base = exporter.make_anlz_files(con, item)
    for key in keys[:3]:
        col = exporter.make_anlz_files(con, item, key)
        assert set(base) == set(col)
        for ext in base:
            a = {t: base[ext][o:o + tt] for t, o, h, tt in anlz.iter_chunks(base[ext])}
            b = {t: col[ext][o:o + tt] for t, o, h, tt in anlz.iter_chunks(col[ext])}
            assert list(a) == list(b), "same chunks in the same order"
            for tag in a:
                if tag == b"PWV5":
                    continue
                assert a[tag] == b[tag], (r["id"], ext, tag)
            if b"PWV5" in a:
                x, y = a[b"PWV5"], b[b"PWV5"]
                assert len(x) == len(y) and x[:24] == y[:24], "PWV5 header and length unchanged"
                vx, vy = np.frombuffer(x[24:], ">u2"), np.frombuffer(y[24:], ">u2")
                assert ((vx >> 2) & 31 == (vy >> 2) & 31).all(), "heights unchanged"
                assert (vx & 3 == vy & 3).all()
                n += 1; changed += int((((vx >> 7) & 511) != ((vy >> 7) & 511)).mean() > .3)
assert changed >= n * .9, (changed, n)
# the test pattern must be pure green, and "remove 3-band data" must leave no 2EX behind
r = rows[0]; item = dict(track_id=r["id"], anlz_src=r["anlz"], dev_path="/Contents/A/B/x.wav")
g = exporter.make_anlz_files(con, item, "testgreen")
v = np.frombuffer([g["EXT"][o + h:o + tt] for tg, o, h, tt in anlz.iter_chunks(g["EXT"]) if tg == b"PWV5"][0], ">u2")
assert (((v >> 13) & 7) == 0).all() and (((v >> 7) & 7) == 0).all() and (((v >> 10) & 7) >= 3).all(), "all green"
if (pathlib.Path(r["anlz"]) / "ANLZ0000.2EX").exists():
    assert "2EX" in g and "2EX" not in exporter.make_anlz_files(con, item, "testgreen", True)
    assert "2EX" in exporter.make_anlz_files(con, item, None, True), "dropping applies only with a colorway"
con.close(); shutil.rmtree(TMP, ignore_errors=True)
print(f"{n} recolored waveforms: only colour bits changed ({changed} visibly different); cdj colour test OK")
