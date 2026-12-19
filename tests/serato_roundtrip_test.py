"""Round-trip integrity: Serato library -> SpinList import -> CDJ USB export -> read the stick back -> assert nothing the
DJ authored was lost (cratedeck/verify.py, the forward half of the Serato<->CDJ bridge).

This is the promise behind "play your Serato library on any club's CDJs": hot cues (with their slot, colour and name),
saved loops, crate names and track order, and the beat grid must all survive onto the stick exactly. The test builds a
synthetic Serato library with the public-format writer (serato_fixtures.py), imports it, gives each track a faithful
ANLZ template (the real export then injects the cues and carries the grid), exports to a stick folder, parses that stick
the way a CDJ would (export.pdb + ANLZ), and diffs it against the library.

No neural analysis runs here (it is not what this test is about and it is slow): the ANLZ templates stand in for the
waveform pass, so the test is fast and deterministic while still exercising the real import, the real export's cue /
grid writing, and the real read-back. WAV + AIFF fixtures need no external encoders.

Run: .venv/bin/python tests/serato_roundtrip_test.py"""
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home

TMP = safe_home.use_temp_home("sl_roundtrip_")
os.environ["BOOTHPROOF_NO_REVEAL"] = "1"
from cratedeck import analyze, anlz, db, exporter, serato, smart, verify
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
    """Stand in for the waveform pass: write a faithful ANLZ template (Serato's grid, empty cue lists, PPTH marking it as
    Serato's) so the real export injects the library's cues and carries the grid, exactly as it does after analysis."""
    d = pathlib.Path(TMP) / "anlz" / str(tid)
    d.mkdir(parents=True, exist_ok=True)
    g = serato.serato_grid_ms(con, tid)
    hdr = b"PMAI" + __import__("struct").pack(">II", 28, 0) + __import__("struct").pack(">IIII", 1, 0x10000, 0x10000, 0)
    ppth = anlz.ppth_chunk(serato.SERATO_PPTH)
    pqtz, pqt2 = serato.grid_chunks(*g) if g else (anlz.ppth_chunk("x"), None)
    dat = anlz.build(hdr, [ppth, pqtz, anlz.build_pcob("hot", []), anlz.build_pcob("memory", [])])
    ext_chunks = [ppth, anlz.build_pco2("hot", []), anlz.build_pco2("memory", [])] + ([pqt2] if pqt2 else [])
    ext = anlz.build(hdr, ext_chunks)
    (d / "ANLZ0000.DAT").write_bytes(dat)
    (d / "ANLZ0000.EXT").write_bytes(ext)
    con.execute("update tracks set anlz=?, analysis_ver=null where id=?", (str(d), tid))
    con.commit()


