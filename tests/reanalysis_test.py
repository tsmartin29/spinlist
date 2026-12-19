"""1.0.3 background re-analysis, on a throwaway synthetic library:
  * only tracks SpinList analysed itself (older analysis, no version) are re-analysed; tracks imported from Rekordbox through the real
    importer (fake master.db reader, Rekordbox-style ANLZ files) are left byte-for-byte alone, cues and all;
  * the person's cues, moved / renamed / recoloured automatic cues and Rekordbox's cues are untouched; untouched automatic cues are redone;
  * a quit part-way through resumes; missing files are skipped and picked up when they come back;
  * a second run does nothing; the notice counts the re-analysed tracks.
Run: .venv/bin/python tests/reanalysis_test.py"""
import hashlib, json, os, pathlib, shutil, struct, sys, tempfile, types
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="sl_reanalysis_")); os.environ["CRATEDECK_HOME"] = str(tmp / "home")
    import numpy as np
    from cratedeck import analyze, anlz, autocue, db, gridcheck, importer, reanalysis
    if pathlib.Path(db.HOME) != tmp / "home":                     # never run against a real library (cratedeck was imported before the env was set)
        raise SystemExit(f"refusing to run: the library folder is {db.HOME}, not the test's own")
    from autocue_test import make, wav


    W = 2                                       # worker processes for this test
    music = tmp / "music"; music.mkdir()
    con = db.connect()
    STRUCT = [("intro", 8), ("groove", 16), ("breakdown", 16), ("build", 8), ("drop", 16), ("outro", 8)]

    def audio(name, bpm, seed):
        x, _ = make(bpm, .2 + seed * .03, STRUCT, seed)
        p = music / f"{name}.wav"; wav(p, x); return p

    def files_sig(d):
        d = pathlib.Path(d)
        return {f.name: hashlib.sha1(f.read_bytes()).hexdigest() for f in sorted(d.iterdir())} if d.exists() else {}

    def cues(tid):
        return sorted((c["kind"], c["num"], c["start_ms"], c["end_ms"], c["color"], c["comment"]) for c in con.execute("select * from cues where track_id=?", (tid,)))

    def add_cue(tid, kind, num, ms, color=-1, comment="", end=-1):
        con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)", (tid, kind, num, ms, end, color, comment))

    def old_spinlist(tid, path):
        """The on-disk state SpinList before 1.0.3 left: its own ANLZ files (no 2EX), a grid about 10 ms late with the wrong "1", automatic
        cues planned on that grid, and no analysis version."""
        res = analyze.analyze(str(path))
        old = dict(res, beats_ms=[t + 10.0 for t in res["beats_ms"]], first_beat_ms=res["first_beat_ms"] + 10.0, downbeat_phase=(res["downbeat_phase"] + 1) % 4)
        old.pop("b3"); old.pop("b3_overview")
        d = db.HOME / "anlz" / str(tid); d.mkdir(parents=True, exist_ok=True)
        (d / "ANLZ0000.2EX").unlink(missing_ok=True)                   # the old analysis removed a stale 2EX
        for ext, data in analyze.build_anlz(old, analyze.PLACEHOLDER).items():
            (d / f"ANLZ0000.{ext}").write_bytes(data)
        (d / "ANLZ0000.BND").write_bytes(analyze.fine_bands(old).tobytes())
        con.execute("update tracks set bpm=?, analyzed=1, anlz=?, duration=?, analysis_ver=null where id=?", (old["bpm"], str(d), old["duration"], tid))
        return old

    def new_track(tid, name, bpm, seed):
        p = audio(name, bpm, seed)
        con.execute("insert into tracks(id,path,title,size,created,updated) values(?,?,?,?,1,1)", (tid, str(p), name, p.stat().st_size))
        return p

    # ------------------------------------------------------------------ SpinList-analysed tracks (old analysis)
    plans = {}
    for tid, name, bpm in ((1, "auto_only", 124), (2, "user_and_auto", 126), (3, "moved_auto", 128), (4, "no_cues", 122), (5, "user_only", 130),
                           (6, "missing_file", 125), (7, "interrupted", 127)):
        p = new_track(tid, name, bpm, tid)
        old = old_spinlist(tid, p)
        plans[tid] = autocue.plan_from_analysis(old)
        check(f"track {tid}: the old analysis has a cue plan", plans[tid] is not None)
        if tid in (1, 2, 3, 6, 7):
            autocue.apply(con, tid, plans[tid], "missing")
    con.commit()
    # 2: the person's own cues: a hot cue on pad B, a memory cue and a loop
    con.execute("delete from cues where track_id=2 and kind='hot' and num=2")
    add_cue(2, "hot", 2, 33333, 0x123456, "my cue"); add_cue(2, "memory", 0, 44444, -1, ""); add_cue(2, "loop", 0, 50000, -1, "my loop", 52000)
    # 3: automatic cues the person changed: moved (Drop), renamed (Breakdown), recoloured (Outro), put on another pad (End -> pad 10)
    def upd(tid, slot, **kw):
        sets = ",".join(f"{k}=?" for k in kw); con.execute(f"update cues set {sets} where track_id=? and kind='hot' and num=?", (*kw.values(), tid, slot))
    drop = con.execute("select start_ms from cues where track_id=3 and kind='hot' and num=5").fetchone()[0]
    upd(3, 5, start_ms=drop + 1234); upd(3, 3, comment="Big breakdown"); upd(3, 7, color=0x00FF00); upd(3, 8, num=10)
    # 5: only the person's cues
    add_cue(5, "hot", 1, 1000, 0xFF0000, "intro"); add_cue(5, "hot", 4, 61000, -1, "")
    con.commit()
    user_cues_before = {2: [c for c in cues(2) if not c[5].startswith(autocue.PREFIX)], 3: [c for c in cues(3) if c[1] in (3, 5, 7, 10)], 5: cues(5)}

    # ------------------------------------------------------------------ tracks imported from Rekordbox, through the real importer
    share = tmp / "rbshare"; rb_src = {}
    def rb_files(tid_key, path, with_2ex=True):
        """Rekordbox-style ANLZ files for `path`: the real file path in PPTH, Rekordbox-only chunks (PQT2, PSSI; PVDI in the 2EX)."""
        res = analyze.analyze(str(path)); files = analyze.build_anlz(res, str(path))
        hdr, ch = anlz.split(files["EXT"]); files["EXT"] = anlz.build(hdr, [raw for _, raw in ch] + [analyze._tag(b"PQT2", b"\0" * 12, b"\0" * 8), analyze._tag(b"PSSI", b"\0" * 20, b"")])
        if with_2ex:
            hdr, ch = anlz.split(files["2EX"]); files["2EX"] = anlz.build(hdr, [raw for _, raw in ch] + [analyze._tag(b"PVDI", b"\0" * 12, b"\0" * 4)])
        else:
            files.pop("2EX")
        d = share / "PIONEER" / "USBANLZ" / tid_key; d.mkdir(parents=True, exist_ok=True)
        for ext, data in files.items():
            (d / f"ANLZ0000.{ext}").write_bytes(data)
        return f"/PIONEER/USBANLZ/{tid_key}/ANLZ0000.DAT"

    class O(types.SimpleNamespace):
        def __getattr__(self, k): return None
    rb_tracks, rb_cues = [], []
    for i, (name, bpm, two) in enumerate((("rb_full", 124, True), ("rb_no2ex", 126, False), ("rb_gridfixed", 128, True), ("rb_then_spinlist", 123, True)), 1):
        p = audio(name, bpm, 20 + i)
        rb_tracks.append(O(ID=1000 + i, FolderPath=str(p), FileType=11, Title=name, Artist=O(Name="RB"), BPM=bpm * 100, Length=135,
                           AnalysisDataPath=rb_files(f"P{i:03d}", p, two), FileSize=p.stat().st_size))
        rb_cues += [O(ContentID=1000 + i, Kind=1, InMsec=5000, OutMsec=-1, Color=-1, Comment="CUE(Auto)"),
                    O(ContentID=1000 + i, Kind=0, InMsec=9000, OutMsec=-1, Color=-1, Comment="intro"),
                    O(ContentID=1000 + i, Kind=6, InMsec=60000, OutMsec=-1, Color=-1, Comment="Auto · Drop")]   # even a Rekordbox cue that looks automatic
    class FakeRB:
        def __init__(self, path): pass
        def get_cue(self): return O(all=lambda: rb_cues)
        def get_content(self): return O(all=lambda: rb_tracks)
        def get_playlist(self): return O(all=lambda: [])
        def get_playlist_songs(self): return O(all=lambda: [])
        def close(self): pass
    sys.modules["pyrekordbox"] = types.SimpleNamespace(Rekordbox6Database=FakeRB)
    (tmp / "master.db").write_bytes(b"fake")
    st = importer.import_rekordbox(con, master_db=tmp / "master.db", share=share)
    check("the importer brought in 4 Rekordbox tracks with their analysis", st["tracks"] == 4 and st["anlz"] == 4, st)
    rb_ids = {r["title"]: r["id"] for r in con.execute("select id, title from tracks where rb_id is not null")}
    # how the importer marks them: rb_id, analyzed=1, anlz = SpinList's store, files copied verbatim (Rekordbox's own PPTH and chunks), no version
    for name, tid in rb_ids.items():
        r = con.execute("select * from tracks where id=?", (tid,)).fetchone()
        d = pathlib.Path(r["anlz"])
        check(f"{name}: importer stores Rekordbox's files in SpinList's own store", d.parent == db.HOME / "anlz" and r["analyzed"] == 1 and r["rb_id"])
        check(f"{name}: those files carry the real file path, not SpinList's placeholder", anlz.get_path((d / "ANLZ0000.DAT").read_bytes()) == r["path"])
        check(f"{name}: and are not taken for SpinList's own analysis", not analyze.is_own_analysis(d))
        check(f"{name}: no SpinList analysis version", r["analysis_ver"] is None)
    # a Rekordbox track whose grid was replaced with SpinList's (Grid check > Fix): Rekordbox's files remain, with a SpinList grid inside
    gridcheck.fix(con, rb_ids["rb_gridfixed"])
    check("grid-fixed Rekordbox track keeps Rekordbox's files (.orig kept)", (pathlib.Path(con.execute("select anlz from tracks where id=?", (rb_ids["rb_gridfixed"],)).fetchone()[0]) / "ANLZ0000.DAT.orig").exists())
    # the person once re-analysed a Rekordbox track in SpinList (before 1.0.3): its folder now holds SpinList's files, its cues are Rekordbox's
    rts = rb_ids["rb_then_spinlist"]; old_spinlist(rts, con.execute("select path from tracks where id=?", (rts,)).fetchone()[0])
    con.commit()
    rb_cues_before = {t: cues(t) for t in rb_ids.values()}
    protected = [rb_ids[n] for n in ("rb_full", "rb_no2ex", "rb_gridfixed")]
    prot_files = {t: files_sig(con.execute("select anlz from tracks where id=?", (t,)).fetchone()[0]) for t in protected}
    prot_rows = {t: dict(con.execute("select * from tracks where id=?", (t,)).fetchone()) for t in protected}

    # ------------------------------------------------------------------ classification
    os.rename(music / "missing_file.wav", tmp / "missing_file.wav")             # drive not connected
    cls = reanalysis.classify(con, db.HOME)
    spin = [1, 2, 3, 4, 5, 7, rts]
    check("queue = the SpinList-analysed tracks whose file is there", sorted(cls["queue"]) == sorted(spin), cls)
    check("the missing file waits", cls["missing"] == [6], cls)
    check("all three Rekordbox-analysed tracks are left alone", sorted(cls["rekordbox"]) == sorted(protected), cls)
    check("the grid-fixed one is reported as such", cls["grid_fixed"] == [rb_ids["rb_gridfixed"]], cls)

    # ------------------------------------------------------------------ interruption 1: quit between batches
    calls = {"n": 0}
    def stop_after_first():
        calls["n"] += 1; return calls["n"] > 1
    r1 = reanalysis.run_pass(con, db.HOME, workers=W, batch=3, stop=stop_after_first)
    check("first run stopped after one batch of 3", r1["reanalysed"] == 3, r1)
    check("no notice while unfinished", r1["notice"] is None and reanalysis.load_state(con)["notice"] is None, r1)
    check("3 tracks carry the new version", con.execute("select count(*) from tracks where analysis_ver=?", (analyze.BASE_VERSION,)).fetchone()[0] == 3)

    # ------------------------------------------------------------------ interruption 2: quit after a track's files were rewritten, before the library was updated
    left = reanalysis.classify(con, db.HOME)["queue"]
    check("track 7 is still queued", 7 in left, left)
    reanalysis._ensure_table(con)
    con.execute("insert or replace into reanalysis_old_grid values(7, ?)", (json.dumps([t for (_, _, t) in anlz.beat_grid((db.HOME / "anlz/7/ANLZ0000.DAT").read_bytes())]),))
    con.commit()                                                                    # (run_pass saves the old grid before each batch)
    _, s7, e7 = analyze.analyze_worker((7, con.execute("select path from tracks where id=7").fetchone()[0], str(db.HOME), True))
    check("worker rewrote track 7's files", s7 is not None and (db.HOME / "anlz/7/ANLZ0000.2EX").exists(), e7)
    new_grid7 = [t for (_, _, t) in anlz.beat_grid((db.HOME / "anlz/7/ANLZ0000.DAT").read_bytes())]
    auto7 = [dict(c) for c in con.execute("select * from cues where track_id=7")]
    check("without the saved old grid, track 7's automatic cues would no longer be recognised (so the saved grid matters)",
          not all(reanalysis.untouched_auto(c, new_grid7) for c in auto7))

    # ------------------------------------------------------------------ resume
    r2 = reanalysis.run_pass(con, db.HOME, workers=W, batch=3)
    check("resume finished the rest", r2["reanalysed"] == len(spin) - 3 and r2["failed"] == 0, r2)
    check("old-grid scratch rows are cleared", con.execute("select count(*) from reanalysis_old_grid").fetchone()[0] == 0)
    for t in spin:
        d = db.HOME / "anlz" / str(t); row = con.execute("select analysis_ver from tracks where id=?", (t,)).fetchone()
        check(f"track {t}: re-analysed (version {analyze.BASE_VERSION}, new 3-band 2EX)", row[0] == analyze.BASE_VERSION and (d / "ANLZ0000.2EX").exists() and analyze.is_own_analysis(d))

    # ------------------------------------------------------------------ cues
    def plan_for(t):
        res_grid = [tt for (_, _, tt) in anlz.beat_grid((db.HOME / "anlz" / str(t) / "ANLZ0000.DAT").read_bytes())]
        return res_grid
    for t in (1, 7):
        now = [dict(c) for c in con.execute("select * from cues where track_id=?", (t,))]
        grid = plan_for(t)
        check(f"track {t}: automatic cues redone (all on the new grid, none left on the old one)",
              now and all(c["comment"].startswith(autocue.PREFIX) for c in now) and all(reanalysis._on_grid(c["start_ms"], grid) for c in now)
              and sorted(c["start_ms"] for c in now) != sorted(c["start_ms"] for c in plans[t]["cues"]), now)
    check("track 2: the person's hot cue, memory cue and loop are unchanged", all(c in cues(2) for c in user_cues_before[2]), (user_cues_before[2], cues(2)))
    check("track 2: pad B still the person's (no automatic cue on it)", [c for c in cues(2) if c[0] == "hot" and c[1] == 2] == [c for c in user_cues_before[2] if c[0] == "hot" and c[1] == 2])
    check("track 2: its other automatic cues were redone", any(c[5].startswith(autocue.PREFIX) for c in cues(2)) and all(reanalysis._on_grid(c[2], plan_for(2)) for c in cues(2) if c[5].startswith(autocue.PREFIX)))
    check("track 3: moved, renamed, recoloured and re-padded automatic cues are untouched", all(c in cues(3) for c in user_cues_before[3]), (user_cues_before[3], cues(3)))
    check("track 3: pads C, E, G stay the person's", sorted(c[1] for c in cues(3) if c[0] == "hot" and c[1] in (3, 5, 7)) == [3, 5, 7] and
          all(c in user_cues_before[3] for c in cues(3) if c[0] == "hot" and c[1] in (3, 5, 7)))
    check("track 3: the untouched automatic ones were redone on the new grid", all(reanalysis._on_grid(c[2], plan_for(3)) for c in cues(3) if c not in user_cues_before[3]))
    check("track 4 (had no cues) got automatic cues, like any fresh analysis", len(cues(4)) > 0 and all(c[5].startswith(autocue.PREFIX) for c in cues(4)))
    check("track 5 (only the person's cues) is unchanged", cues(5) == user_cues_before[5])
    check("re-analysed Rekordbox-import keeps its Rekordbox cues exactly", cues(rts) == rb_cues_before[rts], (cues(rts), rb_cues_before[rts]))

    # ------------------------------------------------------------------ Rekordbox tracks untouched
    for t in protected:
        d = con.execute("select anlz from tracks where id=?", (t,)).fetchone()[0]
        check(f"Rekordbox track {t}: analysis files byte-for-byte the same", files_sig(d) == prot_files[t])
        check(f"Rekordbox track {t}: library row the same", dict(con.execute("select * from tracks where id=?", (t,)).fetchone()) == prot_rows[t])
        check(f"Rekordbox track {t}: cues the same (incl. one named like an automatic cue)", cues(t) == rb_cues_before[t])
    # the worker's own guard: a Rekordbox folder is never written, even if such a track reached it
    rbf = rb_ids["rb_full"]; d_rb = con.execute("select anlz, path from tracks where id=?", (rbf,)).fetchone()
    _, s_, e_ = analyze.analyze_worker((rbf, d_rb["path"], str(db.HOME), True))
    check("worker refuses a Rekordbox folder and leaves it alone", s_ is None and e_ == analyze.SKIPPED_NOT_OURS and files_sig(d_rb["anlz"]) == prot_files[rbf])

    # ------------------------------------------------------------------ notice, missing file, second run
    nt = reanalysis.notice(con)
    check("notice counts every re-analysed track", nt and nt["count"] == len(spin), nt)
    check("notice says to re-export the USB and mentions the waiting track", nt and "export" in nt["text"] and "USB" in nt["text"] and nt["waiting"] == 1, nt)
    snap_files = {t: files_sig(db.HOME / "anlz" / str(t)) for t in spin}; snap_cues = {t: cues(t) for t in spin}
    r3 = reanalysis.run_pass(con, db.HOME, workers=W)
    check("running again does nothing", r3["reanalysed"] == 0 and all(files_sig(db.HOME / "anlz" / str(t)) == snap_files[t] and cues(t) == snap_cues[t] for t in spin), r3)
    check("the notice is unchanged by a second run", reanalysis.notice(con) == nt)
    reanalysis.mark_seen(con)
    check("once seen, the notice is gone", reanalysis.notice(con) is None)
    os.rename(tmp / "missing_file.wav", music / "missing_file.wav")             # the drive is back
    check("the returned file is queued again", reanalysis.classify(con, db.HOME)["queue"] == [6])
    r4 = reanalysis.run_pass(con, db.HOME, workers=W)
    check("the returned file is re-analysed with its automatic cues redone", r4["reanalysed"] == 1 and con.execute("select analysis_ver from tracks where id=6").fetchone()[0] == analyze.BASE_VERSION
          and all(reanalysis._on_grid(c[2], plan_for(6)) for c in cues(6)), r4)
    check("no second notice after it was seen", reanalysis.notice(con) is None and reanalysis.load_state(con)["done"] == len(spin) + 1)
    check("after everything, a run does nothing", reanalysis.run_pass(con, db.HOME, workers=W)["reanalysed"] == 0)

    # ------------------------------------------------------------------ a file that cannot be analysed is not retried until it changes
    bad = music / "bad.wav"; bad.write_bytes(b"RIFF" + b"\0" * 400)
    con.execute("insert into tracks(id,path,title,size,created,updated) values(50,?,?,1,1,1)", (str(bad), "bad"))
    shutil.copytree(db.HOME / "anlz" / "4", db.HOME / "anlz" / "50"); con.execute("update tracks set anlz=?, analysis_ver=null where id=50", (str(db.HOME / "anlz" / "50"),)); con.commit()
    r5 = reanalysis.run_pass(con, db.HOME, workers=W)
    check("an unreadable file counts as failed, not a crash", r5["failed"] == 1 and r5["reanalysed"] == 0, r5)
    check("and is not queued again while unchanged", 50 in reanalysis.classify(con, db.HOME)["failed"])

    # ------------------------------------------------------------------ a grid the person edited (1.1.0 gridedit) survives a re-analysis byte for byte
    from cratedeck import gridedit
    p60 = new_track(60, "hand_grid", 123, 60); old60 = old_spinlist(60, p60)
    autocue.apply(con, 60, autocue.plan_from_analysis(old60), "missing"); con.commit()
    g_edit = gridedit.edit(con, 60, "shift", 37.0)
    check("track 60: the edit is marked by .orig", g_edit["edited"] and (db.HOME / "anlz/60/ANLZ0000.DAT.orig").exists())
    def grid_chunks(t):
        d = db.HOME / "anlz" / str(t)
        return ({tag: raw for tag, raw in anlz.split((d / "ANLZ0000.DAT").read_bytes())[1] if tag == b"PQTZ"}
                | {tag: raw for tag, raw in anlz.split((d / "ANLZ0000.EXT").read_bytes())[1] if tag == b"PQT2"})
    before = grid_chunks(60); bpm60 = con.execute("select bpm from tracks where id=60").fetchone()[0]; cues60 = cues(60); sig60 = files_sig(db.HOME / "anlz/60")
    check("track 60: the edited grid is queued for re-analysis (its key and waveforms are the old analysis)", 60 in reanalysis.classify(con, db.HOME)["queue"])
    r6 = reanalysis.run_pass(con, db.HOME, workers=W)
    check("track 60 was re-analysed", r6["reanalysed"] == 1 and con.execute("select analysis_ver from tracks where id=60").fetchone()[0] == analyze.BASE_VERSION, r6)
    check("track 60: the person's grid is byte-identical after the re-analysis (PQTZ and PQT2)", grid_chunks(60) == before)
    check("track 60: its BPM and cues are unchanged", con.execute("select bpm from tracks where id=60").fetchone()[0] == bpm60 and cues(60) == cues60, (bpm60, cues60, cues(60)))
    check("track 60: the rest was re-analysed (new files, a 2EX; .orig still there for Undo)",
          files_sig(db.HOME / "anlz/60") != sig60 and (db.HOME / "anlz/60/ANLZ0000.2EX").exists() and (db.HOME / "anlz/60/ANLZ0000.DAT.orig").exists())
    _, s60, e60 = analyze.analyze_worker((60, str(p60), str(db.HOME), True))
    check("Analyze on an edited track keeps the grid too", s60 is not None and s60["grid_kept"] and s60["cue_plan"] is None and grid_chunks(60) == before, e60)
    res60 = analyze.analyze_and_store(con, 60, db.HOME)
    check("Analyze (single track) keeps the grid, and its result carries the person's grid for cue planning",
          grid_chunks(60) == before and res60["beats_ms"] == gridedit.read(con, 60)["beats_ms"] and res60["bpm"] == bpm60 and cues(60) == cues60)
    check("an unedited track reports no kept grid", not analyze.analyze_worker((4, con.execute("select path from tracks where id=4").fetchone()[0], str(db.HOME), True))[1]["grid_kept"])

    # ------------------------------------------------------------------ low priority, worker count
    import multiprocessing as mp
    with mp.Pool(1, initializer=analyze._low_priority) as pool:
        nice = pool.apply(os.nice, (0,))
    check("background workers run niced (low priority)", nice >= 10, nice)
    check("at most half the cores", 1 <= reanalysis.default_workers() <= max(1, (os.cpu_count() or 2) // 2))

    con.close()
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":       # worker processes import this file: only the parent runs the test
    main()
    print(f"\n{ok} checks passed, {fail} failed.")
    sys.exit(1 if fail else 0)
