"""What a CDJ shows on screen comes from the analysis files on the USB, not from BoothProof's colours. This checks that the files the
exporter writes carry the track's waveform data (preview, detail, colour, 3-band) and beat grid byte for byte, so the player draws
exactly the waveform the analysis produced. Uses the real library when present (read-only copy)."""
import os, pathlib, random, shutil, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home
TMP = safe_home.use_temp_home("sl_cdjwave_")              # before cratedeck is imported: the real library is never opened directly
from cratedeck import anlz, db, exporter
safe_home.verify(db)

LIB = safe_home.copy_real_library(TMP)                      # SQLite's read-only backup of your library
if LIB is None:
    print("no library: skipped"); shutil.rmtree(TMP, ignore_errors=True); sys.exit(0)
con = db.connect(LIB)
WAVE = (b"PWAV", b"PWV2", b"PWV3", b"PWV4", b"PWV5", b"PWV6", b"PWV7", b"PQTZ", b"PQT2", b"PVBR", b"PWVC", b"PVDI", b"PSSI")
rows = [dict(r) for r in con.execute("select id, anlz from tracks where anlz is not null and missing=0")]
random.seed(5); random.shuffle(rows)
rows = rows[:150]
safe_home.copy_analysis(con, [r["id"] for r in rows], TMP / "anlz")      # copies of just these tracks' analysis folders
for r in rows:
    r["anlz"] = con.execute("select anlz from tracks where id=?", (r["id"],)).fetchone()[0]
checked = same = 0; kinds = {}; problems = []
for r in rows:
    src = pathlib.Path(r["anlz"])
    out = exporter.make_anlz_files(con, dict(track_id=r["id"], anlz_src=r["anlz"], dev_path="/Contents/Artist/Album/test.wav"))
    for ext, data in out.items():
        orig = (src / f"ANLZ0000.{ext}").read_bytes()
        a = {t: orig[o:o + tt] for t, o, h, tt in anlz.iter_chunks(orig)}
        b = {t: data[o:o + tt] for t, o, h, tt in anlz.iter_chunks(data)}
        for tag in WAVE:
            if tag in a:
                checked += 1
                if b.get(tag) == a[tag]:
                    same += 1
                else:
                    problems.append((r["id"], ext, tag.decode()))
        if b.get(b"PPTH") == a.get(b"PPTH"):
            problems.append((r["id"], ext, "PPTH not re-pointed"))
    sig = "RB-complete" if (src / "ANLZ0000.2EX").exists() else "native"
    kinds[sig] = kinds.get(sig, 0) + 1
print(f"{same}/{checked} waveform and grid chunks identical to the analysis; tracks: {kinds}")
con.close(); shutil.rmtree(TMP, ignore_errors=True)
assert not problems, problems[:5]
print("cdj waveform test OK")
