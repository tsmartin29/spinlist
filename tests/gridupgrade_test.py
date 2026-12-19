"""1.2.0 grid protection, on a throwaway synthetic library (never the person's own):
  * an existing library is NOT re-gridded on upgrade: the background pass writes the 1.1 grid and analysis version 9, never 10;
  * "Upgrade grids to the new engine" (gridupgrade.run) changes only the grid chunks, the BPM and the version of tracks SpinList analysed
    itself; cues, key, energy, waveforms and every other file byte stay as they are;
  * a grid the person edited (marker), a typed BPM, and a grid that differs from the fingerprint of the automatic one are all left BYTE FOR BYTE
    identical (the whole analysis folder), as are Rekordbox-style imports;
  * a snapshot is written first; Undo puts the old grid back byte for byte; a grid edited after the upgrade keeps the edit through Undo;
  * new analyses get the new engine (version 10) and a fingerprint;
  * the real engine (Core ML helper) runs end to end on a synthetic track.
Run: .venv/bin/python tests/gridupgrade_test.py"""
import hashlib, os, pathlib, shutil, subprocess, sys, tempfile
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)


def helper():
    """The Core ML helper: SPINLIST_BEATS_HELPER, app_build/SpinListBeats, or one compiled here."""
    for c in (os.environ.get("SPINLIST_BEATS_HELPER"), str(HERE.parent / "app_build" / "SpinListBeats")):
        if c and os.path.exists(c):
            return c
    out = pathlib.Path(tempfile.mkdtemp(prefix="sl_helper_")) / "SpinListBeats"
    subprocess.run(["swiftc", "-O", "-swift-version", "5", str(HERE.parent / "app_build" / "SpinListBeats.swift"), "-o", str(out), "-framework", "CoreML", "-framework", "Foundation"], check=True)
    return str(out)


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="sl_gridup_")); os.environ["CRATEDECK_HOME"] = str(tmp / "home")
    os.environ["SPINLIST_BEATS_HELPER"] = helper()
    os.environ["SPINLIST_BEATS_MODEL"] = str(HERE.parent / "app_build" / "SpinListBeats.mlpackage")
    from cratedeck import analyze, anlz, autocue, db, gridedit, gridupgrade, reanalysis, backup
    if pathlib.Path(db.HOME) != tmp / "home":
        raise SystemExit(f"refusing to run: the library folder is {db.HOME}, not the test's own")
    from autocue_test import make, wav
    music = tmp / "music"; music.mkdir()
    con = db.connect()
    STRUCT = [("intro", 8), ("groove", 24), ("breakdown", 8), ("drop", 16)]

    def new_track(name, bpm, seed):
        x, _ = make(bpm, .2 + seed * .03, STRUCT, seed)
        p = music / f"{name}.wav"; wav(p, x)
        con.execute("insert into tracks(path,title,artist,size,missing,bpm,key,duration) values(?,?,?,?,0,?, '8A', 90)", (str(p), name, "a", p.stat().st_size, bpm))
        con.commit()
        return con.execute("select last_insert_rowid()").fetchone()[0]

    def folder(tid): return pathlib.Path(con.execute("select anlz from tracks where id=?", (tid,)).fetchone()[0])
    def fhash(tid):
        d = folder(tid)
        return {f.name: hashlib.sha1(f.read_bytes()).hexdigest() for f in sorted(d.iterdir())}
    def row(tid): return dict(con.execute("select * from tracks where id=?", (tid,)).fetchone())
    def cues(tid): return sorted(tuple(r) for r in con.execute("select kind,num,start_ms,end_ms,color,comment from cues where track_id=?", (tid,)))

    # ------------------------------------------------------------------ a 1.1.3 library: analysed with the previous grid, version 9, no fingerprints
    analyze.AI_GRID = False
    ids = {n: new_track(n, b, s) for s, (n, b) in enumerate((("plain", 124), ("plain2", 126), ("edited", 128), ("typed_bpm", 122), ("sneaky", 125), ("rekordbox", 123)), 1)}
    for tid in ids.values():
        analyze.analyze_and_store(con, tid, db.HOME)
    analyze.AI_GRID = True
    con.execute("update tracks set analysis_ver=?, grid_sig=null", (analyze.BASE_VERSION,)); con.commit()          # as 1.1.3 left them (no fingerprint column then)
    check("the previous analysis version is 9 and the new one is 10", analyze.BASE_VERSION == 9 and analyze.ANALYSIS_VERSION == 10)
    # the person's work, as 1.1.3 recorded it
    gridedit.edit(con, ids["edited"], "shift", 40)                                   # grid edited in the zoomed waveform: .orig marker
    con.execute("update tracks set bpm=127, bpm_user=1 where id=?", (ids["typed_bpm"],))              # BPM typed in
    d_rb = folder(ids["rekordbox"]); dat = (d_rb / "ANLZ0000.DAT").read_bytes()                    # a Rekordbox import: its own path in the files
    (d_rb / "ANLZ0000.DAT").write_bytes(dat.replace(analyze.PLACEHOLDER.encode("utf-16-be"), "/Music/rb.wav".encode("utf-16-be")))
    # cues: an automatic plan on one track, the person's own cues on another
    x_plan = analyze.analyze(con.execute("select path from tracks where id=?", (ids["plain"],)).fetchone()[0], ai_grid=False)
    autocue.apply(con, ids["plain"], autocue.plan_from_analysis(x_plan), "missing")
    con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)", (ids["plain2"], "hot", 2, 33333, -1, 0x123456, "my cue"))
    con.commit()
    before_all = {n: fhash(t) for n, t in ids.items()}
    cues_before = {n: cues(t) for n, t in ids.items()}
    keys_before = {n: (row(t)["key"], row(t)["energy"]) for n, t in ids.items()}

    # ------------------------------------------------------------------ first launch of 1.2.0: fingerprints are recorded for the automatic grids only
    n = gridupgrade.backfill_sigs(con, db.HOME)
    sigs = {nm: row(t)["grid_sig"] for nm, t in ids.items()}
    check("fingerprints recorded for SpinList's own automatic grids", all(sigs[k] for k in ("plain", "plain2", "typed_bpm", "sneaky")), sigs)
    check("no fingerprint for the edited grid (marker) or the Rekordbox import", not sigs["edited"] and not sigs["rekordbox"], sigs)
    # an edit by some other route that leaves no marker: the fingerprint no longer matches
    g = gridedit.read(con, ids["sneaky"]); g["beats_ms"] = [b + 23.0 for b in g["beats_ms"]]
    pqtz, pqt2 = analyze.grid_chunks(dict(g, beat_bpms=None))
    gridedit.put_user_grid(folder(ids["sneaky"]), dict(pqtz=pqtz, pqt2=pqt2))
    before_all["sneaky"] = fhash(ids["sneaky"])

    # ------------------------------------------------------------------ the background pass does NOT re-grid a version-9 library
    r = reanalysis.run_pass(con, db.HOME, workers=1, batch=10)
    check("the background pass re-analyses nothing in a 1.1.3 library", r["reanalysed"] == 0, r)
    check("... every track's files are byte-identical afterwards", all(fhash(t) == before_all[n] for n, t in ids.items()))
    # a library from before 1.1.2 (version 8): the pass brings it to the 1.1 grid and version 9, never 10
    con.execute("update tracks set analysis_ver=8 where id=?", (ids["plain2"],)); con.commit()
    r = reanalysis.run_pass(con, db.HOME, workers=1, batch=10)
    check("an older track (version 8) is re-analysed by the pass ...", r["reanalysed"] == 1, r)
    check("... to the previous grid and version 9 (not 10)", row(ids["plain2"])["analysis_ver"] == 9)
    fresh_old = analyze.analyze(con.execute("select path from tracks where id=?", (ids["plain2"],)).fetchone()[0], ai_grid=False)
    check("... with exactly the 1.1 grid", gridupgrade.read_chunks(folder(ids["plain2"]))["pqtz"] == analyze.grid_chunks(fresh_old)[0])
    check("... and a fingerprint of that grid", row(ids["plain2"])["grid_sig"] == gridedit.grid_sig(folder(ids["plain2"])))
    before_all["plain2"] = fhash(ids["plain2"]); cues_before["plain2"] = cues(ids["plain2"])

    reanalysis.STATUS.update(state="idle")                 # (the app's loop does this when the pass ends)
    # ------------------------------------------------------------------ what the upgrade would do
    cls = gridupgrade.classify(con, db.HOME)
    check("upgrade list = the SpinList-analysed, unedited tracks", sorted(cls["upgrade"]) == sorted([ids["plain"], ids["plain2"]]), cls)
    check("edited list = marker, typed BPM, changed fingerprint", sorted(cls["edited"]) == sorted([ids["edited"], ids["typed_bpm"], ids["sneaky"]]), cls)
    check("the Rekordbox import is in neither", ids["rekordbox"] not in cls["upgrade"] + cls["edited"], cls)
    st = gridupgrade.status(con, db.HOME, wait=True)
    check("status offers the upgrade once", st["can_upgrade"] and st["offer"] and st["counts"]["upgrade"] == 2 and st["counts"]["edited"] == 3, st["counts"])

    # ------------------------------------------------------------------ the upgrade, with a forced engine so the grid certainly differs
    real_refine = analyze.ai_grid_refine
    def forced(x, beats_ms, d):
        b = [t + 17.0 for t in beats_ms]
        return dict(beats_ms=b, downbeat_phase=None, bpm=float(60000.0 / (b[1] - b[0])), bpms=None, how="forced", conf={})
    analyze.ai_grid_refine = forced
    try:
        r = gridupgrade.run(con, db.HOME, workers=1)
    finally:
        analyze.ai_grid_refine = real_refine
    check("two tracks upgraded, three kept", r["upgraded"] == 2 and r["edited"] == 3 and r["failed"] == 0, r)
    check("a snapshot was written first", r["snapshot"] and (db.HOME / "grid_snapshots" / r["snapshot"]).exists())
    check("... and a library snapshot", any("before-grid-upgrade" in s["reason"] for s in backup.list_snapshots()))
    for nm in ("edited", "typed_bpm", "sneaky", "rekordbox"):
        check(f"{nm}: the whole analysis folder is byte-identical", fhash(ids[nm]) == before_all[nm])
    check("typed BPM kept", row(ids["typed_bpm"])["bpm"] == 127 and row(ids["typed_bpm"])["analysis_ver"] == 9)
    for nm in ("plain", "plain2"):
        after = fhash(ids[nm])
        new_chunks = gridupgrade.read_chunks(folder(ids[nm]))
        old_g = analyze.analyze(con.execute("select path from tracks where id=?", (ids[nm],)).fetchone()[0], ai_grid=False)
        check(f"{nm}: the grid chunks changed", after["ANLZ0000.DAT"] != before_all[nm]["ANLZ0000.DAT"] and after["ANLZ0000.EXT"] != before_all[nm]["ANLZ0000.EXT"])
        check(f"{nm}: waveforms and every other file are byte-identical", all(after[k] == before_all[nm][k] for k in after if k not in ("ANLZ0000.DAT", "ANLZ0000.EXT")))
        check(f"{nm}: version 10 and the new fingerprint", row(ids[nm])["analysis_ver"] == 10 and row(ids[nm])["grid_sig"] == gridedit.grid_sig(folder(ids[nm])))
        check(f"{nm}: cues, key and energy untouched", cues(ids[nm]) == cues_before[nm] and (row(ids[nm])["key"], row(ids[nm])["energy"]) == keys_before[nm])
        check(f"{nm}: the CDJ grid is readable and shifted by the engine's 17 ms", abs(anlz.beat_grid((folder(ids[nm]) / "ANLZ0000.DAT").read_bytes())[0][2] - (old_g["beats_ms"][0] + 17.0)) <= 1.5)
    # a second run finds nothing to do; the new state is offered no more
    r2 = gridupgrade.run(con, db.HOME, workers=1)
    check("a second run does nothing", r2["upgraded"] == 0 and r2.get("snapshot") is None, r2)
    st = gridupgrade.status(con, db.HOME, wait=True)
    check("status: nothing left, undo available, result reported", not st["can_upgrade"] and st["undo"] and st["undo"]["tracks"] == 2 and st["last"]["upgraded"] == 2, st)

    # ------------------------------------------------------------------ the person edits an upgraded grid, then Undo
    gridedit.edit(con, ids["plain2"], "shift", -12)
    edited_after = fhash(ids["plain2"])
    u = gridupgrade.undo(con, db.HOME)
    check("undo restores one track and keeps the grid edited since", u == dict(restored=1, kept=1), u)
    check("the grid edited after the upgrade is untouched by undo", fhash(ids["plain2"]) == edited_after)
    check("undo: the first track is byte-identical to before the upgrade", fhash(ids["plain"]) == before_all["plain"])
    check("... with its BPM, version and fingerprint back", row(ids["plain"])["analysis_ver"] == 9 and row(ids["plain"])["grid_sig"] == sigs["plain"])
    check("every protected track is still byte-identical after undo", all(fhash(ids[n]) == before_all[n] for n in ("edited", "typed_bpm", "sneaky", "rekordbox")))
    check("cues never changed through upgrade and undo", all(cues(ids[n]) == cues_before[n] for n in ids))
    # upgrade again after undo: the track that was undone is offered again
    check("after undo the restored track can be upgraded again", gridupgrade.classify(con, db.HOME)["upgrade"] == [ids["plain"]])

    # ------------------------------------------------------------------ a quit in the middle of one track's write is rolled back
    snap = gridupgrade.snapshots()[0]["name"]
    c = gridupgrade._snap_open(snap)
    c.execute("update tracks set state='writing' where track_id=?", (ids["plain"],)); c.commit(); c.close()
    gridedit.put_user_grid(folder(ids["plain"]), dict(pqtz=gridupgrade.read_chunks(folder(ids["plain"]))["pqtz"], pqt2=None))      # DAT/EXT out of step
    check("recover rolls a half-written track back to the snapshot", gridupgrade.recover(con) == 1 and fhash(ids["plain"]) == before_all["plain"])

    # ------------------------------------------------------------------ new analyses use the new engine; the real helper runs end to end
    nid = new_track("brand_new", 126, 9)
    res = analyze.analyze_and_store(con, nid, db.HOME)
    check("a new analysis is version 10 with a fingerprint", row(nid)["analysis_ver"] == 10 and row(nid)["grid_sig"] and not analyze._ai_failed, row(nid)["analysis_ver"])
    ids["new2"] = new_track("brand_new2", 128, 10)
    rr = analyze.analyze_many(con, [ids["new2"]], db.HOME, workers=1)
    check("analyze_many (an import) gives version 10 too", rr["analyzed"] == 1 and row(ids["new2"])["analysis_ver"] == 10 and row(ids["new2"])["grid_sig"])
    # a new track the person then edits is never upgraded or re-gridded by the pass
    gridedit.edit(con, nid, "shift", 9)
    e_hash = fhash(nid)
    reanalysis.run_pass(con, db.HOME, workers=1); gridupgrade.run(con, db.HOME, workers=1)
    check("a grid edited on a version-10 track stays", fhash(nid) == e_hash)
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"{ok} passed, {fail} failed")
    return fail


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
