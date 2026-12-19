"""Songs and folders dropped from Finder: files and folders (searched inside) join the library and get analyzed, junk and macOS '._'
files are ignored, dropping the same things again adds nothing, and the "not on the stick" list is exactly the library songs the drive lacks."""
import json, os, pathlib, shutil, sys, tempfile, threading, time, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
os.environ["CRATEDECK_HOME"] = tempfile.mkdtemp()
import autocue_test as T
from cratedeck import db, importer, server, usbadd
from http.server import ThreadingHTTPServer


def main():
    tmp = pathlib.Path(tempfile.mkdtemp()); mac = tmp / "New music"; (mac / "Promos").mkdir(parents=True); stick = tmp / "stick"; stick.mkdir()
    def song(path):
        x, _ = T.make(126, .2, [("intro", 4), ("groove", 4)], 1); T.wav(path, x)
    for n in ("one.wav", "two.wav", "Promos/three.wav", "loose.wav"):
        song(mac / n)
    (mac / "._one.wav").write_bytes(b"\0" * 4096)                    # what macOS leaves next to files on exFAT
    (mac / "notes.txt").write_text("not audio")
    shutil.copy(mac / "one.wav", stick / "already on stick.wav")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler); port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    def call(path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/{path}", data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"}, method="POST" if body is not None else "GET")
        return json.loads(urllib.request.urlopen(req, timeout=60).read())
    def job(path, body):
        jid = call(path, body)["job"]
        for _ in range(600):
            j = call("jobs/" + jid)
            if j["state"] != "running":
                assert j["state"] == "done", j
                return j["result"]
            time.sleep(0.1)
        raise AssertionError("job never finished")

    # 1. a folder plus a single file, plus things that are not songs
    r = job("import/paths", {"paths": [str(mac), str(mac / "loose.wav"), str(mac / "notes.txt"), str(tmp / "gone.wav")]})
    assert r["added"] == 4 and r["already"] == 0 and len(r["ids"]) == 4, r            # loose.wav found twice (folder + file) counts once
    assert r["ignored"] == 2, r                                                        # notes.txt and a path that doesn't exist
    assert r["analysis"]["analyzed"] == 4 and r["analysis"]["failed"] == 0, r
    con = db.connect()
    paths = {x["path"] for x in con.execute("select path from tracks")}
    assert str(mac / "Promos" / "three.wav") in paths and not any("._" in p for p in paths), paths
    assert all(x["anlz"] for x in con.execute("select anlz from tracks")), "every dropped song is analyzed (waveform, grid)"
    # 2. the same drop again changes nothing
    r2 = job("import/paths", {"paths": [str(mac)]})
    assert r2["added"] == 0 and r2["already"] == 4 and "analysis" not in r2 and con.execute("select count(*) from tracks").fetchone()[0] == 4, r2
    # 3. "not on the stick": put two songs on the drive, the list shows the other two
    on = job("import/paths", {"paths": [str(stick / "already on stick.wav")]})["ids"]
    two = con.execute("select id from tracks where path=?", (str(mac / "two.wav"),)).fetchone()[0]
    usbadd.add(con, str(stick), on + [two], [])
    n = call("newtracks/ids", {"target": str(stick)})
    lib = {x["id"]: x["path"] for x in con.execute("select id,path from tracks")}
    names = sorted(pathlib.Path(lib[i]).name for i in n["ids"])
    assert n["on_stick"] == 2 and names == ["loose.wav", "one.wav", "three.wav"], (n, names)   # same audio, different title: still listed
    # 4. a drop onto the drive = import + add: afterwards nothing is missing from it
    usbadd.add(con, str(stick), n["ids"], [])
    assert call("newtracks/ids", {"target": str(stick)})["ids"] == []
    srv.shutdown()
    print("finder drop test OK")


if __name__ == "__main__":
    main()
