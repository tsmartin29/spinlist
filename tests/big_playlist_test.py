"""A 40,000-track playlist (2026-10-18: "Check first" on 39,500 tracks failed with "too many SQL variables" and the dialog hung).
SQLite allows 32,766 "?" per statement; every `id in (...)` now passes the ids as ONE JSON parameter (db.IN_LIST / db.as_list).

Through the app's HTTP API, on a throwaway library with 40,000 tiny files and throwaway disk images (FAT32 + exFAT):
  preflight (one drive and several), export to two sticks at once, export.pdb / OneLibrary read back with 40,000 rows,
  Add to drive on top, "not on the stick yet" plan, smart playlist preview, transitions, and an error reaching the dialog
  as a readable message (never a hang).
Run: nice -n 15 .venv/bin/python tests/big_playlist_test.py"""
import json, os, pathlib, plistlib, subprocess, sys, threading, time, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home
if __name__ == "__main__":
    TMP = safe_home.use_temp_home("sl_big_")
    os.environ["BOOTHPROOF_NO_REVEAL"] = "1"
from cratedeck import db, onelib, server
from cratedeck.pdb import Pdb

N = 40_000
ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra, flush=True)


def main():
    safe_home.verify(db)
    con = db.connect()
    music = TMP / "music"
    rows = []
    for k in range(N):
        d = music / f"Artist {k % 250:03d}"
        if k < 250:
            d.mkdir(parents=True)
        f = d / f"Track {k:05d}.mp3"
        f.write_bytes(b"ID3" + k.to_bytes(4, "little") * 30)
        rows.append((str(f), f"Track {k:05d}", f"Artist {k % 250:03d}", "Album", f.stat().st_size, 120 + k % 10, f"{1 + k % 12}A", 300, 1))
    con.executemany("insert into tracks(path,title,artist,album,size,missing,bpm,key,duration,file_type) values(?,?,?,?,?,0,?,?,?,?)", rows)
    ids = [r[0] for r in con.execute("select id from tracks order by id")]
    pl = con.execute("insert into playlists(parent_id,name,is_folder,seq) values(0,'Everything',0,1)").lastrowid
    con.executemany("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", [(pl, t, i) for i, t in enumerate(ids)])
    smart_pl = con.execute("insert into playlists(parent_id,name,is_folder,seq,smart) values(0,'All 8A',0,2,?)",
                           (json.dumps({"match": "all", "rules": [{"field": "bpm", "op": ">", "value": 0}]}),)).lastrowid
    con.commit()
    print(f"library: {len(ids):,} tracks", flush=True)

    srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/api/"
    def api(method, path, body=None):
        req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=1800) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read() or b"{}") | {"_status": e.code}
    def wait(jid):
        while (j := api("GET", "jobs/" + jid))["state"] == "running":
            time.sleep(1)
        return j

    IM = []
    def image(name, fs, args):
        assert name not in ("USB", "SNEAKYB") and not os.path.exists(f"/Volumes/{name}")
        dmg = TMP / f"{name}.sparseimage"                  # sparse: only what is written takes disk space
        subprocess.run(["hdiutil", "create", "-type", "SPARSE", "-size", "600m", "-fs", fs, "-fsargs", args, "-volname", name, "-o", str(TMP / name)], check=True, capture_output=True)
        out = subprocess.run(["hdiutil", "attach", "-nobrowse", "-plist", str(dmg)], check=True, capture_output=True).stdout
        mp = next(e["mount-point"] for e in plistlib.loads(out)["system-entities"] if e.get("mount-point")); IM.append(mp); return mp
    try:
        A = image("SLBIGA", "MS-DOS FAT32", "-c 8")
        B = image("SLBIGB", "ExFAT", "-b 4096")
        t0 = time.time()
        r = api("POST", "usb/preflight", {"target": A, "playlists": [pl], "mode": "copy"})
        check("preflight: 40,000 tracks, no SQL error", "error" not in r and r["stats"]["tracks"] == N, r.get("error"))
        r = api("POST", "usb/preflight-multi", {"targets": [A, B], "playlists": [pl], "max_compat": True})
        check("preflight on two drives: answers for both", "error" not in r and all(x["stats"]["tracks"] == N for x in r["results"].values()), r.get("error"))
        print(f"preflights {time.time() - t0:.0f} s", flush=True)
        t0 = time.time()
        j = wait(api("POST", "usb/export-multi", {"targets": [A, B], "playlists": [pl, smart_pl]})["job"])
        print(f"export to two sticks {time.time() - t0:.0f} s", flush=True)
        check("export to two sticks: done", j["state"] == "done", j.get("message"))
        for s in j.get("sticks", []):
            v = s.get("verify") or {}
            kinds = {p["kind"] for p in v.get("problems", [])}
            check(f"{s['name']}: written, every file there (only 'no analysis' notes: these test files have none)", s["state"] == "done" and v.get("checked") == N and kinds <= {"no_analysis"}, (s.get("error"), kinds))
        for vol in (A, B):
            p = Pdb(vol + "/PIONEER/rekordbox/export.pdb")
            check(f"{pathlib.Path(vol).name}: export.pdb reads back {N:,} tracks", len(p.tracks()) == N)
            ents = [e for e in p.entries()]
            check(f"{pathlib.Path(vol).name}: both playlists with all their songs", len(ents) == 2 * N, len(ents))
            ol = onelib.read_all(vol + "/PIONEER/rekordbox/exportLibrary.db")
            check(f"{pathlib.Path(vol).name}: OneLibrary reads back {N:,} songs", len(ol["content"]) == N)
        new = []
        for k in range(10):
            f = music / f"New {k}.mp3"; f.write_bytes(b"ID3new" + bytes([k]) * 60)
            new.append(con.execute("insert into tracks(path,title,artist,size,missing,duration,file_type) values(?,?,?,?,0,300,1)", (str(f), f"New {k}", "New", f.stat().st_size)).lastrowid)
        con.commit()
        r = api("POST", "newtracks/plan", {"target": A})
        check("'not on the stick yet' with 40,000 on it", "error" not in r and r["new"] == 10 and r["on_stick"] == N, r)
        r = api("POST", "usb/add-plan", {"target": A, "tracks": new, "playlists": [pl]})
        check("add plan with a 40,000-track playlist", "error" not in r and r["to_add"] == 10, r)
        j = wait(api("POST", "usb/add", {"target": A, "tracks": new})["job"])
        check("add to a 40,000-track stick", j["state"] == "done" and len(Pdb(A + "/PIONEER/rekordbox/export.pdb").tracks()) == N + 10, j.get("message"))
        r = api("POST", "smart/preview", {"match": "all", "rules": [{"field": "bpm", "op": ">", "value": 0}]})
        check("smart playlist preview over 40,000", "error" not in r, r if isinstance(r, dict) else "")
        r = api("POST", "transitions", {"ids": ids[:33000]})
        check("transitions for 33,000 tracks", isinstance(r, list) and len(r) == 32999, r if isinstance(r, dict) else len(r))
        r = api("POST", "usb/preflight-multi", {"targets": ["/Volumes/SLBIG_NOT_THERE"], "playlists": [pl]})
        check("a failing check answers with a readable message", "error" in r and r["error"], r)
    finally:
        for mp in IM:
            subprocess.run(["hdiutil", "detach", mp, "-force"], capture_output=True)
        srv.shutdown()
    print(f"big playlist test: {ok} passed, {fail} failed", flush=True)
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
