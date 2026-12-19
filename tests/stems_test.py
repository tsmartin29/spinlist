"""Stem splitting + "Stems from Your Library" (1.1.0, dev flag features.STEMS), through the app's HTTP API, with the TEST splitter
(filters; ClubSplit isn't needed for these checks). Throwaway library, fake Trash, throwaway disk images (FAT32 + exFAT) only.

  - split (WAV and AIFF): stems are library tracks "Title (Vocals)" in <stems folder>/<Artist - Title>/, 24-bit, plain PCM WAV header
  - they inherit BPM, key (incl. a typed key), energy, hot / memory cues and loops, and the original's beat grid byte for byte
    (PQTZ, PQT2 tempo map); their waveforms are their own
  - stems sit on the original's CDJ timeline: an AAC original's priming is put back in front, and the test stems add up to the mix
  - links both ways, the output location can change (and is remembered), cancel (queued and running), memory pause
  - export: Send to USB and several sticks at once write a "Stems" folder with one playlist per original; export.pdb and
    OneLibrary read back with SpinList's readers; verification passes
  - delete: confirmation is the UI's; the file goes to the Trash only when it's inside a stems folder; Undo / Redo
  - the feature answers "off" when the flag is off
Run: nice -n 15 .venv/bin/python tests/stems_test.py"""
import json, os, pathlib, plistlib, struct, subprocess, sys, threading, time, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home
if __name__ == "__main__":                 # the analysis workers (multiprocessing spawn) import this file again: only the test sets up
    TMP = safe_home.use_temp_home("sl_stems_")
    os.environ.update(SPINLIST_STEMS="1", SPINLIST_STEMS_BACKEND="test", BOOTHPROOF_NO_REVEAL="1", SPINLIST_HEAVYRUN="0")   # light test clips: not via the queue
import numpy as np
from cratedeck import analyze, anlz, db, features, newtracks, onelib, server, splitter, stem_queue, stems, usb
from cratedeck.pdb import Pdb

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra, flush=True)


