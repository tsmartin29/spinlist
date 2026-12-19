"""1.0.3: hand-set cues on MP3 / AAC move once onto the CDJ's timeline (cratedeck/cueshift.py), on a throwaway library.
  * moved: hot cues set in SpinList's player on MP3 / AAC, by exactly that file's lead (analyze.lead_in);
  * untouched: Rekordbox's cues (checked against a fake Rekordbox database read through the real code path), cues on WAV, automatic
    cues, named / coloured cues, memory cues, cues from a stick's analysis files, and cues that can't be classified (counted by reason);
  * a second run does nothing; a file that was missing is finished later, unless its cue was changed in the meantime;
  * Undo puts back the exact milliseconds; exports carry the new positions; the notice counts the moved cues and says nothing at 0;
  * "Pull back from a drive" having been used makes every candidate unclassifiable.
Run: .venv/bin/python tests/cueshift_test.py"""
import os, pathlib, shutil, struct, subprocess, sys, wave
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)


def main():
    import numpy as np
    import safe_home
    TMP = safe_home.use_temp_home("sl_cueshift_")
    from cratedeck import analyze, anlz, autocue, cueshift, db, exporter, reanalysis
    safe_home.verify(db)
    import autocue_test as A

    music = TMP / "music"; music.mkdir()
    x, _ = A.make(126, .3, [("intro", 8), ("groove", 16), ("breakdown", 8), ("build", 8), ("drop", 16), ("outro", 8)], 2)
    src = music / "src.wav"                                   # 44.1 kHz like real music, so the AAC lead is the familiar 2112 samples
    with wave.open(str(src), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(44100); w.writeframes((np.clip(np.repeat(x, 2), -1, 1) * 32767).astype("<i2").tobytes())
    def m4a(name):
        f = music / name; subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", "-b", "128000", str(src), str(f)], check=True); return f
    def wavcopy(name):
        f = music / name; shutil.copy(src, f); return f
    mp3 = None
    if shutil.which("ffmpeg"):
        mp3 = music / "t8.mp3"
        if subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-c:a", "libmp3lame", "-b:a", "320k", str(mp3)]).returncode != 0:
            mp3 = None

    con = db.connect()
    def track(tid, path, rb_id=None):
        con.execute("insert into tracks(id,path,title,rb_id,size,created,updated) values(?,?,?,?,1,1,1)", (tid, str(path), f"t{tid}", rb_id))
    def cue(tid, kind, num, ms, color=-1, comment="", end=-1):
        return con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)", (tid, kind, num, ms, end, color, comment)).lastrowid
    def ms_of(cid):
        r = con.execute("select start_ms from cues where id=?", (cid,)).fetchone(); return r[0] if r else None

    # T1: AAC analysed by SpinList: the player's cue moves; automatic, named, coloured and memory cues stay
    track(1, m4a("t1.m4a")); analyze.analyze_and_store(con, 1, db.HOME)
    con.execute("delete from cues where track_id=1")
    c1 = cue(1, "hot", 1, 10000); c1b = cue(1, "hot", 2, 61234)
    keep1 = [cue(1, "hot", 5, 20000, autocue.COLORS[5], autocue.PREFIX + "Drop"), cue(1, "hot", 3, 30000, -1, "my drop"),
             cue(1, "hot", 4, 40000, 0x00FF00, ""), cue(1, "memory", 0, 50000), cue(1, "loop", 0, 52000, -1, "", 54000)]
    # T2: WAV: no timing difference
    track(2, wavcopy("t2.wav")); c2 = cue(2, "hot", 1, 10000)
    # T3: imported from Rekordbox: its Rekordbox cue (default colour) stays, a cue set here on another pad moves
    track(3, m4a("t3.m4a"), "100"); c3rb = cue(3, "hot", 1, 5000, 0xFF0017, ""); c3 = cue(3, "hot", 2, 20000)
    # T4: Rekordbox cue with its own colour (comes in without one): stays; another colourless cue on that track can't be told apart
    track(4, m4a("t4.m4a"), "101"); c4rb = cue(4, "hot", 1, 7000); c4 = cue(4, "hot", 3, 30000)
    # T5: imported, but the track is no longer in Rekordbox: unclassifiable
    track(5, m4a("t5.m4a"), "102"); c5 = cue(5, "hot", 1, 9000)
    # T6: player cue on an AAC file that is missing for now
    f6 = m4a("t6.m4a"); track(6, f6); c6 = cue(6, "hot", 1, 11000); c6b = cue(6, "hot", 2, 12000)
    os.rename(f6, TMP / "t6_away.m4a")
    # T7: adopted from a stick: its cue is in the analysis files' cue list
    track(7, m4a("t7.m4a")); d7 = db.HOME / "anlz" / "7"; d7.mkdir(parents=True)
    hdr = b"PMAI" + struct.pack(">II", 28, 0) + struct.pack(">IIII", 1, 0x10000, 0x10000, 0)
    (d7 / "ANLZ0000.EXT").write_bytes(anlz.build(hdr, [anlz.ppth_chunk("/Contents/x.m4a"), anlz.build_pco2("hot", [dict(kind="hot", num=1, start_ms=8000, end_ms=-1, color=-1, comment="")])]))
    con.execute("update tracks set anlz=? where id=7", (str(d7),)); c7 = cue(7, "hot", 1, 8000)
    # T8: MP3 (when ffmpeg is here to make one)
    c8 = None
    if mp3:
        track(8, mp3); c8 = cue(8, "hot", 1, 15000)
    con.commit()
    before = {r["id"]: r["start_ms"] for r in con.execute("select id, start_ms from cues")}

    # a fake Rekordbox database, read through cueshift.rekordbox_cues' shape: {content id: [(slot, ms, colour)]}
    loads = []
    def fake_rb():
        loads.append(1)
        return {"100": [(1, 5000, None)], "101": [(1, 7000, 5)], "999": []}
    lead_aac = analyze.lead_in(music / "t1.m4a") * 1000
    check(f"the AAC lead is the priming ({lead_aac:.2f} ms)", abs(lead_aac - 2112 / 44.1) < .05, lead_aac)

    rec = cueshift.run(con, rb_loader=fake_rb)
    moved = {it["sig"][0]: it for it in rec["items"]}
    exp = lambda cid, lead: int(round(before[cid] + lead))
    check("the player's cues on the AAC track moved by exactly its lead", ms_of(c1) == exp(c1, lead_aac) and ms_of(c1b) == exp(c1b, lead_aac), (ms_of(c1), ms_of(c1b)))
    check("automatic, named, coloured, memory and loop cues untouched", all(ms_of(c) == before[c] for c in keep1))
    check("WAV cue untouched", ms_of(c2) == before[c2])
    check("Rekordbox's own cue untouched", ms_of(c3rb) == before[c3rb] and ms_of(c4rb) == before[c4rb])
    check("a cue set here on an imported track (Rekordbox has nothing on that pad) moved", ms_of(c3) == exp(c3, lead_aac), ms_of(c3))
    check("unclassifiable cues left alone (own-colour Rekordbox track; track gone from Rekordbox)", ms_of(c4) == before[c4] and ms_of(c5) == before[c5])
    check("cue from a stick's analysis files untouched", ms_of(c7) == before[c7])
    check("cues on a missing file wait", ms_of(c6) == before[c6] and len(rec["wait"]) == 2, rec["wait"])
    if c8:
        lead_mp3 = analyze.lead_in(mp3) * 1000
        check(f"the MP3's player cue moved by its lead ({lead_mp3:.2f} ms)", ms_of(c8) == exp(c8, lead_mp3) and lead_mp3 > 10, ms_of(c8))
    n_expect = 3 + (1 if c8 else 0)
    moved_ids = [c1, c1b, c3] + ([c8] if c8 else [])
    check(f"{n_expect} cues recorded with their original and new positions", sorted((it["old_ms"], it["new_ms"]) for it in rec["items"]) == sorted((before[c], ms_of(c)) for c in moved_ids), rec["items"])
    L = rec["left"]
    check("left-alone cues counted by reason", L.get("not MP3/AAC (no timing difference)") == 1 and L.get("automatic cue (redone by the re-analysis)") == 1
          and L.get("Rekordbox's cue (it is in Rekordbox's database)") == 1 and L.get("in the cue list of the track's analysis files (from a USB or Rekordbox)") == 1
          and sum(v for k, v in L.items() if k.startswith("unclear")) == 2 and L.get("not a cue the player makes (named, coloured, memory cue or loop): Rekordbox, a USB or a CDJ", 0) == 5, L)
    check("Rekordbox's database was read once, only because imported tracks needed it", len(loads) == 1)

    # exports carry the new positions
    item = dict(track_id=1, anlz_src=str(db.HOME / "anlz" / "1"), dev_path="/Contents/A/B/t1.m4a")
    files = exporter.make_anlz_files(con, item)
    hot = {q["hot_cue"]: q["time"] for q in anlz.parse_cues_ext(files["EXT"]) if q["list"] == "hot"}
    check("the exported analysis carries the moved cues", hot.get(1) == ms_of(c1) and hot.get(2) == ms_of(c1b), hot)

    # the notice: one message once the re-analysis has finished
    reanalysis.run_pass(con, db.HOME, workers=1)
    nt = reanalysis.notice(con)
    check("Help offers the Undo while moved cues are there", reanalysis.status(con)["cue_undo"] == n_expect)
    check("notice counts the moved cues and offers Undo", nt and nt["cues"] == n_expect and nt["undo"] and f"{n_expect} cues you set on MP3/AAC tracks moved" in nt["text"] and "export" in nt["text"], nt)

    # the permanent Undo (Help): still offered after the notice is dismissed
    reanalysis.mark_seen(con)
    check("after the notice is dismissed, Help still offers the Undo (status.cue_undo)", reanalysis.notice(con) is None and reanalysis.status(con)["cue_undo"] == n_expect, reanalysis.status(con).get("cue_undo"))

    # second run: nothing new; the missing file is finished later, but not a cue changed in the meantime
    snap = {r["id"]: r["start_ms"] for r in con.execute("select id, start_ms from cues")}
    rec2 = cueshift.run(con, rb_loader=fake_rb)
    check("running again moves nothing while the file is still missing", {r["id"]: r["start_ms"] for r in con.execute("select id, start_ms from cues")} == snap and len(rec2["items"]) == n_expect)
    con.execute("update cues set start_ms=12500 where id=?", (c6b,)); con.commit()          # set again in the 1.0.3 player meanwhile
    os.rename(TMP / "t6_away.m4a", f6)
    rec3 = cueshift.run(con, rb_loader=fake_rb)
    check("the returned file's untouched cue moves; the one set again in 1.0.3 doesn't", ms_of(c6) == exp(c6, lead_aac) and ms_of(c6b) == 12500 and len(rec3["items"]) == n_expect + 1 and rec3["wait"] == [], (ms_of(c6), ms_of(c6b)))
    snap = {r["id"]: r["start_ms"] for r in con.execute("select id, start_ms from cues")}
    cueshift.run(con, rb_loader=fake_rb); cueshift.run(con, rb_loader=fake_rb)
    check("further runs do nothing", {r["id"]: r["start_ms"] for r in con.execute("select id, start_ms from cues")} == snap)

    # undo: exact milliseconds back; a cue changed since the move stays as the person left it
    con.execute("update cues set start_ms=99999 where id=?", (c3,)); con.commit()
    u = cueshift.undo(con)
    back = all(ms_of(c) == before[c] for c in (c1, c1b, c6) + ((c8,) if c8 else ()))
    check("Undo puts every moved cue back to the exact millisecond", back and u["restored"] == n_expect and u["changed_since"] == 1, (u, [(ms_of(c), before[c]) for c in (c1, c1b, c6)]))
    check("a cue changed after the move is left as the person set it", ms_of(c3) == 99999)
    check("the Help Undo disappears once used", reanalysis.status(con)["cue_undo"] == 0)
    check("everything else untouched by Undo", all(ms_of(c) == before[c] for c in keep1 + [c2, c3rb, c4rb, c4, c5, c7]) and ms_of(c6b) == 12500)
    check("after Undo nothing moves again and the notice has no cue part", cueshift.run(con, rb_loader=fake_rb)["state"] == "undone" and ms_of(c1) == before[c1] and cueshift.notice_text(con) is None)
    check("a second Undo does nothing", cueshift.undo(con) == dict(restored=0, changed_since=0))

    # nothing to move: no cue part in the notice at all
    con.execute("delete from settings where k=?", (cueshift.KEY,)); con.execute("delete from cues where comment='' and color=-1 and kind='hot'"); con.commit()
    r0 = cueshift.run(con, rb_loader=fake_rb)
    check("with 0 cues to move the notice says nothing about cues", r0["items"] == [] and cueshift.notice_text(con) is None)

    # "Pull back from a drive" used: a CDJ cue looks like a player cue, so nothing can be classified as the player's
    con.execute("delete from settings where k=?", (cueshift.KEY,)); cp = cue(1, "hot", 7, 70000); con.commit()
    (db.HOME / "backups").mkdir(exist_ok=True); (db.HOME / "backups" / "20261001-120000-before-pull-back.db").write_bytes(b"")
    cl = cueshift.classify(con, rb_loader=fake_rb)
    check("after a pull-back, candidates are left as unclassifiable", not cl["move"] and cl["leave"].get("unclear: Pull back from a drive was used, so it may be a CDJ cue") == 1, cl["leave"])
    con.close()


if __name__ == "__main__":
    main()
    print(f"\n{ok} checks passed, {fail} failed.")
    sys.exit(1 if fail else 0)
