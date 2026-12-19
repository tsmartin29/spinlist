"""Throwaway engine for tests/folder_picker_ui_test.js: python tests/folder_picker_ui_server.py TEMP_DIR
Library of 5 missing songs: three sit in the folders the automatic search looks at (Music, Downloads, Desktop of a fake home), one only in
TEMP_DIR/extra (what the test "chooses"), one nowhere. The automatic search is limited to the fake home (never walks /Volumes).
Prints `PORT <n>` and `EXTRA <folder>`, then serves. Never touches the real library."""
import os, pathlib, sys
tmp = pathlib.Path(sys.argv[1]).resolve()
os.environ["CRATEDECK_HOME"] = str(tmp / "lib")
assert "Application Support" not in os.environ["CRATEDECK_HOME"]
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from cratedeck import db, locate, server

home = tmp / "me"
os.environ["HOME"] = str(home)
for d in ("Music", "Downloads", "Desktop"):
    (home / d).mkdir(parents=True, exist_ok=True)
(tmp / "extra").mkdir(exist_ok=True)
locate.auto_roots = lambda: [(d, str(home / d)) for d in ("Music", "Downloads", "Desktop")]
files = {"a.mp3": (home / "Music" / "deep", 1000), "b.mp3": (home / "Downloads", 2000), "c.mp3": (home / "Desktop", 3000), "e.mp3": (tmp / "extra", 4000)}
for name, (folder, size) in files.items():
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(b"a" * size)
con = db.connect()
for name, size in (("a.mp3", 1000), ("b.mp3", 2000), ("c.mp3", 3000), ("d.mp3", 700), ("e.mp3", 4000)):
    con.execute("insert into tracks(path,title,size,missing,analyzed,created,updated) values(?,?,?,1,0,0,0)", (f"/Volumes/OLD/Set/{name}", name[:-4], size))
con.commit(); con.close()
srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
print("PORT", srv.server_address[1], flush=True)
print("EXTRA", tmp / "extra", flush=True)
srv.serve_forever()
