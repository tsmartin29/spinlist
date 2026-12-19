"""CDJ parity (1.0.3): what SpinList puts on a stick for a track it analysed must look like what it puts there for a Rekordbox-analysed
track, in the databases and in the analysis files, or a CDJ-3000 may treat the track as unanalysed (no grid, no cues, slow blue waveform).

  A. Databases: export.pdb and exportLibrary.db rows for a SpinList-analysed and a Rekordbox-analysed track carry the same constants
     (analysis flags, bitmasks, u-fields), and each row's analysis path is the folder the exporter wrote, holding that track's own files.
  B. Files, against Rekordbox's own files for the same audio (your library, read-only copies, when present; otherwise against
     the values recorded from it on 8 Oct 2026): same files, same chunk order (PSSI and PVDI aside: not built yet), every fixed
     header field identical, PMAI header identical, value ranges within Rekordbox's, entry counts equal to Rekordbox's.
  C. Stale files: a folder never keeps another track's analysis (export A+B then B alone; files planted in the folder; add mode),
     and a track keeps the same folder across exports.
Run: .venv/bin/python tests/cdj_anlz_parity_test.py"""
import os, pathlib, shutil, struct, sys, types
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)

# Recorded from 25 Rekordbox-analysed tracks in a real library (8 Oct 2026): chunk order and every fixed header field
RB_ORDER = {"DAT": ["PPTH", "PVBR", "PQTZ", "PWAV", "PWV2", "PCOB", "PCOB"],
            "EXT": ["PPTH", "PWV3", "PCOB", "PCOB", "PCO2", "PCO2", "PQT2", "PWV5", "PWV4", "PSSI"],
            "2EX": ["PPTH", "PWV7", "PWV6", "PWVC", "PVDI"]}
NOT_BUILT = {"PSSI", "PVDI"}          # Rekordbox-only chunks SpinList does not write (format not known well enough; PQT2 is written since 1.0.8)
PMAI = bytes.fromhex("00000001000100000001000000000000")       # bytes 12-27 of every Rekordbox ANLZ file
FIXED = {   # tag: [(offset, size, name, value)] after the 12-byte chunk header; None = per-track count
    "PPTH": [(4, 4, "len_header", 16)], "PVBR": [(4, 4, "len_header", 16), (12, 4, "unknown1", 0)],
    "PQTZ": [(4, 4, "len_header", 24), (12, 4, "unknown1", 0), (16, 4, "unknown2", 0x80000)],
    "PWAV": [(4, 4, "len_header", 20), (12, 4, "len_preview", 400), (16, 4, "unknown", 0x10000)],
    "PWV2": [(4, 4, "len_header", 20), (12, 4, "len_preview", 100), (16, 4, "unknown", 0x10000)],
    "PCOB": [(4, 4, "len_header", 24), (16, 2, "unknown", 0)],
    "PCO2": [(4, 4, "len_header", 20), (18, 2, "unknown", 0)],
    "PWV3": [(4, 4, "len_header", 24), (12, 4, "len_entry_bytes", 1), (20, 4, "unknown", 0x960000)],
    "PWV5": [(4, 4, "len_header", 24), (12, 4, "len_entry_bytes", 2), (20, 4, "unknown", 0x960305)],
    "PWV4": [(4, 4, "len_header", 24), (12, 4, "len_entry_bytes", 6), (16, 4, "len_entries", 1200), (20, 4, "unknown", 0)],
    "PWV7": [(4, 4, "len_header", 24), (12, 4, "len_entry_bytes", 3), (20, 4, "unknown", 0x960000)],
    "PWV6": [(4, 4, "len_header", 20), (12, 4, "len_entry_bytes", 3), (16, 4, "len_entries", 1200)],
    "PWVC": [(4, 4, "len_header", 14), (8, 4, "len_tag", 20), (12, 2, "unknown", 0)],
}


def chunk_list(b):
    from cratedeck import anlz
    return [(t.decode(), b[o:o + l], h) for t, o, h, l in anlz.iter_chunks(b)]


def field(raw, off, size):
    return int.from_bytes(raw[off:off + size], "big")


