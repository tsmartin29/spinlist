"""Import > From Serato (cratedeck/serato.py), on synthetic Serato libraries written to the public format notes (serato_fixtures.py).
No Serato install and no real Serato library exist on this Mac, so this proves the reader and the import against the documented format;
real-library testing is still needed (tests/serato_real_test.py, once a Serato DJ Lite library exists).

Covers: every field; Serato's Date Added; crates in Serato's order, nested crates (%%), a crate on two drives; smart crates (live and
fixed with a note); hot cues / loops / colours (nearest CDJ colour); Markers2 + legacy Markers_; BeatGrid -> SpinList grid, a two-marker
grid -> a tempo per beat; Autotags; MP3 / M4A / FLAC / AIFF / WAV (+ Ogg skipped as not CDJ-playable); the CDJ timeline shift (AAC);
a drive-relative library; missing files + re-link by name + size; idempotent re-import that keeps edits made in SpinList; a rekordbox
import leaves Serato crates alone; Serato's files and the audio files are byte-identical afterwards (checksums).

Run (small, under 1.5 GB):
  HEAVY_LIGHT=1 ~/.config/clubplugins/memguard/heavyrun "serato-import: tests" nice -n 15 .venv/bin/python tests/serato_import_test.py
40,000 tracks (heavy lane):
  ~/.config/clubplugins/memguard/heavyrun "serato-import: 40k" nice -n 15 .venv/bin/python tests/serato_import_test.py big"""
import hashlib, json, os, pathlib, shutil, sys, time, unicodedata
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home
TMP = safe_home.use_temp_home("sl_serato_")
os.environ["BOOTHPROOF_NO_REVEAL"] = "1"
from cratedeck import analyze, anlz, db, exporter, gridedit, importer, reanalysis, serato, serato_db, serato_tags, serato_timeline, smart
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


def sha_tree(*roots):
    out = {}
    for root in roots:
        root = pathlib.Path(root)
        for p in sorted(root.rglob("*")) if root.is_dir() else [root]:
            if p.is_file():
                out[str(p)] = hashlib.sha1(p.read_bytes()).hexdigest()
    return out


MP3_DELAY = 1105 / 44100.0          # LAME priming + decoder delay: where a CDJ (and, by our evidence, Serato) hears content time 0


def ts(day):
    return int(time.mktime(time.strptime(day + " 12:00", "%Y-%m-%d %H:%M")))


def big():
    """40,000 tracks in one library, a 40,000-track crate and ten 4,000-track crates: no SQL-variable limit, no duplicates, re-import."""
    lib = TMP / "Big" / "_Serato_"
    music = TMP / "Big" / "Music"
    (lib / "Subcrates").mkdir(parents=True)
    music.mkdir(parents=True)
    N = 40000
    tag = F.id3v24({"Serato Markers2": F.markers2(cues=[(0, 1000, 0xCC0000, "A"), (1, 2000, 0x00CC00, "")]),
                    "Serato BeatGrid": F.beatgrid([(0.1, 126.0)])})
    recs, rels = [], []
    for i in range(N):
        sub = music / f"{i // 1000:02d}"
        if i % 1000 == 0:
            sub.mkdir()
        p = sub / f"track {i:05d}.mp3"
        p.write_bytes(tag + b"\xff\xfb\x90\x00" * 8)
        rel = str(p)[1:]
        rels.append(rel)
        recs.append({"ttyp": "mp3", "pfil": rel, "tsng": f"Title {i}", "tart": f"Artist {i % 977}", "tgen": "House", "tbpm": "126.00",
                     "tkey": "Am", "tlen": "06:00.00", "uadd": ts("2022-01-01") + i})
    (lib / "database V2").write_bytes(F.database(recs))
    (lib / "Subcrates" / "Everything.crate").write_bytes(F.crate(rels))
    for k in range(10):
        (lib / "Subcrates" / f"Part%%{k}.crate").write_bytes(F.crate(rels[k * 4000:(k + 1) * 4000]))
    before = sha_tree(lib)
    import resource
    rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6
    con = db.connect()
    t0 = time.time()
    st = serato.import_serato(con, libraries=[(lib, "/")])
    t1 = time.time() - t0
    check("40k: every track in", st["tracks"] == N, st)
    check("40k: every cue", st["cues"] == 2 * N, st["cues"])
    pl = con.execute("select id from playlists where name='Everything'").fetchone()[0]
    ids = smart.playlist_track_ids(con, dict(con.execute("select * from playlists where id=?", (pl,)).fetchone()))
    check("40k: the 40,000-track crate, in order", len(ids) == N and ids == sorted(ids), len(ids))
    allids = [r[0] for r in con.execute("select id from tracks")]
    check("40k: analysis list over 40,000 ids (one SQL parameter)", len(serato.analysis_todo(con, allids)) == N)
    check("40k: exporter playlist expansion", len(exporter.playlist_track_ids_all(con, [pl])) == N)
    t0 = time.time()
    st2 = serato.import_serato(con, libraries=[(lib, "/")])
    t2 = time.time() - t0
    check("40k: re-import adds nothing", st2["tracks"] == 0 and con.execute("select count(*) from tracks").fetchone()[0] == N, st2)
    check("40k: cue count unchanged", con.execute("select count(*) from cues").fetchone()[0] == 2 * N)
    check("40k: Serato's files untouched", sha_tree(lib) == before)
    rss1 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6
    print(f"40k: import {t1:.1f} s, re-import {t2:.1f} s, crates {st['crates']}, peak memory {rss0:.0f} MB before the import, "
          f"{rss1:.0f} MB after", flush=True)


