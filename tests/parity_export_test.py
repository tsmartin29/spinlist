"""SpinList 1.1.0 export parity (rbxport): Max Compatibility, several sticks at once, Auto Eject.

Real exports to throwaway disk images (hdiutil: one FAT32, one exFAT), never to a real drive. Checks:
  - which files Max Compatibility converts (FLAC, ALAC, 96 kHz WAV) and which it leaves (AAC, 16-bit 44.1 kHz WAV)
  - the WAV is plain PCM (format tag 1, 16-byte fmt), the same length, and keeps time (a click lands on the same millisecond)
  - export.pdb and exportLibrary.db (read back with SpinList's own readers) and the ANLZ PPTH paths name the WAV; sizes and
    types describe it; the library originals are byte-for-byte untouched
  - a re-export converts nothing again (cache), and the stick's songs still match the library (no duplicates adopted)
  - Add to stick with the option off keeps the WAV already on the stick (rows describe the WAV)
  - several sticks in one job through the HTTP API: per-stick progress, each verified, Auto Eject ejects each one
Run: taskpolicy -b .venv/bin/python tests/parity_export_test.py"""
import hashlib, json, os, pathlib, struct, subprocess, sys, threading, time, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home
TMP = safe_home.use_temp_home("sl_parity_export_")
os.environ["BOOTHPROOF_NO_REVEAL"] = "1"
import numpy as np
from cratedeck import analyze, anlz, artwork, compat, db, exporter, importer, newtracks, onelib, server, usb, usbadd
from cratedeck.pdb import Pdb
safe_home.verify(db)

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)

FORBIDDEN_NAMES = {"USB", "SNEAKYB"}
IMAGES = []                                   # (dmg, mount point)

def make_image(name, fs):
    assert name.upper() not in FORBIDDEN_NAMES and not os.path.exists(f"/Volumes/{name}"), name
    dmg = TMP / f"{name}.dmg"
    subprocess.run(["hdiutil", "create", "-size", "96m", "-fs", fs, "-volname", name, "-o", str(dmg)], check=True, capture_output=True)
    out = subprocess.run(["hdiutil", "attach", "-nobrowse", "-plist", str(dmg)], check=True, capture_output=True).stdout
    import plistlib
    mp = next(e["mount-point"] for e in plistlib.loads(out)["system-entities"] if e.get("mount-point"))
    assert pathlib.Path(mp).name == name, mp
    IMAGES.append((dmg, mp))
    return mp

def detach_all():
    for dmg, mp in IMAGES:
        if os.path.ismount(mp):
            subprocess.run(["hdiutil", "detach", mp, "-force"], capture_output=True)

def sha(p):
    return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()

# ------------------------------------------------------------------ audio: 30 s, click at 0.500 s, in several formats
SRC = TMP / "music"; SRC.mkdir()
def pcm_wav(path, sr, bits, x):
    x = np.clip(x, -1, 1)
    if bits == 16:
        d = (x * 32767).astype("<i2").tobytes()
    else:
        v = (x * 8388607).astype("<i4")
        d = np.frombuffer(v.tobytes(), np.uint8).reshape(-1, 4)[:, :3].tobytes()
    ch = x.shape[1]
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 36 + len(d)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, ch, sr, sr * ch * bits // 8, ch * bits // 8, bits) + b"data" + struct.pack("<I", len(d)) + d)

def signal(sr, seconds=30, bpm=126):
    t = np.arange(int(sr * seconds)) / sr
    x = 0.05 * np.sin(2 * np.pi * 110 * t)
    beat = 60 / bpm
    for k in range(int(seconds / beat)):
        i = int((0.5 + k * beat) * sr)
        n = int(0.12 * sr)
        tt = np.arange(min(n, len(x) - i)) / sr
        x[i:i + len(tt)] += np.sin(2 * np.pi * (50 + 80 * np.exp(-tt * 30)) * tt) * np.exp(-tt * 12) * 0.8
    x[int(0.5 * sr)] = 0.99                      # the click
    return np.stack([x, x], 1)