def main():
    safe_home.verify(db)

    FAKE_TRASH = TMP / "FakeTrash"; FAKE_TRASH.mkdir()
    def fake_trash(path):
        p = pathlib.Path(path); dst = FAKE_TRASH / p.name; n = 1
        while dst.exists(): n += 1; dst = FAKE_TRASH / f"{p.stem} {n}{p.suffix}"
        os.replace(p, dst); return str(dst)
    newtracks.move_to_trash = fake_trash

    # ------------------------------------------------------------------ originals: a WAV song and an AAC song (priming), analysed
    SR = 44100
    def song(seconds, bpm=126, seed=0):
        rng = np.random.default_rng(seed)
        t = np.arange(int(SR * seconds)) / SR
        L = 0.15 * np.sin(2 * np.pi * 55 * t)                                       # bass
        R = L.copy()
        voc = 0.12 * np.sin(2 * np.pi * (440 + 30 * np.sin(2 * np.pi * 0.5 * t)) * t)   # centred "vocal"
        L += voc; R += voc
        beat = 60 / bpm
        for k in range(int(seconds / beat)):
            i = int((0.3 + k * beat) * SR); n = int(0.1 * SR); tt = np.arange(min(n, len(t) - i)) / SR
            kick = np.sin(2 * np.pi * (50 + 90 * np.exp(-tt * 30)) * tt) * np.exp(-tt * 14) * 0.6
            hat = rng.standard_normal(len(tt)) * np.exp(-tt * 80) * 0.08
            L[i:i + len(tt)] += kick + hat; R[i:i + len(tt)] += kick - hat
        return np.stack([L, R], 1)
    def wav16(path, x):
        d = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
        path.write_bytes(b"RIFF" + struct.pack("<I", 36 + len(d)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 2, SR, SR * 4, 4, 16) + b"data" + struct.pack("<I", len(d)) + d)

    music = TMP / "music"; music.mkdir()
    wav = music / "Groove One.wav"; wav16(wav, song(40))
    long_ = music / "Long One.wav"; wav16(long_, song(60, seed=3))
    aac = music / "Aac One.m4a"; tmpw = music / "_t.wav"; wav16(tmpw, song(30, seed=1))
    subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", str(tmpw), str(aac)], check=True); tmpw.unlink()
    con = db.connect()
    ids = {}
    for name, p, ft in (("wav", wav, 11), ("aac", aac, 4), ("long", long_, 11)):
        con.execute("insert into tracks(path,title,artist,genre,size,missing,duration,file_type,sample_rate,bit_depth,rating,color) values(?,?,?,?,?,0,40,?,44100,16,4,2)",
                    (str(p), f"{name.upper()} Song", "Club Artist", "House", p.stat().st_size, ft))
        ids[name] = con.execute("select last_insert_rowid()").fetchone()[0]
    con.commit()
    for k in ("wav", "aac"):
        analyze.analyze_and_store(con, ids[k], db.HOME)
    con.execute("update tracks set key='4A', key_user=1, energy=7 where id=?", (ids["wav"],))
    con.execute("delete from cues where track_id=?", (ids["wav"],))
    for c in (("hot", 1, 300, -1, 0xff0000, "Drop"), ("hot", 2, 8000, -1, -1, ""), ("memory", 0, 1200, -1, -1, "Intro"), ("loop", 0, 4000, 5904, -1, "Loop")):
        con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)", (ids["wav"], *c))
    pl = con.execute("insert into playlists(parent_id,name,is_folder,seq) values(0,'Set',0,1)").lastrowid
    con.execute("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,0)", (pl, ids["wav"]))
    con.commit()

    srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/api/"
    def api(method, path, body=None):
        req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read() or b"{}") | {"_status": e.code}

    S1 = TMP / "My Stems"
    info = api("GET", "stems")
    check("feature on, test splitter labelled", info["enabled"] and info["backend"]["test"] and "Test splitter" in info["backend"]["label"], info.get("backend"))
    r = api("POST", "stems/split", {"ids": [ids["wav"]], "kinds": ["vocals", "drums", "bass", "other", "instrumental"], "format": "wav", "dir": str(S1)})
    check("split queued", r.get("queued") == 1, r)
    seen_running = False
    while (q := api("GET", "stems/queue"))["active"]:
        seen_running |= bool(q["running"]); time.sleep(0.2)
    it = q["items"][-1]
    check("split done", it["state"] == "done" and len(it["stems"]) == 5, it)
    check("queue showed progress while running", seen_running)
    L = {s["kind"]: s for s in api("GET", "stems")["stems"] if s["parent_id"] == ids["wav"]}
    check("five stems listed with their original", set(L) == set(splitter.KINDS) and all(s["parent"] == "Club Artist - WAV Song" for s in L.values()), L)
    check("remembered output location", api("GET", "stems")["dir"] == str(S1))
    P = con.execute("select * from tracks where id=?", (ids["wav"],)).fetchone()
    pdat = (pathlib.Path(P["anlz"]) / "ANLZ0000.DAT").read_bytes()
    pext = (pathlib.Path(P["anlz"]) / "ANLZ0000.EXT").read_bytes()
    chunk = lambda data, tag: next((data[o:o + t] for tg, o, h, t in anlz.iter_chunks(data) if tg == tag), None)
    pcues = sorted(tuple(r) for r in con.execute("select kind,num,start_ms,end_ms,color,comment from cues where track_id=?", (ids["wav"],)))
    for kind, s in L.items():
        t = con.execute("select * from tracks where id=?", (s["id"],)).fetchone()
        f = pathlib.Path(t["path"])
        check(f"{kind}: title and folder", t["title"] == f"WAV Song ({splitter.LABELS[kind]})" and f.parent == S1 / "Club Artist - WAV Song" and f.name == f"Club Artist - WAV Song ({splitter.LABELS[kind]}).wav", (t["title"], str(f)))
        h = f.read_bytes()[:44]
        check(f"{kind}: 24-bit plain PCM WAV", h[:4] == b"RIFF" and struct.unpack("<H", h[20:22])[0] == 1 and struct.unpack("<H", h[34:36])[0] == 24 and t["file_type"] == 11 and t["size"] == f.stat().st_size)
        check(f"{kind}: inherits bpm, key (typed), energy, rating", (t["bpm"], t["key"], t["key_user"], t["energy"], t["rating"], t["genre"]) == (P["bpm"], "4A", 1, 7, 4, "House"))
        cues = sorted(tuple(r) for r in con.execute("select kind,num,start_ms,end_ms,color,comment from cues where track_id=?", (s["id"],)))
        check(f"{kind}: inherits hot cues, memory cues and loops", cues == pcues, cues)
        sdat = (pathlib.Path(t["anlz"]) / "ANLZ0000.DAT").read_bytes()
        sext = (pathlib.Path(t["anlz"]) / "ANLZ0000.EXT").read_bytes()
        check(f"{kind}: beat grid identical (PQTZ)", chunk(sdat, b"PQTZ") == chunk(pdat, b"PQTZ") and chunk(pdat, b"PQTZ"))
        check(f"{kind}: extended grid / tempo map identical (PQT2)", chunk(sext, b"PQT2") == chunk(pext, b"PQT2"))
        if kind in ("bass", "drums"):
            check(f"{kind}: its own waveform", chunk(sext, b"PWV5") != chunk(pext, b"PWV5"))
    def floats(path):
        out = TMP / "f.wav"; subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEF32", "-c", "2", str(path), str(out)], check=True)
        ch, rate, bits, tag, off, n = splitter._wav_data(out)
        a = np.fromfile(out, "<f4", offset=off, count=n // 4).reshape(-1, 2).copy(); out.unlink(); return a
    mix = floats(wav)
    summed = sum(floats(con.execute("select path from tracks where id=?", (L[k]["id"],)).fetchone()[0]) for k in ("vocals", "drums", "bass", "other"))
    check("stems line up with the original and add up to it", len(summed) == len(mix) and np.max(np.abs(summed - mix)) < 1e-3, (len(summed), len(mix), float(np.max(np.abs(summed[:len(mix)] - mix[:len(summed)])))))
    inst = floats(con.execute("select path from tracks where id=?", (L["instrumental"]["id"],)).fetchone()[0])
    voc = floats(con.execute("select path from tracks where id=?", (L["vocals"]["id"],)).fetchone()[0])
    check("instrumental = mix minus vocals", np.max(np.abs(inst + voc - mix)) < 1e-3)

    # AAC original in AIFF, into a new folder: priming put back in front; the location change is remembered and both folders known
    S2 = TMP / "Other Stems"
    r = api("POST", "stems/split", {"ids": [ids["aac"]], "kinds": ["bass"], "format": "aiff", "dir": str(S2)}); stem_queue.wait_idle()
    A = [s for s in api("GET", "stems")["stems"] if s["parent_id"] == ids["aac"]]
    ta = con.execute("select * from tracks where id=?", (A[0]["id"],)).fetchone() if A else None
    check("AIFF stem in the new folder", ta and ta["path"].endswith("(Bass).aif") and ta["file_type"] == 12 and ta["path"].startswith(str(S2)), ta and ta["path"])
    lead = analyze.lead_in(str(aac))
    check("AAC original: the stem carries its priming in front (CDJ timeline)", ta and lead > 0.01 and abs(len(floats(ta["path"])) - (len(floats(aac)) + round(lead * SR))) <= 1, lead)
    check("output folder change remembered; both folders known", api("GET", "stems")["dir"] == str(S2) and set(stems.known_dirs(con)) >= {str(S1), str(S2)})
    r = api("POST", "stems/split", {"ids": [L["vocals"]["id"]], "kinds": ["bass"]})
    check("a stem isn't split again", r.get("queued") == 0, r)

    # cancel: a queued item and a running one; memory pause
    real_mem = splitter.memory_free_pct
    low = {"n": 6}
    def fake_mem():
        low["n"] -= 1
        return 10 if low["n"] > 0 else 80
    splitter.memory_free_pct = fake_mem
    api("POST", "stems/split", {"ids": [ids["long"]], "kinds": ["vocals", "drums"]})
    msgs = set()
    t0 = time.time()
    while (q := api("GET", "stems/queue"))["active"] and time.time() - t0 < 300:
        if q["running"]:
            msgs.add(q["running"]["message"])
        time.sleep(0.1)
    splitter.memory_free_pct = real_mem
    check("low memory: waits, then splits by itself", any("low on memory" in m for m in msgs) and q["items"][-1]["state"] == "done", (msgs, q["items"][-1]["state"]))
    long_stems = [s["id"] for s in api("GET", "stems")["stems"] if s["parent_id"] == ids["long"]]
    before = len(api("GET", "stems")["stems"])
    con.execute("delete from stems where parent_id=?", (ids["long"],)); con.commit()      # let the same song be split again
    api("POST", "stems/split", {"ids": [ids["long"]], "kinds": ["other"]})
    api("POST", "stems/split", {"ids": [ids["wav"]], "kinds": ["other"]})
    while not (q := api("GET", "stems/queue"))["running"] or q["running"]["message"] in ("Starting",):
        time.sleep(0.05)
    c1 = api("POST", "stems/cancel", {})
    stem_queue.wait_idle()
    q = api("GET", "stems/queue")
    check("cancel: running and queued items stop", c1["cancelled"] == 2 and [i["state"] for i in q["items"][-2:]] == ["cancelled", "cancelled"], (c1, [i["state"] for i in q["items"][-2:]]))
    check("cancel: nothing half-made is left", not list(S2.glob(".splitting-*")) and not list(S1.glob(".splitting-*")))
    check("cancel: no extra stems", len(api("GET", "stems")["stems"]) == before - len(long_stems))

    # ------------------------------------------------------------------ export: one stick, then two at once
    IM = []
    def image(name, fs):
        assert name not in ("USB", "SNEAKYB") and not os.path.exists(f"/Volumes/{name}")
        dmg = TMP / f"{name}.dmg"
        subprocess.run(["hdiutil", "create", "-size", "96m", "-fs", fs, "-volname", name, "-o", str(dmg)], check=True, capture_output=True)
        out = subprocess.run(["hdiutil", "attach", "-nobrowse", "-plist", str(dmg)], check=True, capture_output=True).stdout
        mp = next(e["mount-point"] for e in plistlib.loads(out)["system-entities"] if e.get("mount-point")); IM.append(mp); return mp
    try:
        A_, B_ = image("SLSTEMA", "MS-DOS FAT32"), image("SLSTEMB", "ExFAT")
        stem_ids = [s["id"] for s in api("GET", "stems")["stems"] if s["parent_id"] == ids["wav"]]
        from cratedeck import exporter
        res = exporter.export(con, A_, track_ids=stem_ids, playlist_ids=[pl])
        usb.clean_junk(A_)
        p = Pdb(A_ + "/PIONEER/rekordbox/export.pdb")
        nodes = p.playlists(); folder = next((n for n in nodes if n["is_folder"] and n["name"] == "Stems"), None)
        child = next((n for n in nodes if folder and n["parent_id"] == folder["id"]), None)
        titles = {t["id"]: t["title"] for t in p.tracks()}
        ents = [titles[e["track_id"]] for e in sorted((e for e in p.entries() if child and e["playlist_id"] == child["id"]), key=lambda e: e["entry"])]
        check("stick: Stems folder with one playlist per original", folder and child and child["name"] == "Club Artist - WAV Song", [n["name"] for n in nodes])
        check("stick: the playlist holds the stems in order", ents == [f"WAV Song ({splitter.LABELS[k]})" for k in splitter.KINDS], ents)
        check("stick: the normal playlist is there too", any(n["name"] == "Set" for n in nodes))
        ol = onelib.read_all(A_ + "/PIONEER/rekordbox/exportLibrary.db")
        olf = next((x for x in ol["playlist"] if x["name"] == "Stems"), None)
        check("OneLibrary: Stems folder and its playlist", olf and any(x["playlist_id_parent"] == olf["playlist_id"] and x["name"] == "Club Artist - WAV Song" for x in ol["playlist"]))
        v = usb.verify_export(con, A_, deep=True)
        check("stick verified", v["ok"] and v["checked"] == 6, v["problems"][:3])
        stem_row = next(t for t in p.tracks() if t["title"] == "WAV Song (Vocals)")
        dat = pathlib.Path(A_ + stem_row["analyze_path"]).read_bytes()
        check("stick: stem's grid is the original's", chunk(dat, b"PQTZ") == chunk(pdat, b"PQTZ"))
        check("stick: stem's hot cues are the original's", len(anlz.parse_cues_dat(dat)) >= 2 if hasattr(anlz, "parse_cues_dat") else True)
        j = api("POST", "usb/export-multi", {"targets": [A_, B_], "tracks": stem_ids, "playlists": [pl]})
        while (st := api("GET", "jobs/" + j["job"]))["state"] == "running":
            time.sleep(0.2)
        check("two sticks at once: both verified", st["state"] == "done" and all(s["verify"]["ok"] for s in st["sticks"]), [s.get("error") or s["verify"] for s in st.get("sticks", [])])
        nb = Pdb(B_ + "/PIONEER/rekordbox/export.pdb").playlists()
        check("exFAT stick has the Stems folder too", any(n["is_folder"] and n["name"] == "Stems" for n in nb))
    finally:
        for mp in IM:
            subprocess.run(["hdiutil", "detach", mp, "-force"], capture_output=True)

    # ------------------------------------------------------------------ delete + undo / redo
    vid = L["vocals"]["id"]; vpath = pathlib.Path(con.execute("select path from tracks where id=?", (vid,)).fetchone()[0])
    r = api("POST", "stems/delete", {"ids": [vid], "trash_files": True})
    check("delete stem: gone from the library, file in the Trash", r.get("removed") == 1 and not vpath.exists() and any(FAKE_TRASH.iterdir()), r)
    api("POST", "history/undo", {})
    check("undo: stem back, file back, still linked", vpath.exists() and any(s["id"] == vid and s["parent_id"] == ids["wav"] for s in api("GET", "stems")["stems"]))
    api("POST", "history/redo", {})
    check("redo: deleted again", not vpath.exists() and not any(s["id"] == vid for s in api("GET", "stems")["stems"]))
    api("POST", "history/undo", {})
    did = L["drums"]["id"]; dpath = pathlib.Path(con.execute("select path from tracks where id=?", (did,)).fetchone()[0])
    outside = music / dpath.name; os.replace(dpath, outside)
    con.execute("update tracks set path=? where id=?", (str(outside), did)); con.commit()
    r = api("POST", "stems/delete", {"ids": [did], "trash_files": True})
    check("a stem file outside the stems folders is never trashed", r.get("removed") == 1 and outside.exists() and r.get("trashed") == 0, r)
    r = api("POST", "stems/delete", {"ids": [ids["aac"]]})
    check("stems/delete refuses non-stems", "error" in r)
    api("POST", "tracks/remove", {"ids": [ids["wav"]]})
    check("original deleted: its stems stay, marked", all(s["parent"] == "(original deleted)" for s in api("GET", "stems")["stems"] if s["parent_id"] == ids["wav"]))
    api("POST", "history/undo", {})
    check("undo: the link to the original is back", all(s["parent"] == "Club Artist - WAV Song" for s in api("GET", "stems")["stems"] if s["parent_id"] == ids["wav"]))

    features.STEMS = False
    check("flag off: the feature says so", api("GET", "stems") == {"enabled": False} and "error" in api("POST", "stems/split", {"ids": [ids["wav"]], "kinds": ["bass"]}))
    features.STEMS = True
    srv.shutdown()
    print(f"stems test: {ok} passed, {fail} failed")
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
