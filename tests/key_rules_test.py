"""Which key a track ends up with (next release): SpinList's estimate replaces a tag key, a typed key is never overwritten, and a
Rekordbox import keeps Rekordbox's key.

    python key_rules_test.py [package]        # package: cratedeck (default) or nextgrid (the work copy)
Runs in a temp library (safe_home); never touches yours.
"""
import pathlib
import sys

sys.dont_write_bytecode = True
HERE = pathlib.Path(__file__).resolve().parent
PKG = sys.argv[1] if len(sys.argv) > 1 else "cratedeck"
sys.path.insert(0, str(HERE))                                      # safe_home (tests/)
sys.path.insert(0, str(HERE.parent))                               # cratedeck
import importlib

import safe_home

TMP = safe_home.use_temp_home("sl_keyrules_")
db = importlib.import_module(PKG + ".db")
safe_home.verify(db)
A = importlib.import_module(PKG + ".analyze")
server = importlib.import_module(PKG + ".server")


con = db.connect()


def add(path, key=None, rb_id=None, analyzed=0):
    con.execute("insert into tracks(path, title, key, rb_id, analyzed) values(?,?,?,?,?)", (path, path, key, rb_id, analyzed))
    return con.execute("select id from tracks where path=?", (path,)).fetchone()[0]


def analysed(tid, key):
    """What a finished analysis writes (the store_summary path, used by background and parallel analysis)."""
    A.store_summary(con, tid, dict(bpm=128.0, key=key, energy=5, anlz="", duration=200.0, feat="{}", ver=A.ANALYSIS_VERSION))


def key(tid):
    return con.execute("select key from tracks where id=?", (tid,)).fetchone()[0]


fails = []


def check(name, got, want):
    print(("ok   " if got == want else "FAIL ") + f"{name}: {got} (want {want})")
    if got != want:
        fails.append(name)


# 1 the estimate replaces a key from the file's tags (tags are often Rekordbox's or Beatport's, both less accurate)
t1 = add("/m/bought.mp3", key="8A")
analysed(t1, "3B")
check("estimate replaces a tag key", key(t1), "3B")

# 2 no store key: the estimate is used
t2 = add("/m/own.wav")
analysed(t2, "3B")
check("estimate used without a store key", key(t2), "3B")

# 3 a typed key wins over both, also on re-analysis
t3 = add("/m/typed.mp3", key="8A")
server.update_track(con, t3, {"key": "5A"})
analysed(t3, "3B")
check("typed key kept after re-analysis", key(t3), "5A")
check("typed key marked", con.execute("select key_user from tracks where id=?", (t3,)).fetchone()[0], 1)

# 4 Rekordbox import keeps Rekordbox's key (e.g. after Grid check > Fix re-analyses it)
t4 = add("/m/rb.mp3", key="11A", rb_id="123")
analysed(t4, "3B")
check("rekordbox key kept", key(t4), "11A")

print("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