def ranges(tag, raw, h):
    import numpy as np
    p = np.frombuffer(raw[h:], np.uint8)
    if tag == "PWAV": return dict(height=int((p & 31).max()), white=int((p >> 5).max()))
    if tag == "PWV2": return dict(height=int(p.max()))
    if tag == "PWV3": return dict(height=int((p & 31).max()), white=int((p >> 5).max()))
    if tag == "PWV5":
        v = np.frombuffer(raw[h:], ">u2"); return dict(low2=int((v & 3).max()))
    if tag in ("PWV6", "PWV7"): return dict(top=int(p.max()))
    if tag == "PWV4":
        a = p.reshape(-1, 6); return dict(top=int(np.delete(a, 1, 1).max()), b1low=int((a[:, 1] & 127).max()))
    return {}
LIMITS = {"PWAV": dict(height=31, white=7), "PWV2": dict(height=15), "PWV3": dict(height=31, white=7), "PWV5": dict(low2=0),
          "PWV6": dict(top=127), "PWV7": dict(top=127), "PWV4": dict(top=127, b1low=127)}


def check_files(label, ours, rb=None):
    """ours / rb: {ext: bytes} as the exporter writes them for the stick."""
    for ext in ("DAT", "EXT", "2EX"):
        check(f"{label}: {ext} written", ext in ours, sorted(ours))
        if ext not in ours:
            continue
        b = ours[ext]
        check(f"{label}: {ext} PMAI header like Rekordbox's", b[:4] == b"PMAI" and field(b, 4, 4) == 28 and field(b, 8, 4) == len(b) and b[12:28] == PMAI, b[:28].hex())
        tags = [t for t, _, _ in chunk_list(b)]
        want = [t for t in RB_ORDER[ext] if t not in NOT_BUILT]
        check(f"{label}: {ext} chunk order like Rekordbox's ({' '.join(tags)})", tags == want, (tags, want))
        bad = []
        for tag, raw, h in chunk_list(b):
            for off, size, name, val in FIXED.get(tag, []):
                if field(raw, off, size) != val:
                    bad.append((tag, name, field(raw, off, size), val))
            for k, v in ranges(tag, raw, h).items():
                if v > LIMITS[tag][k]:
                    bad.append((tag, k, v, LIMITS[tag][k]))
        check(f"{label}: {ext} every fixed header field and value range as Rekordbox writes them", not bad, bad)
        if rb and ext in rb:
            R = rb[ext]
            check(f"{label}: {ext} PMAI bytes 12-27 identical to Rekordbox's file", R[12:28] == b[12:28])
            rc = {t: (raw, h) for t, raw, h in chunk_list(R)}
            diffs = []
            for tag, raw, h in chunk_list(b):
                if tag not in rc:
                    diffs.append((tag, "missing in Rekordbox's")); continue
                r_raw, r_h = rc[tag]
                if r_h != h: diffs.append((tag, "len_header", h, r_h))
                for off, size, name, _v in FIXED.get(tag, []):
                    if name in ("len_entries",) and tag in ("PWV3", "PWV5", "PWV7"): continue
                    if field(raw, off, size) != field(r_raw, off, size): diffs.append((tag, name, field(raw, off, size), field(r_raw, off, size)))
                if tag in ("PWV3", "PWV5", "PWV7") and field(raw, 16, 4) != field(r_raw, 16, 4):
                    diffs.append((tag, "entries", field(raw, 16, 4), field(r_raw, 16, 4)))
                if tag == "PPTH" and raw != r_raw: diffs.append(("PPTH", "bytes"))
            missing = [t for t in rc if t not in {x for x, _, _ in chunk_list(b)} and t not in NOT_BUILT]
            check(f"{label}: {ext} field by field against Rekordbox's file for the same audio", not diffs and not missing, (diffs, missing))