def main():
    root = pathlib.Path(TMP) / "fx"
    music = root / "Music"
    music.mkdir(parents=True)
    home = root / "Mac" / "_Serato_"
    (home / "Subcrates").mkdir(parents=True)

    bpm, first, dur = 126.0, 0.20, 16.0
    beats = F.steady(bpm, first, dur)
    x = F.kicks(beats, dur)

    # track 1 (WAV): two hot cues with names + colours, one saved loop, a beat grid
    wav_src = root / "a.wav"
    F.make_wav(wav_src, x)
    t1 = music / "alpha.wav"
    cueA_ms, cueB_ms, loop_s, loop_e = int(first * 1000), 4000, 1000, 2935
    m2 = F.markers2(cues=[(0, cueA_ms, 0xCC0000, "Intro"), (3, cueB_ms, 0x0000CC, "Drop")],
                    loops=[(0, loop_s, loop_e, 0x27AAE1, "Tool", True)], color=0xFF9999)
    F.add_id3_chunk_wav(wav_src, t1, F.id3v24({"Serato Markers2": m2, "Serato BeatGrid": F.beatgrid([(first, bpm)])}))

    # track 2 (AIFF): one hot cue, a beat grid
    t2 = music / "beta.aiff"
    F.make_aiff(t2, x, F.id3v24({"Serato Markers2": F.markers2(cues=[(1, 2000, 0x00CC00, "Vox")]),
                                 "Serato BeatGrid": F.beatgrid([(first, bpm)])}))

    rel1, rel2 = str(t1)[1:], str(t2)[1:]
    recs = [{"ttyp": "wav", "pfil": rel1, "tsng": "Alpha", "tart": "DJ A", "tgen": "House", "tbpm": "126.00",
             "tkey": "8A", "tlen": "06:00.00", "uadd": 1640000000},
            {"ttyp": "aiff", "pfil": rel2, "tsng": "Beta", "tart": "DJ B", "tgen": "Techno", "tbpm": "126.00",
             "tkey": "9A", "tlen": "06:00.00", "uadd": 1640000001}]
    (home / "database V2").write_bytes(F.database(recs))
    # a crate with both tracks in order, and a nested sub-crate
    (home / "Subcrates" / "Peak.crate").write_bytes(F.crate([rel1, rel2]))
    (home / "Subcrates" / "Peak%%Closers.crate").write_bytes(F.crate([rel2]))

    con = db.connect()
    st = serato.import_serato(con, libraries=[(home, "/")])
    check("import: 2 tracks, 3 hot cues, 1 loop, 2 grids", (st["tracks"], st["cues"], st["loops"], st["grids"]) == (2, 3, 1, 2), st)

    ids = {r["title"]: r["id"] for r in con.execute("select id,title from tracks")}
    for tid in ids.values():
        give_anlz(con, tid)

    # the library's authored cues (what MUST reach the stick)
    db_cues = {t: [dict(r) for r in con.execute("select kind,num,start_ms,end_ms,color,comment from cues where track_id=? order by kind,num,start_ms", (i,))]
               for t, i in ids.items()}
    alpha_hot = [c for c in db_cues["Alpha"] if c["kind"] == "hot"]
    check("import: colours snapped to the CDJ palette", alpha_hot[0]["color"] == 0xE62828 and alpha_hot[1]["color"] == 0x305AFF,
          [hex(c["color"]) for c in alpha_hot])

    # export to a stick folder
    usb = pathlib.Path(TMP) / "usb"
    usb.mkdir()
    pls = [p[0] for p in con.execute("select id from playlists where coalesce(is_folder,0)=0")]
    res = exporter.export(con, usb, playlist_ids=pls, copy_audio=False, artwork=False)
    check("export: both tracks + analysis written", res["tracks"] == 2 and res["anlz"] >= 2, res)

    # read the stick back the way a CDJ would, and diff against the library
    rep = verify.verify_export(con, usb, list(ids.values()))
    check("ROUND TRIP: no authored cue lost, crates intact", rep["ok"], rep["summary"])
    check("round trip: every track matched on the stick", all(t["matched"] for t in rep["tracks"]), [t for t in rep["tracks"] if not t["matched"]])
    check("round trip: no cue losses reported", rep["summary"]["cue_losses"] == 0, [t["losses"] for t in rep["tracks"] if t["losses"]])
    check("round trip: no grid missing", rep["summary"]["grid_missing"] == 0, rep["summary"])

    # concrete checks straight off the stick (independent of verify's own logic)
    stick = verify.read_stick(usb)
    by_title = {t["title"]: t for t in stick["tracks"].values()}
    sa = by_title.get("Alpha")
    check("stick: Alpha has 2 hot cues + 1 loop", sa and len([c for c in sa["cues"] if c["kind"] == "hot"]) == 2
          and len([c for c in sa["cues"] if c["kind"] == "loop"]) == 1, sa["cues"] if sa else None)
    hot = sorted([c for c in sa["cues"] if c["kind"] == "hot"], key=lambda c: c["num"])
    check("stick: hot-cue slots, names and colours survived", [(c["num"], c["comment"], c["color"]) for c in hot]
          == [(1, "Intro", 0xE62828), (4, "Drop", 0x305AFF)], [(c["num"], c["comment"], hex(c["color"])) for c in hot])
    lp = [c for c in sa["cues"] if c["kind"] == "loop"][0]
    check("stick: loop name + length survived", lp["comment"] == "Tool" and (lp["end_ms"] - lp["start_ms"]) == (loop_e - loop_s),
          (lp["comment"], lp["end_ms"] - lp["start_ms"]))
    check("stick: Alpha has a beat grid at ~126 BPM", sa["grid"] and abs(sa["grid"][0][1] - 126.0) < 0.6, sa["grid"][:2] if sa["grid"] else None)

    # crates
    cr = {c["name"]: c for c in rep["crates"]}
    check("crates: Peak exported with both tracks in order", cr.get("Peak", {}).get("order_preserved") and cr["Peak"]["on_stick"] == 2, cr.get("Peak"))
    check("crates: the nested sub-crate exported with its one track", cr.get("Closers", {}).get("on_stick") == 1, cr.get("Closers"))

    # negative control: a lost cue is actually reported (prove the check has teeth)
    con.execute("delete from cues where track_id=? and kind='hot' and num=1", (ids["Beta"],))
    con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?, 'hot', 7, 99000, -1, ?, 'Phantom')",
                (ids["Beta"], 0x28E214))
    con.commit()
    rep2 = verify.verify_export(con, usb, [ids["Beta"]])
    check("teeth: an authored cue not on the stick is surfaced as a loss", not rep2["ok"] and rep2["summary"]["cue_losses"] >= 1, rep2["summary"])

    print(f"serato round-trip: {ok} ok, {fail} failed", flush=True)
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
