"""Reverse sync (cratedeck/syncback.py): a gig's CDJ-side cue edits are merged back, not clobbered.

Serato -> import -> export to a stick -> SIMULATE a CDJ gig edit on the stick (a cue nudged, a new cue dropped, one cue
left as it was) -> syncback.plan. Asserts the merge keeps the agreeing cue once, adds the gig's new cue, SURFACES the
moved cue as a conflict (never overwriting it), and produces a Serato Markers2 payload the real reader reads back. Then
apply_merge adds only the new cue to the library and leaves the conflicting one for the person to resolve.
Run: .venv/bin/python tests/syncback_test.py"""
import os
import pathlib
import struct
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home

TMP = safe_home.use_temp_home("sl_syncback_")
os.environ["BOOTHPROOF_NO_REVEAL"] = "1"
from cratedeck import anlz, db, exporter, serato, serato_tags, syncback, verify
safe_home.verify(db)
import serato_fixtures as F

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("FAIL:", name, extra, flush=True)


def give_anlz(con, tid):
    d = pathlib.Path(TMP) / "anlz" / str(tid)
    d.mkdir(parents=True, exist_ok=True)
    g = serato.serato_grid_ms(con, tid)
    hdr = b"PMAI" + struct.pack(">II", 28, 0) + struct.pack(">IIII", 1, 0x10000, 0x10000, 0)
    ppth = anlz.ppth_chunk(serato.SERATO_PPTH)
    pqtz, pqt2 = serato.grid_chunks(*g)
    (d / "ANLZ0000.DAT").write_bytes(anlz.build(hdr, [ppth, pqtz, anlz.build_pcob("hot", []), anlz.build_pcob("memory", [])]))
    (d / "ANLZ0000.EXT").write_bytes(anlz.build(hdr, [ppth, anlz.build_pco2("hot", []), anlz.build_pco2("memory", [])] + ([pqt2] if pqt2 else [])))
    con.execute("update tracks set anlz=?, analysis_ver=null where id=?", (str(d), tid))
    con.commit()