base44 = SRC / "_base44.wav"; pcm_wav(base44, 44100, 24, signal(44100))
files = {}
files["flac"] = SRC / "Flac Song.flac"; subprocess.run(["afconvert", "-f", "flac", "-d", "flac", str(base44), str(files["flac"])], check=True)
files["alac"] = SRC / "Alac Song.m4a"; subprocess.run(["afconvert", "-f", "m4af", "-d", "alac", str(base44), str(files["alac"])], check=True)
files["aac"] = SRC / "Aac Song.m4a"; subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", "-b", "256000", str(base44), str(files["aac"])], check=True)
files["wav"] = SRC / "Plain Song.wav"; pcm_wav(files["wav"], 44100, 16, signal(44100))
files["hires"] = SRC / "Hires Song.wav"; pcm_wav(files["hires"], 96000, 24, signal(96000))
base44.unlink()
orig_hash = {k: sha(p) for k, p in files.items()}

con = db.connect()
meta = dict(flac=(5, 44100, 24), alac=(4, 44100, 24), aac=(4, 44100, 0), wav=(11, 44100, 16), hires=(11, 96000, 24))
ids = {}
for k, p in files.items():
    ft, sr, bd = meta[k]
    con.execute("insert into tracks(path,title,artist,album,size,missing,bpm,key,duration,file_type,sample_rate,bit_depth,bitrate) values(?,?,?,?,?,0,126,'8A',30,?,?,?,?)",
                (str(p), k.upper() + " title", "Artist " + k, "Album", p.stat().st_size, ft, sr, bd, 1411))
    ids[k] = con.execute("select last_insert_rowid()").fetchone()[0]
con.commit()
for tid in ids.values():
    analyze.analyze_and_store(con, tid, db.HOME)
pl = con.execute("insert into playlists(parent_id,name,is_folder,seq) values(0,'Booth',0,1)").lastrowid
for i, t in enumerate(ids.values()):
    con.execute("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", (pl, t, i))
con.execute("insert into cues(track_id,kind,num,start_ms) values(?,'hot',1,500)", (ids["flac"],))
con.commit()
from PIL import Image
import io
buf = io.BytesIO(); Image.new("RGB", (300, 200), (200, 30, 90)).save(buf, "PNG")
artwork.set_for(con, [ids["alac"]], artwork.store(buf.getvalue()))     # a picture set in SpinList goes on the stick too

# ------------------------------------------------------------------ 1. probing and converting
p = {k: compat.probe(f) for k, f in files.items()}
check("FLAC is converted", p["flac"]["need"] and p["flac"]["reason"] == "FLAC", p["flac"])
check("ALAC is converted", p["alac"]["need"] and p["alac"]["reason"] == "ALAC", p["alac"])
check("AAC is left as it is", not p["aac"]["need"], p["aac"])
check("16-bit 44.1 kHz WAV is left as it is", not p["wav"]["need"], p["wav"])
check("96 kHz WAV is converted to 48 kHz 24-bit", p["hires"]["need"] and p["hires"]["rate"] == 48000 and p["hires"]["bits"] == 24, p["hires"])
check("FLAC keeps 44.1 kHz 24-bit", (p["flac"]["rate"], p["flac"]["bits"]) == (44100, 24), p["flac"])

def click_ms(path):
    b = pathlib.Path(path).read_bytes()
    ch, sr, bits = struct.unpack("<H", b[22:24])[0], struct.unpack("<I", b[24:28])[0], struct.unpack("<H", b[34:36])[0]
    data = b[44:]
    if bits == 24:
        a = np.frombuffer(data, np.uint8).reshape(-1, 3)
        v = (a[:, 0].astype(np.int32) | (a[:, 1].astype(np.int32) << 8) | (a[:, 2].astype(np.int32) << 16))
        v = np.where(v >= 1 << 23, v - (1 << 24), v) / 8388608
    else:
        v = np.frombuffer(data, "<i2") / 32768
    v = v.reshape(-1, ch)[:, 0]
    return np.argmax(np.abs(np.diff(v[: sr]))) / sr * 1000, len(v) / sr        # the click has the steepest edge

