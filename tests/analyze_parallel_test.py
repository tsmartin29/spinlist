"""Parallel analysis must give the same answers as serial, survive bad files, and never corrupt the library. Throwaway library only."""
import os, pathlib, shutil, sys, tempfile, wave
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)

def main():
    import numpy as np
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="bp_par_")); os.environ["CRATEDECK_HOME"] = str(tmp / "home")
    from cratedeck import analyze, db
    SR = 44100
    def wav(path, bpm, seconds):
        n = SR * seconds; t = np.arange(n) / SR; beat = 60 / bpm; ph = (t % beat) / beat
        x = 0.9 * np.sin(2 * np.pi * (55 + 120 * np.exp(-ph * 14)) * (t % beat)) * np.exp(-ph * 6) + 0.2 * np.sin(2 * np.pi * 110 * t)
        pcm = (np.stack([x, x], 1) / np.abs(x).max() * 0.8 * 32767).astype("<i2")
        with wave.open(str(path), "wb") as w: w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())
    m = tmp / "m"; m.mkdir(); con = db.connect()
    good = []
    for i, bpm in enumerate((120, 124, 128, 132, 126, 122), 1):
        p = m / f"g{i}.wav"; wav(p, bpm, 40); good.append((i, str(p), bpm))
        con.execute("insert into tracks(id,path,title,size,created,updated) values(?,?,?,?,1,1)", (i, str(p), f"G{i}", 1))
    con.execute("insert into tracks(id,path,title,size,created,updated) values(7,?,?,1,1,1)", (str(m / "missing.wav"), "Missing"))
    short = m / "short.wav"; wav(short, 120, 3); con.execute("insert into tracks(id,path,title,size,created,updated) values(8,?,?,1,1,1)", (str(short), "Short"))
    bad = m / "garbage.wav"; bad.write_bytes(b"this is not audio at all" * 50); con.execute("insert into tracks(id,path,title,size,created,updated) values(9,?,?,1,1,1)", (str(bad), "Garbage"))
    con.commit()
    # serial reference (the old path)
    for i in range(1, 7): analyze.analyze_and_store(con, i, db.HOME)
    ref = {r["id"]: (r["bpm"], r["key"], r["energy"]) for r in con.execute("select id,bpm,key,energy from tracks where id<=6")}
    for i in range(1, 7): con.execute("update tracks set analyzed=0,bpm=0,key=null,energy=0,anlz=null where id=?", (i,))
    con.commit()
    seen = []
    r = analyze.analyze_many(con, list(range(1, 10)), db.HOME, progress=lambda i, n, msg: seen.append((i, n)))
    got = {x["id"]: (x["bpm"], x["key"], x["energy"]) for x in con.execute("select id,bpm,key,energy from tracks where id<=6")}
    check("parallel gives the same bpm, key and energy as serial for every track", got == ref, (got, ref))
    check("6 good tracks analyzed, 3 bad ones reported (missing, too short, garbage)", r["analyzed"] == 6 and r["failed"] == 3, r)
    check("each failure names its track id", sorted(e["id"] for e in r["errors"]) == [7, 8, 9], r["errors"])
    check("progress reports every track and ends at the total", seen and seen[-1] == (9, 9) and [s[0] for s in seen] == sorted(s[0] for s in seen), seen)
    check("bad tracks were left untouched (not marked analyzed)", all(con.execute("select analyzed from tracks where id=?", (i,)).fetchone()[0] == 0 for i in (7, 8, 9)))
    check("each good track has its own ANLZ files", all((db.HOME / "anlz" / str(i) / "ANLZ0000.DAT").exists() for i in range(1, 7)))
    check("BPM detection is right within 0.5 for the synthetic tracks", all(abs(got[i][0] - bpm) < 0.5 for i, _p, bpm in good), got)
    check("zero ids is a clean no-op", analyze.analyze_many(con, [], db.HOME) == dict(analyzed=0, failed=0, errors=[]))
    check("unknown ids are skipped, not crashes", analyze.analyze_many(con, [999, 1000], db.HOME)["analyzed"] == 0)
    check("a single id works (serial fallback path)", analyze.analyze_many(con, [1], db.HOME)["analyzed"] == 1)
    check("two workers explicitly works", analyze.analyze_many(con, [1, 2, 3], db.HOME, workers=2)["analyzed"] == 3)
    # a track deleted while it was being analyzed must not crash or resurrect
    con.execute("delete from tracks where id=2"); con.commit()
    r2 = analyze.analyze_many(con, [1, 2, 3], db.HOME)
    check("a track removed before analysis is skipped cleanly", r2["analyzed"] == 2 and con.execute("select count(*) from tracks where id=2").fetchone()[0] == 0, r2)
    check("library file still opens and is consistent", con.execute("pragma integrity_check").fetchone()[0] == "ok")
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{ok} checks passed, {fail} failed."); sys.exit(1 if fail else 0)
if __name__ == "__main__": main()
