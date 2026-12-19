"""rekordbox round-trip + sync-back (cratedeck/rbwrite.py over the neutral bridge engine).

rekordbox's on-USB format IS export.pdb + ANLZ, so the engine round-trips a rekordbox-sourced library with no encrypted
master.db involved here: seed a rekordbox-style library (hot cues in the rekordbox palette, a loop, a playlist, a grid),
export a CDJ-ready USB, read it back and prove forward integrity (verify), then simulate a CDJ gig edit on the stick and
sync it back NON-DESTRUCTIVELY (rbwrite over syncback): agreeing cues kept once, the gig's new cue added, a moved cue
surfaced as a conflict, nothing lost or duplicated. The direct master.db write stays gated and refuses clearly.
No neural analysis runs (faithful ANLZ templates stand in for the waveform pass). Run: .venv/bin/python tests/rekordbox_roundtrip_test.py"""
import os
import pathlib
import struct
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home

TMP = safe_home.use_temp_home("sl_rbround_")
os.environ["BOOTHPROOF_NO_REVEAL"] = "1"
from cratedeck import anlz, db, exporter, features, rbwrite, serato, serato_tags, syncback, verify
safe_home.verify(db)

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("FAIL:", name, extra, flush=True)


def grid(bpm=126.0, first_ms=200.0, n=200):
    step = 60000.0 / bpm
    beats = [first_ms + i * step for i in range(n)]
    nums = [(i % 4) + 1 for i in range(n)]
    return beats, [bpm] * n, nums


def give_anlz(con, tid):
    d = pathlib.Path(TMP) / "anlz" / str(tid)
    d.mkdir(parents=True, exist_ok=True)
    hdr = b"PMAI" + struct.pack(">II", 28, 0) + struct.pack(">IIII", 1, 0x10000, 0x10000, 0)
    ppth = anlz.ppth_chunk(serato.SERATO_PPTH)       # a non-SpinList placeholder; the exporter re-points it on the stick
    pqtz, pqt2 = serato.grid_chunks(*grid())
    (d / "ANLZ0000.DAT").write_bytes(anlz.build(hdr, [ppth, pqtz, anlz.build_pcob("hot", []), anlz.build_pcob("memory", [])]))
    (d / "ANLZ0000.EXT").write_bytes(anlz.build(hdr, [ppth, anlz.build_pco2("hot", []), anlz.build_pco2("memory", [])] + [pqt2]))
    con.execute("update tracks set anlz=?, analysis_ver=null where id=?", (str(d), tid))
    con.commit()


def add_cue(con, tid, kind, num, start, end=-1, color=-1, comment=""):
    con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)",
                (tid, kind, num, start, end, color, comment))


def edit_stick_hot(extf, new_hot):
    header, chunks = anlz.split(pathlib.Path(extf).read_bytes())
    seen, out = 0, []
    for tag, raw in chunks:
        if tag == b"PCO2":
            if seen == 0:
                raw = anlz.build_pco2("hot", new_hot)
            seen += 1
        out.append(raw)
    pathlib.Path(extf).write_bytes(anlz.build(header, out))