for k in ("flac", "alac", "hires"):
    e = compat.convert(files[k])
    hdr = pathlib.Path(e["wav"]).read_bytes()[:44]
    tag, fmt_size = struct.unpack("<H", hdr[20:22])[0], struct.unpack("<I", hdr[16:20])[0]
    check(f"{k}: plain PCM WAV header", hdr[:4] == b"RIFF" and hdr[36:40] == b"data" and tag == 1 and fmt_size == 16, hdr)
    check(f"{k}: header size fields are right", struct.unpack("<I", hdr[4:8])[0] == e["size"] - 8 and struct.unpack("<I", hdr[40:44])[0] == e["size"] - 44)
    ms, dur = click_ms(e["wav"])
    check(f"{k}: keeps time (click at 500 ms)", abs(ms - 500) < 0.1, ms)
    check(f"{k}: same length", abs(dur - 30) < 0.001, dur)
calls = []
_run = subprocess.run
def counting(cmd, *a, **kw):
    if cmd and str(cmd[0]).endswith("afconvert"):
        calls.append(cmd)
    return _run(cmd, *a, **kw)
compat.subprocess.run = counting
compat.convert(files["flac"])
check("a second conversion comes from the cache", not calls, calls)
check("library originals untouched after converting", all(sha(f) == orig_hash[k] for k, f in files.items()))

