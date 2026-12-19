import pathlib, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home
_SAFE = safe_home.use_temp_home("sl_purchases_")     # the library folder is a temp one, never yours
from cratedeck import db, purchases as P
safe_home.verify(db)

con = db.connect(pathlib.Path(tempfile.mkdtemp()) / "t.db")
def add(t, a, mix="", isrc=None, missing=0):
    con.execute("insert into tracks(path,title,artist,mix_name,isrc,missing) values(?,?,?,?,?,?)", (f"/x/{t}{a}{mix}", t, a, mix, isrc, missing))
add("Beat Sintético (Original Mix)", "GP DA ZL, MC DO JOB"); add("Hype (Club Mix)", "Dj Foo")
add("Gone", "Some Artist", missing=1); add("Zed", "Q", "", "USABC1234567"); con.commit()
P.import_text(con, 'Track name,Artist name,Album,ISRC\nBeat Sintético (Original Mix),"GP DA ZL, MC DO JOB",A,\nHype (Extended Mix),Dj Foo,B,\n'
              'Gone (Original Mix),Some Artist,C,\nZed (Radio Edit),Somebody,D,usabc1234567\nTotally New,New Guy,E,\n')
r = P.import_text(con, "1. Dj Foo - Hype (Club Mix) [126 BPM]\nTotally New - New Guy")
st = {(p["artist"], p["title"], p["mix"]): p["status"] for p in P.compare(con)["items"]}
assert st[("GP DA ZL, MC DO JOB", "Beat Sintético", "Original Mix")] == "owned"
assert st[("Dj Foo", "Hype", "Extended Mix")] == "other_mix"
assert st[("Dj Foo", "Hype", "Club Mix")] == "owned"
assert st[("Some Artist", "Gone", "Original Mix")] == "file_missing"
assert st[("Somebody", "Zed", "Radio Edit")] == "owned"          # matched by ISRC
assert st[("New Guy", "Totally New", "")] == "missing"
assert P.import_text(con, "Dj Foo - Hype (Club Mix)")["added"] == 0   # re-import adds nothing
print("purchases test OK")