def main():
    con = db.connect()
    # a rekordbox-style library: real sizes (matching is by filename+size), rekordbox-palette hot-cue colours
    tracks = [("/music/alpha.aif", "Alpha", "RB One", 360.0, 7_000_000, 126.0, "8A"),
              ("/music/beta.aif", "Beta", "RB Two", 360.0, 7_500_000, 126.0, "9A")]
    ids = {}
    for path, title, artist, dur, size, bpm, key in tracks:
        cur = con.execute("insert into tracks(path,title,artist,duration,size,bpm,key,analyzed) values(?,?,?,?,?,?,?,1)",
                          (path, title, artist, dur, size, bpm, key))
        ids[title] = cur.lastrowid
    add_cue(con, ids["Alpha"], "hot", 1, 200, color=0xE62828, comment="Intro")
    add_cue(con, ids["Alpha"], "hot", 4, 4000, color=0x305AFF, comment="Drop")
    add_cue(con, ids["Alpha"], "loop", 0, 1000, end=2905, color=0x00E0FF, comment="Tool")
    add_cue(con, ids["Beta"], "hot", 1, 500, color=0x28E214, comment="Vox")
    con.execute("insert into playlists(name,seq) values('Main Set',1)")
    pid = con.execute("select id from playlists where name='Main Set'").fetchone()[0]
    con.execute("insert into playlist_tracks values(?,?,0)", (pid, ids["Alpha"]))
    con.execute("insert into playlist_tracks values(?,?,1)", (pid, ids["Beta"]))
    con.commit()
    for tid in ids.values():
        give_anlz(con, tid)

    usb = pathlib.Path(TMP) / "usb"
    usb.mkdir()
    exporter.export(con, usb, playlist_ids=[pid], copy_audio=False, artwork=False)

    # forward integrity: everything the DJ authored is on the CDJ-ready stick
    rep = verify.verify_export(con, usb, list(ids.values()))
    check("forward: rekordbox library exported with no authored loss", rep["ok"], rep["summary"])
    stick = verify.read_stick(usb)
    sa = next(t for t in stick["tracks"].values() if t["title"] == "Alpha")
    hot = sorted([c for c in sa["cues"] if c["kind"] == "hot"], key=lambda c: c["num"])
    check("forward: hot cues + palette colours + names intact", [(c["num"], c["comment"], c["color"]) for c in hot]
          == [(1, "Intro", 0xE62828), (4, "Drop", 0x305AFF)], [(c["num"], c["comment"], hex(c["color"])) for c in hot])
    check("forward: the beat grid rode along at 126", sa["grid"] and abs(sa["grid"][0][1] - 126.0) < 0.6, sa["grid"][:1])
    cr = {c["name"]: c for c in rep["crates"]}
    check("forward: the playlist exported with its order", cr.get("Main Set", {}).get("order_preserved") and cr["Main Set"]["on_stick"] == 2, cr.get("Main Set"))

    # simulate a CDJ gig edit on the stick: keep Intro, nudge Drop +400 ms, add a new pad
    intro, drop = hot[0], hot[1]
    extf = (usb / sa["analyze_path"].lstrip("/")).with_suffix(".EXT")
    edit_stick_hot(extf, [intro, dict(drop, start_ms=drop["start_ms"] + 400),
                          dict(kind="hot", num=6, start_ms=20000, end_ms=-1, color=0xFF127B, comment="Reload")])

    # sync back toward rekordbox, non-destructively
    plan = rbwrite.writeback_plan(con, usb)
    check("sync-back: framed as the rekordbox direction", plan.get("direction") == "rekordbox", plan.get("direction"))
    tr = next(t for t in plan["tracks"] if t["id"] == ids["Alpha"])
    check("sync-back: the gig's new cue is added", tr["added"] == 1, tr)
    check("sync-back: the nudged cue is a conflict, not overwritten",
          len(tr["conflicts"]) == 1 and tr["conflicts"][0]["num"] == drop["num"], tr["conflicts"])
    back = serato_tags.parse_markers2(bytes.fromhex(tr["markers2_hex"]))
    check("sync-back: the merged cues export cleanly to a Serato payload too (cross-platform)",
          {c["name"] for c in back["cues"]} == {"Intro", "Drop", "Reload"}, [c["name"] for c in back["cues"]])

    before = con.execute("select count(*) from cues where track_id=? and kind='hot'", (ids["Alpha"],)).fetchone()[0]
    res = rbwrite.apply_merge(con, usb, [ids["Alpha"]])
    after = [dict(r) for r in con.execute("select num,start_ms,comment from cues where track_id=? and kind='hot' order by num", (ids["Alpha"],))]
    check("sync-back: apply added exactly the new cue", res["added"] == 1 and len(after) == before + 1, (res, after))
    check("sync-back: the conflicting cue kept its library position", next(c for c in after if c["comment"] == "Drop")["start_ms"] == 4000, after)

    # the master.db write is gated and refuses clearly
    gated = False
    try:
        rbwrite.write_master_db(pathlib.Path(TMP) / "nope.db", plan, enable=True)
    except (PermissionError, NotImplementedError):
        gated = True
    check("gated: direct rekordbox master.db write refuses (flag off or not implemented)", gated and not features.BRIDGE_WRITEBACK)

    print(f"rekordbox round-trip: {ok} ok, {fail} failed", flush=True)
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