def main():
    import numpy as np
    import safe_home
    TMP = safe_home.use_temp_home("sl_parity_")
    from cratedeck import analyze, anlz, db, exporter, importer, onelib, usbadd
    from cratedeck.pdb import Pdb
    safe_home.verify(db)
    import autocue_test as A

    # ---------------------------------------------------------------- a throwaway library: SpinList-analysed tracks and one Rekordbox import
    music = TMP / "music"; music.mkdir()
    con = db.connect()
    def song(name, bpm, seed):
        x, _ = A.make(bpm, .25, [("intro", 8), ("groove", 16), ("breakdown", 8), ("drop", 16), ("outro", 8)], seed)
        p = music / f"{name}.wav"; A.wav(p, x); return p
    S = []
    for i, (name, bpm) in enumerate((("SpinList A", 124), ("SpinList B", 126), ("SpinList C", 128)), 1):
        p = song(name, bpm, i)
        con.execute("insert into tracks(path,title,artist,size,file_type,sample_rate,bit_depth,bitrate,duration,date_added,created,updated) values(?,?,?,?,11,22050,16,352,?,?,1,1)",
                    (str(p), name, "Test", p.stat().st_size, 120.0, "2026-10-08"))
        S.append(con.execute("select last_insert_rowid()").fetchone()[0])
    con.commit()
    for t in S:
        analyze.analyze_and_store(con, t, db.HOME)
    # a Rekordbox import through the real importer (fake reader), with Rekordbox-style files
    rbp = song("Rekordbox R", 125, 9)
    share = TMP / "share" / "PIONEER" / "USBANLZ" / "P001"; share.mkdir(parents=True)
    files = analyze.build_anlz(analyze.analyze(str(rbp)), str(rbp))
    for ext, data in files.items():
        (share / f"ANLZ0000.{ext}").write_bytes(data)
    class O(types.SimpleNamespace):
        def __getattr__(self, k): return None
    tr = O(ID=7, FolderPath=str(rbp), FileType=11, Title="Rekordbox R", Artist=O(Name="Test"), BPM=12500, Length=120, AnalysisDataPath="/PIONEER/USBANLZ/P001/ANLZ0000.DAT",
           FileSize=rbp.stat().st_size, SampleRate=22050, BitDepth=16, BitRate=352, StockDate="2026-10-08")
    class RB:
        def __init__(self, path): pass
        def get_cue(self): return O(all=lambda: [O(ContentID=7, Kind=1, InMsec=4000, OutMsec=-1, Color=None, Comment="")])
        def get_content(self): return O(all=lambda: [tr])
        def get_playlist(self): return O(all=lambda: [])
        def get_playlist_songs(self): return O(all=lambda: [])
        def close(self): pass
    sys.modules["pyrekordbox"] = types.SimpleNamespace(Rekordbox6Database=RB)
    (TMP / "master.db").write_bytes(b"x")
    importer.import_rekordbox(con, master_db=TMP / "master.db", share=TMP / "share")
    R = con.execute("select id from tracks where rb_id='7'").fetchone()[0]
    # a track with 1.0.2-style files (no 2EX), added after the import so it comes after R in an export: the stale-file repro
    p = song("Old SpinList D", 127, 4)
    con.execute("insert into tracks(path,title,artist,size,file_type,sample_rate,bit_depth,bitrate,duration,date_added,created,updated) values(?,?,?,?,11,22050,16,352,120.0,'2026-10-08',1,1)",
                (str(p), "Old SpinList D", "Test", p.stat().st_size))
    Dt = con.execute("select last_insert_rowid()").fetchone()[0]; con.commit()
    analyze.analyze_and_store(con, Dt, db.HOME); (db.HOME / "anlz" / str(Dt) / "ANLZ0000.2EX").unlink()

    # ---------------------------------------------------------------- A. databases
    stick = TMP / "stick"; stick.mkdir()
    exporter.export(con, stick, track_ids=[S[0], R], copy_audio=True, artwork=False)
    P = {t["title"]: t for t in Pdb(str(stick / "PIONEER/rekordbox/export.pdb")).tracks()}
    O1 = {o["title"]: o for o in onelib.read_all(stick / "PIONEER/rekordbox/exportLibrary.db")["content"]}
    per_track = {"id", "title", "filename", "file_path", "file_size", "analyze_path", "h14", "index_shift", "tempo", "duration", "key_id", "date_added",
                 "artist_id", "bitrate", "sample_rate", "sample_depth"}
    a, b = P["SpinList A"], P["Rekordbox R"]
    diff = {k: (a[k], b[k]) for k in a if k not in per_track and a[k] != b.get(k)}
    check("export.pdb: a SpinList-analysed row carries the same constants as a Rekordbox-analysed row", not diff, diff)
    oa, ob = O1["SpinList A"], O1["Rekordbox R"]
    per_ol = {"content_id", "title", "path", "fileName", "fileSize", "analysisDataFilePath", "bpmx100", "length", "key_id", "dateAdded", "dateCreated",
              "artist_id_artist", "bitrate", "samplingRate", "bitDepth", "masterContentId"}    # masterContentId == the PDB row's 0x14 (per track)
    diff = {k: (oa[k], ob[k]) for k in oa if k not in per_ol and oa[k] != ob.get(k)}
    check("exportLibrary.db: same constants for both kinds (analysedBits, contentLink, flags...)", not diff, diff)
    for t in (a, b):
        d = stick / t["analyze_path"].lstrip("/")
        own = {e: anlz.get_path(d.with_suffix("." + e).read_bytes()) for e in ("DAT", "EXT", "2EX") if d.with_suffix("." + e).exists()}
        check(f"{t['title']}: the row's analysis folder holds DAT, EXT and 2EX, all for this track", set(own) == {"DAT", "EXT", "2EX"} and set(own.values()) == {t["file_path"]}, own)
        check(f"{t['title']}: exportLibrary.db points at the same analysis file", O1[t["title"]]["analysisDataFilePath"] == t["analyze_path"])
        check(f"{t['title']}: the analysis file is where the stick's own database says, under PIONEER/USBANLZ", t["analyze_path"].startswith("/PIONEER/USBANLZ/P") and d.exists())
        check(f"{t['title']}: the analysis folder is the one a CDJ computes from the audio path (path hash)",
              str(pathlib.PurePosixPath(t["analyze_path"]).parent) == exporter.anlz_dir_for(t["file_path"]), (t["analyze_path"], t["file_path"]))
        check(f"{t['title']}: OneLibrary masterContentId equals the PDB row's content id", O1[t["title"]]["masterContentId"] == t["h14"])

    # ---------------------------------------------------------------- B. files
    dev = "/Contents/Test/Album/x.wav"
    for t in S:
        check(f"SpinList track {t}: its new files are still recognised as SpinList's own (the re-analysis must never mistake them for Rekordbox's)",
              analyze.is_own_analysis(db.HOME / "anlz" / str(t)))
        check_files(f"SpinList track {t}", exporter.make_anlz_files(con, dict(track_id=t, anlz_src=str(db.HOME / "anlz" / str(t)), dev_path=dev)))
    real = safe_home.copy_real_library(TMP)
    if real is None:
        print("(no real library on this Mac: files checked against the recorded Rekordbox values only)")
    else:
        rc = db.connect(real)
        ids = [r["id"] for r in rc.execute("select id, path from tracks where rb_id is not null and anlz is not null order by id")
               if os.path.exists(r["path"]) and pathlib.Path(r["path"]).suffix.lower() in (".wav", ".aif", ".aiff")][:6]
        safe_home.copy_analysis(rc, ids, TMP / "real_anlz")
        n = 0
        for tid in ids:
            src = rc.execute("select anlz, path from tracks where id=?", (tid,)).fetchone()
            if analyze.is_own_analysis(src["anlz"]) or not (pathlib.Path(src["anlz"]) / "ANLZ0000.2EX").exists():
                continue
            rbf = exporter.make_anlz_files(rc, dict(track_id=tid, anlz_src=src["anlz"], dev_path=dev))
            mine = TMP / "mine" / str(tid); analyze.write_files(mine, analyze.analyze(src["path"]))
            check_files(f"same audio as Rekordbox track {tid}", exporter.make_anlz_files(rc, dict(track_id=tid, anlz_src=str(mine), dev_path=dev)), rbf)
            n += 1
        print(f"(compared field by field with Rekordbox's own files for {n} tracks)")
        rc.close()

    # ---------------------------------------------------------------- C. stale files and stable folders
    st2 = TMP / "stick2"; st2.mkdir()
    exporter.export(con, st2, track_ids=[R, Dt], copy_audio=True, artwork=False)        # A = Rekordbox track (has a 2EX), B = 1.0.2-style track
    first = {t["title"]: t["analyze_path"] for t in Pdb(str(st2 / "PIONEER/rekordbox/export.pdb")).tracks()}
    exporter.export(con, st2, track_ids=[Dt], copy_audio=True, artwork=False)           # the exact repro: A+B, then B alone
    t = Pdb(str(st2 / "PIONEER/rekordbox/export.pdb")).tracks()[0]
    d = st2 / t["analyze_path"].lstrip("/")
    check("a track keeps the same analysis folder across exports", t["analyze_path"] == first["Old SpinList D"], (t["analyze_path"], first))
    paths = {f.name: anlz.get_path(f.read_bytes()) for f in d.parent.glob("ANLZ0000.*")}
    check("after A+B then B alone, B's folder holds only B's files (no 2EX left by A)", set(paths.values()) == {t["file_path"]} and "ANLZ0000.2EX" not in paths, paths)
    exporter.export(con, st2, track_ids=[S[1]], copy_audio=True, artwork=False)
    first["SpinList B"] = Pdb(str(st2 / "PIONEER/rekordbox/export.pdb")).tracks()[0]["analyze_path"]
    # files planted in the folder the next export will use (another library, an old stick...): all removed
    dev_c = exporter.usb_path_for(dict(path=con.execute("select path from tracks where id=?", (S[2],)).fetchone()[0], artist="Test", album=None),
                                  "copy", str(st2), {})
    target_dir = st2 / exporter.anlz_dir_for(dev_c).lstrip("/"); target_dir.mkdir(parents=True, exist_ok=True)
    rb_2ex = stick / P["Rekordbox R"]["analyze_path"].lstrip("/")
    shutil.copy(rb_2ex.with_suffix(".2EX"), target_dir / "ANLZ0000.2EX")
    (target_dir / "._ANLZ0000.2EX").write_bytes(b"\x00\x05\x16\x07"); (target_dir / "ANLZ0000.XYZ").write_bytes(b"PMAI")
    exporter.export(con, st2, track_ids=[S[1], S[2]], copy_audio=True, artwork=False)
    t3 = {t["title"]: t for t in Pdb(str(st2 / "PIONEER/rekordbox/export.pdb")).tracks()}["SpinList C"]
    check("SpinList C landed on the stick at the path its planted folder was hashed from", t3["file_path"] == dev_c, (t3["file_path"], dev_c))
    left = sorted(f.name for f in target_dir.iterdir())
    check("planted foreign analysis files are removed; only this track's own remain", left == ["ANLZ0000.2EX", "ANLZ0000.DAT", "ANLZ0000.EXT"] and
          all(anlz.get_path((target_dir / n).read_bytes()) == t3["file_path"] for n in left), left)
    # add mode (Send to USB, drop on a drive): the new track's folder is clean, the tracks already there keep theirs
    before = {f: f.read_bytes() for f in (st2 / str(pathlib.PurePosixPath(first["SpinList B"]).parent).lstrip("/")).iterdir()}
    usbadd.add(con, str(st2), [S[0]], [])
    rows = {t["title"]: t for t in Pdb(str(st2 / "PIONEER/rekordbox/export.pdb")).tracks()}
    da = st2 / rows["SpinList A"]["analyze_path"].lstrip("/")
    check("add mode: the added track's folder holds only its own files",
          {anlz.get_path(f.read_bytes()) for f in da.parent.glob("ANLZ0000.*")} == {rows["SpinList A"]["file_path"]})
    check("add mode: the track already on the drive keeps its folder and files",
          rows["SpinList B"]["analyze_path"] == first["SpinList B"] and all(f.exists() for f in before))
    # rekordbox's "library corrupted" marker: backed up with the old database, then removed (rekordbox keeps refusing while it is there)
    rbdir = st2 / "PIONEER" / "rekordbox"
    (rbdir / "brokendb").write_bytes(b"\x01"); (rbdir / "._brokendb").write_bytes(b"\x00\x05\x16\x07")
    r = exporter.export(con, st2, track_ids=[S[1], S[2]], copy_audio=True, artwork=False)
    check("brokendb marker removed by an export (and its macOS sidecar)", not (rbdir / "brokendb").exists() and not (rbdir / "._brokendb").exists())
    check("brokendb marker kept in the export's backup folder", r.get("backup") and (pathlib.Path(r["backup"]) / "brokendb").is_file(), r.get("backup"))
    con.close()


if __name__ == "__main__":
    main()
    print(f"\n{ok} checks passed, {fail} failed.")
    sys.exit(1 if fail else 0)
