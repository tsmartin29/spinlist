"""Missing files are searched for automatically (21 Oct 2026): Music, Downloads, Desktop and mounted drives, by file name + size
(length breaks a tie), NFC/NFD spelling of names, a cap, no moves or writes of music; the manual relink with chosen folders still works."""
import os, pathlib, sys, tempfile, unicodedata
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
tmp = pathlib.Path(tempfile.mkdtemp())
os.environ["CRATEDECK_HOME"] = str(tmp / "home")
from cratedeck import db, locate, server

def put(path, n, fill=b"a"):
    path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(fill * n)

def main():
    home = tmp / "me"; vols = tmp / "vols"
    for d in ("Music", "Downloads", "Desktop"): (home / d).mkdir(parents=True)
    (vols / "STICK").mkdir(parents=True)
    os.environ["HOME"] = str(home)
    # auto_roots on this Mac: the person's folders come first, then /Volumes/*; here only check the order/labels of the home part
    r = locate.auto_roots()
    assert [x[0] for x in r[:3]] == ["Music", "Downloads", "Desktop"] or not os.path.isdir(os.path.expanduser("~/Music")), r

    con = db.connect()
    def add(path, size, dur=0):
        con.execute("insert into tracks(path,title,size,duration,missing,created,updated) values(?,?,?,?,1,0,0)", (path, pathlib.Path(path).stem, size, dur))
    gone = "/Volumes/OLD/Set"
    add(f"{gone}/one.mp3", 1000); add(f"{gone}/two.mp3", 2000); add(f"{gone}/three.mp3", 3000)
    add(f"{gone}/Café Del Mar.mp3", 500); add(f"{gone}/nowhere.mp3", 700); add(f"{gone}/same.mp3", 900)
    con.commit()
    put(home / "Music" / "deep" / "one.mp3", 1000)                  # right size
    put(home / "Downloads" / "two.mp3", 20000)                       # same name, wrong size: not it
    put(vols / "STICK" / "x" / "three.MP3", 3000)                   # case differs
    put(vols / "STICK" / unicodedata.normalize("NFD", "Café Del Mar.mp3"), 500)   # other Unicode spelling
    put(home / "Desktop" / "same.mp3", 900)
    con.execute("insert into tracks(path,title,size,missing,created,updated) values(?,?,?,0,0,0)", (str(home / "Desktop" / "same.mp3"), "dup", 900))  # already another track's file
    con.commit()

    idx, info = locate.build_index([("Music", str(home / "Music")), ("Downloads", str(home / "Downloads")), ("STICK", str(vols / "STICK")), ("Desktop", str(home / "Desktop"))],
                                   {locate.name_key(n) for n in ("one.mp3", "two.mp3", "three.mp3", "Café Del Mar.mp3", "same.mp3")}, None, auto=True)
    assert info["searched"] == ["Music", "Downloads", "STICK", "Desktop"] and not info["capped"], info
    assert len(idx[locate.name_key("two.mp3")]) == 1
    # drive the real relink with the index roots (auto=False + explicit roots keeps the test off the real /Volumes)
    seen = []
    res = server.relink(con, [str(home / "Music"), str(home / "Downloads"), str(vols), str(home / "Desktop")], lambda i, n, m="": seen.append(str(m)))
    assert res["total"] == 6 and res["fixed"] == 3, res
    paths = {r["path"] for r in con.execute("select path from tracks where missing=0")}
    assert str(home / "Music" / "deep" / "one.mp3") in paths
    assert any(p.endswith("three.MP3") for p in paths)
    assert any(unicodedata.normalize("NFC", p).endswith("Café Del Mar.mp3") for p in paths)
    left = {pathlib.Path(r["path"]).name for r in con.execute("select path from tracks where missing=1")}
    assert left == {"two.mp3", "nowhere.mp3", "same.mp3"}, left          # wrong size, not found, and a file another track already owns
    assert res["still_missing"] == 3 and res["total"] == 6
    assert (home / "Music" / "deep" / "one.mp3").stat().st_size == 1000    # nothing was touched

    # cap: a deadline in the past stops the walk and says so
    old = locate.TOTAL_SECONDS
    locate.TOTAL_SECONDS = -1
    _, info = locate.build_index([("Music", str(home / "Music"))], {"one.mp3"}, None, auto=True)
    locate.TOTAL_SECONDS = old
    assert info["capped"] and info["searched"] == [], info
    # existing(): the other Unicode spelling of a stored path is found
    assert locate.existing(str(vols / "STICK" / "Café Del Mar.mp3"))
    assert locate.existing(str(vols / "STICK" / "nope.mp3")) is None
    print("relink auto: OK")

main()