def main():
    root = TMP / "fx"
    music = root / "Music" / "DJ"
    music.mkdir(parents=True)
    home = root / "MacSerato" / "_Serato_"
    (home / "Subcrates").mkdir(parents=True)
    (home / "SmartCrates").mkdir(parents=True)
    vols = root / "Volumes"
    drive = vols / "GIGDRIVE"
    (drive / "_Serato_" / "Subcrates").mkdir(parents=True)
    (drive / "Music").mkdir(parents=True)
    moved = root / "Moved"
    (moved / "decoy").mkdir(parents=True)
    src = root / "src"
    src.mkdir()

    dur = 14.0
    steady = F.steady(124, 0.2, dur)
    F.make_wav(src / "steady.wav", F.kicks(steady, dur))
    ramp = [0.2 + k * 0.5 for k in range(16)] + [0.2 + 8.0 + k * 60 / 128 for k in range(40) if 8.2 + k * 60 / 128 < 16]
    F.make_wav(src / "ramp.wav", F.kicks(ramp, 16.0))
    lead = MP3_DELAY

    def rel(p):                                              # the Mac's library: paths from "/" without the slash
        return str(p)[1:]

    # ---------------------------------------------------------------- the tracks
    # t1: MP3 (LAME), everything set; Markers2 + legacy Markers_; one-marker grid
    t1 = music / "t1 Opening.mp3"
    m2_t1 = F.markers2(cues=[(0, int((0.2 + lead) * 1000), 0xCC0000, "Intro"), (3, int((4.0 + lead) * 1000), 0x0000CC, "Drop")],
                       loops=[(0, int((1.0 + lead) * 1000), int((2.935 + lead) * 1000), 0x27AAE1, "Loop A", True)], color=0xFF9999,
                       bpm_lock=True, flips=1)
    tag1 = F.id3v24({"Serato Markers2": m2_t1, "Serato BeatGrid": F.beatgrid([(0.2 + lead, 124.0)]),
                     "Serato Autotags": F.autotags(124.0, -3.257, 1.5),
                     "Serato Markers_": F.markers_legacy(cues=[(0, int((0.2 + lead) * 1000), 0xCC0000)])})
    F.make_mp3(src / "steady.wav", t1, tag1)
    # t2: M4A (AAC): Serato's positions are on Apple's timeline (priming removed); SpinList adds the priming
    t2 = music / "t2 Warm.m4a"
    F.make_m4a(src / "steady.wav", t2, {"markersv2": F.markers2(cues=[(1, 2135, 0x00CC00, "Vox")]), "beatgrid": F.beatgrid([(0.2, 124.0)]),
                                        "autgain": F.autotags(124.0)})
    # t3: FLAC with a two-marker grid (120 BPM for 16 beats, then 128)
    t3 = music / "t3 Ramp.flac"
    F.make_flac(src / "ramp.wav", t3, {"SERATO_BEATGRID": F.wrapped("Serato BeatGrid", F.beatgrid([(0.2, 16), (8.2, 128.0)])),
                                       "SERATO_MARKERS_V2": F.wrapped("Serato Markers2", F.markers2(cues=[(7, 8200, 0xCC00CC, "Switch")]))})
    # t4: AIFF whose Serato grid is 20 ms late (the grid check must list it, never fix it); no BPM in the database
    t4 = music / "t4 Late.aiff"
    F.make_aiff(t4, F.kicks(steady, dur), F.id3v24({"Serato BeatGrid": F.beatgrid([(0.22, 124.0)]), "Serato Autotags": F.autotags(124.0),
                                                     "Serato Markers2": F.markers2(cues=[(0, 220, 0xCCCC00, "")])}))
    # t5: WAV never analysed in Serato (no Serato tags)
    t5 = music / "t5 Plain.wav"
    shutil.copy(src / "steady.wav", t5)
    # t6: MP3 Serato lists in a folder that's gone; the file now lives in Moved/ (plus a same-name decoy of another size)
    t6_old = music / "gone" / "t6 Lost.mp3"
    t6 = moved / "t6 Lost.mp3"
    F.make_mp3(src / "steady.wav", t6, F.id3v24({"Serato Markers2": F.markers2(cues=[(2, 3000, 0x00CCCC, "Found")])}))
    (moved / "decoy" / "t6 Lost.mp3").write_bytes(b"ID3\x04\0\0\0\0\0\0" + b"\0" * 1000)
    # t7: Ogg (Serato plays it, CDJs don't)
    t7 = music / "t7 Ogg.ogg"
    F.make_ogg(t7, {"serato_markers2": F.wrapped("Serato Markers2", F.markers2(cues=[(0, 500, 0xCC0000, "x")]))})
    # t8: in SpinList before the Serato import (title typed in SpinList); accented name stored decomposed (NFD) by Serato
    t8 = music / unicodedata.normalize("NFC", "t8 Café Nights.mp3")
    F.make_mp3(src / "steady.wav", t8, F.id3v24({"Serato Markers2": F.markers2(cues=[(0, 700, 0xCC4400, "Start")])}, {"TIT2": "Cafe (SpinList)"}))
    # drive tracks (paths relative to the drive)
    d1 = drive / "Music" / "d1 Peak.mp3"
    F.make_mp3(src / "steady.wav", d1, F.id3v24({"Serato Markers2": F.markers2(cues=[(0, 1000, 0x8800CC, "Peak")])}, {"TIT2": "d1"}))
    d2 = drive / "Music" / "d2 Close.wav"
    shutil.copy(src / "steady.wav", d2)

    def size_text(p):
        return f"{os.path.getsize(p) / 1048576:.1f}MB"

    def mac_db(extra=None, changes=None):
        recs = [
            {"ttyp": "mp3", "pfil": rel(t1), "tsng": "Opening", "tart": "DJ One", "talb": "First LP", "tgen": "Deep House", "tcom": "warm-up opener",
             "tlbl": "Club Goods", "tcmp": "Composer One", "trmx": "Remixer One", "ttyr": "2019", "tbpm": "124.00", "tkey": "Am",
             "tgrp": "Peak time", "tlen": "00:14.00", "tsiz": size_text(t1), "tbit": "192.0kbps", "tsmp": "44.1k",
             "uadd": ts("2023-05-04"), "tadd": str(ts("2023-05-04")), "ulbl": 0xFF9999, "bbgl": True},
            {"ttyp": "m4a", "pfil": rel(t2), "tsng": "Warm", "tart": "DJ Two", "tgen": "House", "tbpm": "124.00", "tkey": "F#",
             "uadd": ts("2021-02-03"), "ulbl": 0x99FFFF},
            {"ttyp": "flac", "pfil": rel(t3), "tsng": "Ramp", "tart": "DJ Three", "tgen": "Tech House", "tbpm": "128.00", "uadd": ts("2020-01-02")},
            {"ttyp": "aiff", "pfil": rel(t4), "tsng": "Late", "tart": "DJ Four", "tkey": "6d", "uadd": ts("2024-07-08")},
            {"ttyp": "wav", "pfil": rel(t5), "tsng": "Plain", "tart": "DJ Five", "uadd": ts("2022-09-10")},
            {"ttyp": "mp3", "pfil": rel(t6_old), "tsng": "Lost", "tart": "DJ Six", "tsiz": size_text(t6), "uadd": ts("2019-03-03")},
            {"ttyp": "ogg", "pfil": rel(t7), "tsng": "Ogg", "tart": "DJ Seven"},
            {"ttyp": "mp3", "pfil": unicodedata.normalize("NFD", rel(t8)), "tsng": "Café Nights", "tart": "DJ Eight", "tgen": "Disco",
             "uadd": ts("2018-08-08")},
        ]
        for r in recs:
            r.update((changes or {}).get(r["tsng"], {}))
        return F.database(recs + (extra or []))

    (home / "database V2").write_bytes(mac_db())
    (home / "Subcrates" / "Warmup.crate").write_bytes(F.crate([rel(t2), rel(t1), rel(t5)]))
    (home / "Subcrates" / "House.crate").write_bytes(F.crate([rel(t2)]))
    (home / "Subcrates" / "House%%Deep.crate").write_bytes(F.crate([rel(t1), rel(t3)]))
    (home / "Subcrates" / "House%%Tech.crate").write_bytes(F.crate([rel(t4)]))
    (home / "Subcrates" / "Gig%%2026%%Oct.crate").write_bytes(F.crate([rel(t1), rel(t6_old), unicodedata.normalize("NFD", rel(t8))]))
    (home / "SmartCrates" / "Big Room.scrate").write_bytes(F.smart_crate([(9, "cond_con_str", "house"), (15, "cond_greq_uint", 120)]))
    (home / "SmartCrates" / "Peak Grouping.scrate").write_bytes(F.smart_crate([(19, "cond_con_str", "peak")]))
    (drive / "_Serato_" / "database V2").write_bytes(F.database([
        {"ttyp": "mp3", "pfil": "Music/d1 Peak.mp3", "tsng": "Peak", "tart": "DJ Drive", "tgen": "House", "tbpm": "124.00", "uadd": ts("2025-01-01")},
        {"ttyp": "wav", "pfil": "Music/d2 Close.wav", "tsng": "Close", "tart": "DJ Drive", "uadd": ts("2025-02-02")}]))
    (drive / "_Serato_" / "Subcrates" / "Warmup.crate").write_bytes(F.crate(["Music/d1 Peak.mp3"]))
    (drive / "_Serato_" / "Subcrates" / "DriveOnly.crate").write_bytes(F.crate(["Music/d2 Close.wav", "Music/d1 Peak.mp3"]))

    sources = [home, drive / "_Serato_", music, drive / "Music", moved]
    before = sha_tree(*sources)
    W = dict(home=home, volumes=vols)

    # ---------------------------------------------------------------- the reader on its own
    r1 = serato_tags.read(t1)
    check("reader: Markers2 cues + names", [(c["index"], c["name"]) for c in r1["cues"]] == [(0, "Intro"), (3, "Drop")], r1["cues"])
    check("reader: Markers_ + Markers2 agree", r1["conflicts"] == 0)
    check("reader: loop", r1["loops"] and r1["loops"][0]["name"] == "Loop A" and r1["loops"][0]["locked"])
    check("reader: BPM lock, flips, gain", r1["bpm_lock"] is True and r1["flips"] == 1 and r1["autotags"]["gain_db"] == 1.5)
    g3 = serato_tags.read_beatgrid(t3)
    check("standalone grid: two markers", len(g3["markers"]) == 2 and g3["markers"][0]["beats"] == 16)
    check("standalone grid: 120 then 128 BPM", abs(g3["bpms"][0] - 120) < 1e-3 and abs(g3["bpms"][-1] - 128) < 1e-3, (g3["bpms"][:2], g3["bpms"][-2:]))
    check("standalone grid: beat 17 at the second marker", abs(g3["beats"][16] - 8.2) < 1e-4, g3["beats"][14:18])
    check("standalone grid: bar restarts at the marker", g3["beat_in_bar"][16] == 1)
    check("timeline: LAME MP3 / AAC / lossless cases", (serato_timeline.case_of(t1), serato_timeline.case_of(t2), serato_timeline.case_of(t3))
          == ("mp3_lame", "aac", "lossless"))
    shift2 = serato_timeline.shift_ms(t2)
    check("timeline: AAC priming about 48 ms", 40 < shift2 < 55, shift2)
    libs = serato_db.find(home, vols)
    check("finds the Mac's library and the drive's", [str(r) for _, r in libs] == ["/", str(drive)], libs)

    # ---------------------------------------------------------------- a track already in SpinList before Serato
    con = db.connect()
    pre = importer.add_paths(con, [str(t8)])
    t8_id = pre["ids"][0]
    con.execute("update tracks set title='Cafe (typed in SpinList)' where id=?", (t8_id,))
    con.commit()

    # ---------------------------------------------------------------- scan, then import
    sc = serato.scan(**W)
    check("scan: tracks / crates / smart / drives", (sc["tracks"], sc["crates"], sc["smart"], sc["drives"]) == (10, 6, 2, 1), sc)
    check("scan: cues, loops, grids, missing, not CDJ", (sc["cues"], sc["loops"], sc["grids"], sc["missing"], sc["not_cdj"]) == (7, 1, 4, 1, 1), sc)
    st = serato.import_serato(con, **W)
    check("import: new tracks (Ogg skipped, one merged)", st["tracks"] == 8 and st["merged"] == 1 and st["not_cdj"] == 1, st)
    check("import: missing counted", st["missing"] == 1, st)
    ids = {r["title"]: r["id"] for r in con.execute("select id, title from tracks")}
    T = lambda tid: dict(con.execute("select * from tracks where id=?", (tid,)).fetchone())
    a = T(ids["Opening"])
    want = dict(title="Opening", artist="DJ One", album="First LP", genre="Deep House", comment="warm-up opener", label="Club Goods",
                composer="Composer One", remixer="Remixer One", year=2019, bpm=124.0, key="8A", color=2, date_added="2023-05-04",
                date_added_source="serato", missing=0)
    check("fields: every field", all(a[k] == v for k, v in want.items()), {k: (a[k], v) for k, v in want.items() if a[k] != v})
    check("fields: keys F# -> 2B, Open Key 6d -> 1B", T(ids["Warm"])["key"] == "2B" and T(ids["Late"])["key"] == "1B")
    check("fields: BPM from Autotags when the database has none", T(ids["Late"])["bpm"] == 124.0)
    check("fields: track colour 0x99FFFF -> Aqua", T(ids["Warm"])["color"] == 6)
    check("dates: Serato's Date Added on every track", T(ids["Plain"])["date_added"] == "2022-09-10" and T(ids["Peak"])["date_added"] == "2025-01-01")
    b8 = T(t8_id)
    check("merge: accented (NFD) path matched, no duplicate", con.execute("select count(*) from tracks where path like '%Caf%'").fetchone()[0] == 1)
    check("merge: typed title kept, empty genre filled", b8["title"] == "Cafe (typed in SpinList)" and b8["genre"] == "Disco", (b8["title"], b8["genre"]))
    check("merge: Serato's date replaces the file's date", b8["date_added"] == "2018-08-08" and b8["date_added_source"] == "serato", b8["date_added"])
    lost = T(ids["Lost"])
    check("missing: in SpinList, marked missing", lost["missing"] == 1)

    C = lambda tid: [dict(r) for r in con.execute("select kind,num,start_ms,end_ms,color,comment from cues where track_id=? order by kind,num,start_ms", (tid,))]
    c1 = C(ids["Opening"])
    hot = [c for c in c1 if c["kind"] == "hot"]
    loops = [c for c in c1 if c["kind"] == "loop"]
    check("cues: hot cue slots 1 and 4 with names", [(c["num"], c["comment"]) for c in hot] == [(1, "Intro"), (4, "Drop")], hot)
    check("cues: MP3 positions unchanged (no shift for LAME MP3)", hot[0]["start_ms"] == int((0.2 + lead) * 1000), hot[0])
    check("cues: colours snapped to CDJ colours", hot[0]["color"] == 0xE62828 and hot[1]["color"] == 0x305AFF, [hex(c["color"]) for c in hot])
    check("loops: Serato loop -> CDJ loop", len(loops) == 1 and loops[0]["end_ms"] - loops[0]["start_ms"] == int((2.935 + lead) * 1000) - int((1.0 + lead) * 1000)
          and loops[0]["comment"] == "Loop A", loops)
    c2 = C(ids["Warm"])
    check("cues: AAC moved onto the CDJ timeline", c2 and c2[0]["num"] == 2 and c2[0]["start_ms"] == int(round(2135 + shift2)), (c2, shift2))
    check("cues: slot 8 from FLAC", C(ids["Ramp"]) and C(ids["Ramp"])[0]["num"] == 8)
    check("cues: merged track had none, gets Serato's", [c["comment"] for c in C(t8_id)] == ["Start"])
    check("cues: drive track", [c["comment"] for c in C(ids["Peak"])] == ["Peak"])
    srow = dict(con.execute("select * from serato_tracks where track_id=?", (ids["Opening"],)).fetchone())
    check("Serato extras kept: BPM lock, gain, flips", srow["bpm_lock"] == 1 and srow["gain_db"] == 1.5 and srow["flips"] == 1, srow)
    check("counts: cues / loops / grids / tempo maps", (st["cues"], st["loops"], st["grids"], st["tempo_maps"]) == (7, 1, 4, 1), st)

    # crates
    P = {r["id"]: dict(r) for r in con.execute("select * from playlists")}
    by = lambda name, folder=False: [p for p in P.values() if p["name"] == name and bool(p["is_folder"]) == folder]
    titles = lambda pid: [con.execute("select title from tracks where id=?", (t,)).fetchone()[0] for t in smart.playlist_track_ids(con, P[pid])]
    w = by("Warmup")
    check("crates: Warmup in Serato's order, drive crate merged in", len(w) == 1 and titles(w[0]["id"]) == ["Warm", "Opening", "Plain", "Peak"],
          w and titles(w[0]["id"]))
    house_f = by("House", True)
    house_p = by("House")
    check("crates: House is a folder holding its own tracks first", len(house_f) == 1 and len(house_p) == 1 and house_p[0]["parent_id"] == house_f[0]["id"]
          and titles(house_p[0]["id"]) == ["Warm"])
    deep = by("Deep")
    check("crates: House > Deep nested, in order", deep and deep[0]["parent_id"] == house_f[0]["id"] and titles(deep[0]["id"]) == ["Opening", "Ramp"])
    oct_ = by("Oct")
    y26 = by("2026", True)
    gig = by("Gig", True)
    check("crates: Gig > 2026 > Oct (parents without own file)", oct_ and y26 and gig and oct_[0]["parent_id"] == y26[0]["id"]
          and y26[0]["parent_id"] == gig[0]["id"])
    check("crates: missing and accented tracks kept in the crate", oct_ and titles(oct_[0]["id"]) == ["Opening", "Lost", "Cafe (typed in SpinList)"],
          oct_ and titles(oct_[0]["id"]))
    check("crates: drive-only crate", by("DriveOnly") and titles(by("DriveOnly")[0]["id"]) == ["Close", "Peak"])
    br = by("Big Room")
    check("smart: mapped to a live smart playlist", br and br[0]["smart"] and json.loads(br[0]["smart"])["match"] == "all")
    check("smart: live list matches", br and sorted(titles(br[0]["id"])) == sorted(["Opening", "Warm", "Ramp", "Peak"]), br and titles(br[0]["id"]))
    pg = by("Peak Grouping")
    check("smart: grouping rule -> fixed copy with a note", pg and not pg[0]["smart"] and titles(pg[0]["id"]) == ["Opening"]
          and st["smart_fixed"] == 1 and any("grouping" in n for n in st["notes"]), (st["notes"], pg and titles(pg[0]["id"])))

    # ---------------------------------------------------------------- analysis for what's missing; Serato's grid stays
    res = serato.analyze_imported(con, workers=1)
    check("analysis: every present track analysed", res["analyzed"] == 8 and res["failed"] == 0, res)
    g1 = gridedit.read(con, ids["Opening"])
    sg = serato.serato_grid_ms(con, ids["Opening"])
    check("grid: Serato's beats, not SpinList's", max(abs(x - y) for x, y in zip(g1["beats_ms"], sg[0])) < 0.01, (g1["beats_ms"][:3], sg[0][:3]))
    check("grid: BPM stays Serato's", T(ids["Opening"])["bpm"] == 124.0)
    g2 = gridedit.read(con, ids["Warm"])
    check("grid: AAC grid shifted onto the CDJ timeline", min(abs(b - (200 + shift2)) for b in g2["beats_ms"]) < 0.01, g2["beats_ms"][:3])
    g3s = gridedit.read(con, ids["Ramp"])
    check("grid: two markers -> a tempo per beat", g3s["variable"] and set(round(b) for b in g3s["beat_bpms"]) == {120, 128}, set(g3s["beat_bpms"]))
    d3 = pathlib.Path(T(ids["Ramp"])["anlz"])
    ext = (d3 / "ANLZ0000.EXT").read_bytes()
    check("grid: PQT2 says the tempo varies", any(tag == b"PQT2" and int.from_bytes(ext[o + 16:o + 20], "big") == 0x02000002 for tag, o, h, t in anlz.iter_chunks(ext)))
    check("grid: files not SpinList's own (background re-analysis leaves them)", not analyze.is_own_analysis(d3))
    cl = reanalysis.classify(con, db.HOME)
    check("grid: re-analysis never queues Serato grids", not set(cl["queue"]) & {ids["Opening"], ids["Ramp"], ids["Warm"], ids["Late"]}, cl["queue"])
    check("analysis: Serato key kept, missing key filled", T(ids["Opening"])["key"] == "8A" and T(ids["Plain"])["key"])
    check("analysis: track without Serato grid uses SpinList's", T(ids["Plain"])["analysis_ver"] == analyze.ANALYSIS_VERSION)
    gc = {r["track_id"]: dict(r) for r in con.execute("select * from serato_grid_check")}
    late = gc.get(ids["Late"], {})
    check("grid check: a grid 20 ms off is listed", late.get("status") == "differs" and 15 < abs(late.get("rel_ms") or 0) < 25, late)
    for name in ("Opening", "Warm"):
        r = gc.get(ids[name], {})
        check(f"grid check: {name} agrees within {serato.GRID_WARN_MS:.0f} ms", r.get("status") == "ok", r)
    check("grid check: never changed the grid", abs(gridedit.read(con, ids["Late"])["beats_ms"][0] % (60000 / 124) - 220 % (60000 / 124)) < 0.01)
    print("grid check:", {k: (v["status"], v["offset_ms"], v["rel_ms"]) for k, v in gc.items()}, "usual offset", res["grid_usual_ms"], flush=True)

    # export: cues + loop reach the CDJ files
    item = dict(track_id=ids["Opening"], anlz_src=T(ids["Opening"])["anlz"], dev_path="/Contents/A/B/t1.mp3")
    files = exporter.make_anlz_files(con, item)
    cues_ext = anlz.parse_cues_ext(files["EXT"])
    check("export: hot cues A and D with names", sorted((c["hot_cue"], c["comment"]) for c in cues_ext if c["list"] == "hot") == [(1, "Intro"), (4, "Drop")])
    check("export: the loop is a CDJ memory loop", any(c["list"] == "memory" and c["type"] == 2 and c["loop_time"] for c in cues_ext))
    check("export: grid on the stick is Serato's", [ms for _, _, ms in anlz.beat_grid(files["DAT"])][:4] == [int(x) for x in sg[0][:4]])

    # a plain SpinList analysis (Analyze, Auto-cue, an export, a folder add) keeps Serato's grid, BPM and key (analyze.py, 19 Oct)
    serato_grid = lambda tid: max(abs(x - y) for x, y in zip(gridedit.read(con, tid)["beats_ms"], serato.serato_grid_ms(con, tid)[0]))
    con.execute("update tracks set bpm=125 where id=?", (ids["Opening"],))
    analyze.analyze_and_store(con, ids["Opening"], db.HOME)
    o = T(ids["Opening"])
    check("plain analysis (one track): Serato's grid, BPM, key kept", serato_grid(ids["Opening"]) < 0.01 and o["bpm"] == 124.0 and o["key"] == "8A"
          and o["analysis_ver"] is None, (o["bpm"], o["key"], o["analysis_ver"]))
    r = analyze.analyze_many(con, [ids["Opening"], ids["Warm"], ids["Plain"]], db.HOME, workers=1)
    w2 = T(ids["Warm"])
    check("plain analysis (Analyze button path): Serato's grids, BPM, keys kept", r["analyzed"] == 3 and serato_grid(ids["Opening"]) < 0.01
          and serato_grid(ids["Warm"]) < 0.01 and w2["bpm"] == 124.0 and w2["key"] == "2B" and w2["analysis_ver"] is None, (r, w2["key"]))
    check("plain analysis: a track without a Serato grid gets SpinList's as before", T(ids["Plain"])["analysis_ver"] == analyze.ANALYSIS_VERSION)
    check("plain analysis: the background re-analysis still leaves Serato grids alone", not analyze.is_own_analysis(T(ids["Opening"])["anlz"]))
    # anything else that rewrote the files (an older SpinList, a crash between writing and storing): the next waveform build heals it
    analyze.write_files(pathlib.Path(T(ids["Opening"])["anlz"]), analyze.analyze(T(ids["Opening"])["path"]))
    check("heal: one track put back", serato.heal(con) == 1)
    check("heal: Serato's grid and BPM again", serato_grid(ids["Opening"]) < 0.01 and T(ids["Opening"])["bpm"] == 124.0)
    check("heal: nothing left to heal afterwards", serato.heal(con) == 0)

    # ---------------------------------------------------------------- missing files: list, re-link by name + size
    ms = serato.missing(con)
    check("missing: listed with its old path", [m["title"] for m in ms] == ["Lost"] and ms[0]["path"] == str(t6_old))
    rl = serato.relink(con, moved)
    check("relink: found by name + size (decoy skipped)", rl["fixed"] == 1 and T(ids["Lost"])["path"] == str(t6) and not T(ids["Lost"])["missing"], rl)
    check("relink: cues read from the found file", [c["comment"] for c in C(ids["Lost"])] == ["Found"])
    check("missing: none left", not serato.missing(con))

    # ---------------------------------------------------------------- source untouched
    check("safety: Serato's files and every audio file byte-identical", sha_tree(*sources) == before)

    # ---------------------------------------------------------------- hand edits in SpinList, changes in Serato, re-import
    import cratedeck.server as server
    server.update_track(con, ids["Opening"], {"title": "Opening (my edit)"})
    server.update_track(con, ids["Plain"], {"date_added": "2001-01-01"})
    cl2 = C(ids["Warm"])
    server.update_track(con, ids["Warm"], {"cue_list": [dict(c, start_ms=c["start_ms"] + 100) for c in cl2]})
    gridedit.edit(con, ids["Ramp"], "shift", 10)
    wpl = w[0]["id"]
    con.execute("delete from playlist_tracks where playlist_id=? and pos=2", (wpl,))
    con.commit()
    edited_ramp = gridedit.read(con, ids["Ramp"])["beats_ms"][:4]
    # Serato side: new title for Peak and Late, a moved cue on Opening and Warm, a new grid on Ramp, a new track in Warmup and Deep
    (home / "database V2").write_bytes(mac_db(
        extra=[{"ttyp": "wav", "pfil": rel(music / "t9 New.wav"), "tsng": "New One", "tart": "DJ Nine", "uadd": ts("2026-10-01")}],
        changes={"Late": {"tart": "DJ Four (Serato edit)"}, "Opening": {"tsng": "Opening (Serato edit)"}}))
    shutil.copy(src / "steady.wav", music / "t9 New.wav")
    (home / "Subcrates" / "Warmup.crate").write_bytes(F.crate([rel(t2), rel(t1), rel(t5), rel(music / "t9 New.wav")]))
    (home / "Subcrates" / "House%%Deep.crate").write_bytes(F.crate([rel(t3), rel(t1), rel(music / "t9 New.wav")]))
    F.make_mp3(src / "steady.wav", t1, F.id3v24({"Serato Markers2": F.markers2(cues=[(0, 300, 0xCC0000, "Intro moved")]),
                                                 "Serato BeatGrid": F.beatgrid([(0.2 + lead, 124.0)])}))
    F.make_m4a(src / "steady.wav", t2, {"markersv2": F.markers2(cues=[(1, 5000, 0x00CC00, "Vox moved")]), "beatgrid": F.beatgrid([(0.2, 124.0)])})
    F.make_flac(src / "ramp.wav", t3, {"SERATO_BEATGRID": F.wrapped("Serato BeatGrid", F.beatgrid([(0.25, 16), (8.25, 128.0)]))})
    before2 = sha_tree(*sources)
    n_before = con.execute("select count(*) from tracks").fetchone()[0]
    st2 = serato.import_serato(con, **W)
    check("re-import: only the new track added", st2["tracks"] == 1 and con.execute("select count(*) from tracks").fetchone()[0] == n_before + 1, st2)
    check("re-import: title edited in SpinList kept", T(ids["Opening"])["title"] == "Opening (my edit)")
    check("re-import: Serato's change to an unedited field comes in", T(ids["Late"])["artist"] == "DJ Four (Serato edit)")
    check("re-import: typed Date Added kept", T(ids["Plain"])["date_added"] == "2001-01-01")
    check("re-import: unedited cues follow Serato", [c["comment"] for c in C(ids["Opening"]) if c["kind"] == "hot"] == ["Intro moved"], C(ids["Opening"]))
    check("re-import: cues edited in SpinList kept", [c["start_ms"] for c in C(ids["Warm"])] == [c["start_ms"] + 100 for c in cl2])
    check("re-import: grid edited in SpinList kept", gridedit.read(con, ids["Ramp"])["beats_ms"][:4] == edited_ramp)
    check("re-import: playlist edited in SpinList kept", titles(wpl) == ["Warm", "Opening (my edit)", "Peak"], titles(wpl))
    deep_now = titles(deep[0]["id"])
    check("re-import: unedited crate follows Serato (new order, new track)", deep_now == ["Ramp", "Opening (my edit)", "New One"], deep_now)
    check("re-import: kept counts reported", st2["kept_fields"] >= 1 and st2["kept_cues"] >= 1 and st2["kept_grids"] >= 1 and st2["kept_playlists"] >= 1, st2)
    check("re-import: playlists not duplicated", con.execute("select count(*) from playlists").fetchone()[0] == len(P))

    def dump():
        return (db.rows(con, "select * from tracks order by id"), db.rows(con, "select * from cues order by id"),
                db.rows(con, "select * from playlists order by id"), db.rows(con, "select * from playlist_tracks order by playlist_id, pos"))
    one = dump()
    serato_ids_before = [r[0] for r in con.execute("select playlist_id from serato_playlists")]
    st3 = serato.import_serato(con, **W)
    two = dump()
    strip = lambda d: [[{k: v for k, v in r.items() if k != "updated"} for r in t] for t in d]
    check("idempotent: a third import changes nothing", strip(one) == strip(two) and st3["tracks"] == 0, st3)
    check("safety: still byte-identical after re-imports", sha_tree(*sources) == before2)
    check("safety: nothing new inside the _Serato_ folders", set(sha_tree(home, drive / "_Serato_")) == set(k for k in before2 if "/_Serato_/" in k))

    # a rekordbox import (fake rekordbox library with one playlist) leaves Serato crates and their tracks alone
    import types
    class _Q(list):
        def all(self): return list(self)
    class _RB:
        def __init__(self, path): pass
        def get_cue(self): return _Q()
        def get_content(self): return _Q()
        def get_playlist(self): return _Q([types.SimpleNamespace(ID=1, Name="RB list", Attribute=0, SmartList=None, ParentID="root", Seq=1)])
        def get_playlist_songs(self): return _Q()
        def close(self): pass
    sys.modules["pyrekordbox"] = types.SimpleNamespace(Rekordbox6Database=_RB)
    (TMP / "master.db").write_bytes(b"x")
    crates_before = db.rows(con, "select p.playlist_id, t.track_id, t.pos from serato_playlists p join playlist_tracks t on t.playlist_id=p.playlist_id order by 1, 3")
    importer.import_rekordbox(con, master_db=str(TMP / "master.db"), copy_anlz=False)
    check("a rekordbox import keeps every Serato crate and its tracks",
          db.rows(con, "select p.playlist_id, t.track_id, t.pos from serato_playlists p join playlist_tracks t on t.playlist_id=p.playlist_id order by 1, 3") == crates_before
          and con.execute("select count(*) from serato_playlists p join playlists q on q.id=p.playlist_id").fetchone()[0] == len(serato_ids_before))

    # API
    from cratedeck import routes_serato
    check("api: summary", routes_serato.get(con, ["api", "serato", "summary"], {}).get("tracks") == 0)
    check("api: missing", routes_serato.get(con, ["api", "serato", "missing"], {})["total"] == 0)
    check("api: grids", routes_serato.get(con, ["api", "serato", "grids"], {})["total"] >= 1)
    jid = routes_serato.mutate(con, "POST", ["api", "serato", "scan"], dict(home=str(home), volumes=str(vols)))["job"]
    for _ in range(600):
        if server.JOBS[jid]["state"] != "running":
            break
        time.sleep(0.1)
    check("api: scan job", server.JOBS[jid]["state"] == "done" and server.JOBS[jid]["result"]["tracks"] == 11, server.JOBS[jid])
    try:
        serato.import_serato(con, home=root / "nothing", volumes=None)
        check("no library: plain message", False)
    except serato.NoSerato as e:
        check("no library: plain message", "No Serato library" in str(e))


if __name__ == "__main__":
    if sys.argv[1:] == ["big"]:
        big()
    else:
        main()
    print(f"serato import: {ok} passed, {fail} failed", flush=True)
    sys.exit(1 if fail else 0)