def edit_stick_hot(extf, new_hot):
    """Rewrite the first (hot) PCO2 list of a stick EXT, as if a CDJ saved cue edits onto the USB."""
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
    root = pathlib.Path(TMP) / "fx"
    music = root / "Music"
    music.mkdir(parents=True)
    home = root / "Mac" / "_Serato_"
    (home / "Subcrates").mkdir(parents=True)
    bpm, first, dur = 126.0, 0.20, 16.0
    x = F.kicks(F.steady(bpm, first, dur), dur)
    wav_src = root / "a.wav"
    F.make_wav(wav_src, x)
    t1 = music / "alpha.wav"
    m2 = F.markers2(cues=[(0, 250, 0xCC0000, "Intro"), (3, 4000, 0x0000CC, "Drop")],
                    loops=[(0, 1000, 2935, 0x27AAE1, "Tool", True)], color=0xFF9999)
    F.add_id3_chunk_wav(wav_src, t1, F.id3v24({"Serato Markers2": m2, "Serato BeatGrid": F.beatgrid([(first, bpm)])}))
    rel1 = str(t1)[1:]
    (home / "database V2").write_bytes(F.database([{"ttyp": "wav", "pfil": rel1, "tsng": "Alpha", "tart": "DJ A",
                                                    "tgen": "House", "tbpm": "126.00", "tkey": "8A", "tlen": "06:00.00", "uadd": 1640000000}]))
    (home / "Subcrates" / "Set.crate").write_bytes(F.crate([rel1]))

    con = db.connect()
    serato.import_serato(con, libraries=[(home, "/")])
    tid = con.execute("select id from tracks").fetchone()[0]
    give_anlz(con, tid)
    usb = pathlib.Path(TMP) / "usb"
    usb.mkdir()
    exporter.export(con, usb, playlist_ids=[p[0] for p in con.execute("select id from playlists where coalesce(is_folder,0)=0")],
                    copy_audio=False, artwork=False)

    # what the DJ took to the gig (authored, straight off the stick)
    stick = verify.read_stick(usb)
    sa = next(t for t in stick["tracks"].values() if t["title"] == "Alpha")
    base_hot = sorted([c for c in sa["cues"] if c["kind"] == "hot"], key=lambda c: c["num"])
    intro, drop = base_hot[0], base_hot[1]

    # simulate the gig: keep Intro as it was, nudge Drop +500 ms, drop a brand-new cue on a free pad
    moved_drop = dict(drop, start_ms=drop["start_ms"] + 500)
    new_cue = dict(kind="hot", num=5, start_ms=12000, end_ms=-1, color=0x28E214, comment="Loop Pt")
    extf = (usb / sa["analyze_path"].lstrip("/")).with_suffix(".EXT")
    edit_stick_hot(extf, [intro, moved_drop, new_cue])

    pl = syncback.plan(con, usb)
    check("plan: the edited track shows up", pl["summary"]["tracks"] == 1 and pl["tracks"][0]["id"] == tid, pl["summary"])
    tr = pl["tracks"][0]
    check("plan: the gig's new cue is added", tr["added"] == 1, tr["added"])
    check("plan: the nudged cue is a conflict (position), not overwritten",
          len(tr["conflicts"]) == 1 and tr["conflicts"][0]["num"] == drop["num"] and "position" in tr["conflicts"][0]["changed"], tr["conflicts"])
    merged_slots = sorted((c["num"], c["comment"]) for c in tr["merged"] if c["kind"] == "hot")
    check("plan: merge keeps Intro + Drop (base) + the new cue, none duplicated",
          merged_slots == [(intro["num"], "Intro"), (drop["num"], "Drop"), (5, "Loop Pt")], merged_slots)
    check("plan: the loop that agrees is kept once", sum(1 for c in tr["merged"] if c["kind"] == "loop") == 1, tr["merged"])
    # the conflicting slot keeps its library position in the auto-merge
    check("plan: conflicting cue keeps the library position until resolved",
          next(c for c in tr["merged"] if c["kind"] == "hot" and c["num"] == drop["num"])["start_ms"] == drop["start_ms"], tr["merged"])

    # the Serato payload reads back with the merged authored cues
    back = serato_tags.parse_markers2(bytes.fromhex(tr["markers2_hex"]))
    check("plan: Serato Markers2 payload reads back with the merged cues",
          {c["name"] for c in back["cues"]} == {"Intro", "Drop", "Loop Pt"}, [c["name"] for c in back["cues"]])

    # apply the safe merge: only the new cue is added, the conflict is left alone
    before = con.execute("select count(*) from cues where track_id=? and kind='hot'", (tid,)).fetchone()[0]
    res = syncback.apply_merge(con, usb, [tid])
    after_hot = [dict(r) for r in con.execute("select num,start_ms,comment from cues where track_id=? and kind='hot' order by num", (tid,))]
    check("apply: exactly the new cue was added", res["added"] == 1 and len(after_hot) == before + 1, (res, after_hot))
    check("apply: the conflicting cue was NOT overwritten in the library",
          next(c for c in after_hot if c["comment"] == "Drop")["start_ms"] == drop["start_ms"], after_hot)
    check("apply: the new cue landed on the library", any(c["comment"] == "Loop Pt" for c in after_hot), after_hot)

    grid_snap()

    print(f"syncback (reverse merge + grid snap): {ok} ok, {fail} failed", flush=True)
    sys.exit(1 if fail else 0)




def grid_snap():
    """snap_authored_to_grid: DERIVED reconciliation to our own grid, authored cues snapped within tolerance only."""
    from cratedeck import db as _db, syncback as _sb
    con = _db.connect(pathlib.Path(TMP) / "snap.db")
    con.execute("insert into tracks(path,title) values('/x/s.wav','S')")
    tid = con.execute("select id from tracks").fetchone()[0]
    beats = [i * 500.0 for i in range(40)]            # our analysis grid, a beat every 500 ms
    con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,'hot',1,1007,-1,255,'Intro')", (tid,))   # 7 ms off -> snaps
    con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,'hot',2,1120,-1,255,'Offbeat')", (tid,))  # 120 ms off -> kept
    con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,'loop',0,2008,4011,255,'Tool')", (tid,))  # both ends snap
    con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,'memory',0,3007,-1,-1,'Auto · Drop')", (tid,))  # derived -> untouched
    con.commit()
    r = _sb.snap_authored_to_grid(con, tid, beats)
    got = {c["comment"]: (c["start_ms"], c["end_ms"]) for c in (dict(x) for x in con.execute("select start_ms,end_ms,comment from cues where track_id=?", (tid,)))}
    check("snap: a cue within tolerance moves onto the beat", got["Intro"][0] == 1000, got["Intro"])
    check("snap: a deliberate off-beat cue is never moved", got["Offbeat"][0] == 1120, got["Offbeat"])
    check("snap: a loop's start and end both snap", got["Tool"] == (2000, 4000), got["Tool"])
    check("snap: a derived auto cue is left for the grid to rebuild", got["Auto · Drop"][0] == 3007, got["Auto · Drop"])
    check("snap: the report lists only what moved", len(r["moved"]) == 2 and r["snapped"] == 2, r)


if __name__ == "__main__":
    main()