# ------------------------------------------------------------------ 2. export with Max Compatibility to a FAT32 image
A = make_image("SLTESTA", "MS-DOS FAT32")
B = make_image("SLTESTB", "ExFAT")
try:
    calls.clear()
    compat.set_enabled(con, True)
    res = exporter.export(con, A, playlist_ids=[pl])
    usb.clean_junk(A)
    check("conversions reused from the cache on export", not calls, calls)
    check("export reports 3 converted songs", res["compat"]["converted"] + res["compat"]["cached"] == 3, res["compat"])
    pdbt = {t["title"]: t for t in Pdb(A + "/PIONEER/rekordbox/export.pdb").tracks()}
    for k in ("flac", "alac", "hires"):
        t = pdbt[k.upper() + " title"]
        f = pathlib.Path(A + t["file_path"])
        check(f"{k}: export.pdb points at a .wav", t["file_path"].endswith(".wav") and t["filename"].endswith(".wav"), t["file_path"])
        check(f"{k}: export.pdb says WAV", t["file_type"] == 11, t["file_type"])
        check(f"{k}: export.pdb size is the WAV's", f.is_file() and f.stat().st_size == t["file_size"], (t["file_size"], f.stat().st_size if f.exists() else None))
        dat = pathlib.Path(A + t["analyze_path"])
        check(f"{k}: ANLZ PPTH names the WAV", dat.is_file() and anlz.get_path(dat.read_bytes()) == t["file_path"], anlz.get_path(dat.read_bytes()) if dat.is_file() else "no DAT")
        ext = dat.with_suffix(".EXT")
        check(f"{k}: EXT PPTH names the WAV", ext.is_file() and anlz.get_path(ext.read_bytes()) == t["file_path"])
    check("hi-res WAV is 48 kHz on the stick", pdbt["HIRES title"]["sample_rate"] == 48000, pdbt["HIRES title"]["sample_rate"])
    for k, ext_ in (("aac", ".m4a"), ("wav", ".wav")):
        t = pdbt[k.upper() + " title"]
        check(f"{k}: written as it is", t["file_path"].endswith(ext_) and t["file_size"] == files[k].stat().st_size, t["file_path"])
    ol = onelib.read_all(A + "/PIONEER/rekordbox/exportLibrary.db")
    olc = {c["title"]: c for c in ol["content"]} if "content" in ol else {}
    if not olc:
        tbl = next(n for n in ol if n.lower().startswith("content") and ol[n] and "title" in ol[n][0])
        olc = {c["title"]: c for c in ol[tbl]}
    for k in ("flac", "alac", "hires"):
        c = olc[k.upper() + " title"]
        check(f"{k}: OneLibrary path is the WAV", c["path"] == pdbt[k.upper() + " title"]["file_path"] and c["fileType"] == 11, (c["path"], c["fileType"]))
        check(f"{k}: OneLibrary size is the WAV's", c["fileSize"] == pdbt[k.upper() + " title"]["file_size"])
    check("own artwork is on the stick", pdbt["ALAC title"]["artwork_id"] > 0 and any(pathlib.Path(A, "PIONEER/Artwork").rglob("a*.jpg")))
    v = usb.verify_export(con, A, deep=True)
    check("verify (deep) passes", v["ok"], v["problems"][:3])
    check("originals untouched after export", all(sha(f) == orig_hash[k] for k, f in files.items()))
    # re-export: nothing converted again, nothing copied again
    calls.clear()
    res2 = exporter.export(con, A, playlist_ids=[pl])
    check("re-export converts nothing", not calls and res2["compat"]["converted"] == 0, (calls, res2["compat"]))
    check("re-export copies nothing", res2["copied"] == 0, res2)
    st = newtracks.stick_state(con, A)
    check("every stick song matches its library song", len(st["matched"]) == 5 and not st["unmatched"], st["unmatched"])
    # the cache entry gone (or another Mac): the stick's WAVs are still recognised by name and length
    saved = (db.HOME / "compat" / "index.json").read_bytes()
    (db.HOME / "compat" / "index.json").unlink()
    st = newtracks.stick_state(con, A)
    check("stick WAVs match without the cache", len(st["matched"]) == 5 and not st["unmatched"], st["unmatched"])
    (db.HOME / "compat" / "index.json").write_bytes(saved)
    # Add to stick with the option OFF: the WAVs already there stay WAV and the rows describe them
    compat.set_enabled(con, False)
    extra = SRC / "New Flac.flac"; subprocess.run(["afconvert", "-f", "flac", "-d", "flac", str(files["wav"]), str(extra)], check=True)
    con.execute("insert into tracks(path,title,artist,size,missing,bpm,key,duration,file_type,sample_rate,bit_depth) values(?,?,?,?,0,126,'8A',30,5,44100,16)",
                (str(extra), "NEW title", "Artist new", extra.stat().st_size))
    new_id = con.execute("select last_insert_rowid()").fetchone()[0]; con.commit()
    analyze.analyze_and_store(con, new_id, db.HOME)
    r = usbadd.add(con, A, [new_id], [])
    pdbt = {t["title"]: t for t in Pdb(A + "/PIONEER/rekordbox/export.pdb").tracks()}
    check("add (option off): kept songs stay WAV", all(pdbt[k.upper() + " title"]["file_path"].endswith(".wav") for k in ("flac", "alac", "hires")))
    check("add (option off): kept WAV rows say WAV", all(pdbt[k.upper() + " title"]["file_type"] == 11 for k in ("flac", "alac", "hires")))
    check("add (option off): new FLAC goes as FLAC", pdbt["NEW title"]["file_path"].endswith(".flac"), pdbt["NEW title"]["file_path"])
    check("add (option off): verified", r["verify"]["ok"], r["verify"]["problems"][:3])
    check("add (option off): nothing adopted as a duplicate", r["adopted"] == 0 and r["unmatched_on_stick"] == 0, r)
    compat.set_enabled(con, True)
    r = usbadd.add(con, A, [], [])
    pdbt = {t["title"]: t for t in Pdb(A + "/PIONEER/rekordbox/export.pdb").tracks()}
    check("add (option on): the stick's FLAC is replaced by a WAV", pdbt["NEW title"]["file_path"].endswith(".wav") and pdbt["NEW title"]["file_type"] == 11, pdbt["NEW title"]["file_path"])
    check("add (option on): verified", r["verify"]["ok"], r["verify"]["problems"][:3])
    pre = usb.preflight(con, B, playlist_ids=[pl], replaces_db=True, max_compat=True)
    check("preflight counts the conversions", pre["stats"].get("convert") == 3, pre["stats"])
    pre_off = usb.preflight(con, B, playlist_ids=[pl], replaces_db=True, max_compat=False)
    check("preflight warns about FLAC without the option", pre_off["stats"].get("incompatible", 0) >= 1, pre_off["warnings"])

    # ------------------------------------------------------------------ 3. several sticks at once, through the HTTP API
    srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/api/"
    def api(method, path, body=None):
        req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    o = api("POST", "export-options", {"max_compat": True})
    check("export options saved", o["max_compat"] is True and api("GET", "export-options")["max_compat"] is True)
    pf = api("POST", "usb/preflight-multi", {"targets": [A, B], "playlists": [pl], "max_compat": True})
    check("preflight for each stick", set(pf["results"]) == {A, B} and not any(r["blockers"] for r in pf["results"].values()), {k: v["blockers"] for k, v in pf["results"].items()})
    j = api("POST", "usb/export-multi", {"targets": [A, B], "playlists": [pl], "max_compat": True, "deep": True})
    seen_running = set()
    while True:
        st_ = api("GET", "jobs/" + j["job"])
        for s in st_.get("sticks", []):
            if s["state"] in ("running", "verifying"):
                seen_running.add(s["target"])
        if st_["state"] != "running":
            break
        time.sleep(0.2)
    check("multi export finished", st_["state"] == "done" and st_["result"]["ok"], st_.get("message"))
    check("each stick has its own progress", len(st_["sticks"]) == 2 and all(s["state"] == "done" for s in st_["sticks"]), [s["state"] for s in st_["sticks"]])
    check("each stick verified", all(s["verify"]["ok"] and s["verify"]["checked"] == 5 for s in st_["sticks"]), [s["verify"] for s in st_["sticks"]])
    check("both sticks were written at the same time or in turn (progress seen)", len(seen_running) >= 1, seen_running)
    pa = {t["file_path"] for t in Pdb(A + "/PIONEER/rekordbox/export.pdb").tracks()}
    pb = {t["file_path"] for t in Pdb(B + "/PIONEER/rekordbox/export.pdb").tracks()}
    check("both sticks hold the same songs", pa == pb and len(pa) == 5, (pa ^ pb))
    olb = onelib.read_all(B + "/PIONEER/rekordbox/exportLibrary.db")
    check("exFAT stick's OneLibrary reads back", any(r for n, r in olb.items() if n.lower().startswith("content") and r))
    # Auto Eject: written, verified, then ejected
    j = api("POST", "usb/export-multi", {"targets": [A, B], "playlists": [pl], "auto_eject": True})
    while (st_ := api("GET", "jobs/" + j["job"]))["state"] == "running":
        time.sleep(0.2)
    check("auto eject: both done", st_["state"] == "done" and all(s["state"] == "done" for s in st_["sticks"]), st_.get("message"))
    check("auto eject: each stick ejected", all(s["ejected"] and s["ejected"]["ok"] for s in st_["sticks"]), [s["ejected"] for s in st_["sticks"]])
    time.sleep(1)
    check("auto eject: no longer mounted", not os.path.ismount(A) and not os.path.ismount(B))
    j = api("POST", "usb/export-multi", {"targets": [], "playlists": [pl]})
    check("no drive picked: a plain message", "error" in j, j)
    srv.shutdown()
finally:
    detach_all()
check("originals untouched at the end", all(sha(f) == orig_hash[k] for k, f in files.items()))
print(f"parity export test: {ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
