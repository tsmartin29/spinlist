"""Keep every test away from your real SpinList library.

At the very top of a test, before anything from cratedeck is imported:

    import safe_home
    TMP = safe_home.use_temp_home("sl_mytest_")        # CRATEDECK_HOME -> a fresh temp folder (TMP / "home")
    from cratedeck import db
    safe_home.verify(db)                               # refuses to run unless cratedeck really points at that temp folder

To test on your real data, read only:

    lib = safe_home.copy_real_library(TMP)             # SQLite's backup API from a ?mode=ro connection; None when there is no library
    con = db.connect(lib)
    safe_home.copy_analysis(con, ids, TMP / "anlz")    # copies only those tracks' analysis folders and points the copy at them

The real library.db is only ever opened read-only by SQLite (never copied as a file, never written), and the real anlz/ folders are only
read, by copytree, for the tracks a test asks for.
"""
import os
import pathlib
import shutil
import sqlite3
import tempfile

REAL_HOME = pathlib.Path("~/Library/Application Support/BoothProof").expanduser()


def use_temp_home(prefix="sl_test_"):
    """Point CRATEDECK_HOME at a new temp folder. Call before importing cratedeck. Returns the temp root (the library is root / "home")."""
    import atexit
    tmp = pathlib.Path(tempfile.mkdtemp(prefix=prefix))
    os.environ["CRATEDECK_HOME"] = str(tmp / "home")
    atexit.register(shutil.rmtree, tmp, True)                # removed when the test ends
    return tmp


def verify(db):
    """Stop the test unless cratedeck's library folder is the temp folder chosen by use_temp_home (and not the real one)."""
    home = pathlib.Path(db.HOME)
    want = pathlib.Path(os.environ.get("CRATEDECK_HOME", "/nonexistent"))
    real = REAL_HOME.resolve()
    if home.resolve() != want.resolve() or home.resolve() == real or real in home.resolve().parents:
        raise SystemExit(f"refusing to run: the library folder is {db.HOME}, not this test's own")


def copy_real_library(dest):
    """A consistent copy of your library.db in dest / "real_copy", made by SQLite's backup API from a read-only connection.
    Returns its path, or None when there is no library on this Mac."""
    src_path = REAL_HOME / "library.db"
    if not src_path.is_file():
        return None
    out = pathlib.Path(dest) / "real_copy" / "library.db"
    out.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(f"{src_path.as_uri()}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(str(out))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return out


def copy_analysis(con, ids, dest):
    """Copy the analysis folders of tracks `ids` into dest/<id> and point the (copied) library at them. Returns how many were copied."""
    dest = pathlib.Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    for tid in ids:
        r = con.execute("select anlz from tracks where id=?", (tid,)).fetchone()
        if not r or not r[0]:
            continue
        d = dest / str(tid)
        if not pathlib.Path(r[0]).is_dir():              # no folder to copy: point the copy at an empty spot in dest, never at the real store
            con.execute("update tracks set anlz=? where id=?", (str(d), tid))
            continue
        shutil.copytree(r[0], d, dirs_exist_ok=True)
        con.execute("update tracks set anlz=? where id=?", (str(d), tid))
        n += 1
    con.commit()
    return n
