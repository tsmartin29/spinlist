"""'database is locked' while a background pass is running (22 Oct 2026, found in a test build): the first automatic missing-file
search failed with sqlite3.OperationalError at its first write while "Improving beat grids" was running, and the screen stayed on
"Relinking 0/31". Cause: analyze_many (the pass, the analysis jobs) wrote one track and only committed every 10th, so its write
transaction stayed open for minutes between tracks, longer than any other connection waits (30 s).
  1. the relink writes while another connection holds the write lock for longer than its own busy wait: it waits and succeeds
  2. a lock that never lets go ends the job with a plain "busy, try again" error that the screen can offer a retry for
  3. analyze_many keeps no write transaction open between two slow tracks (another connection can write in the gaps)
  4. gridcheck, the same pattern: results are not held back until the 20th
  5. db.flush commits a transaction that has been open too long, and only that
Run: .venv/bin/python tests/db_locked_test.py"""
import os, pathlib, sqlite3, sys, tempfile, threading, time
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
import safe_home
TMP = safe_home.use_temp_home("sl_dblocked_")
from cratedeck import analyze, db, server
safe_home.verify(db)
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)


def holder(seconds):
    """Another connection (the way the grid pass writes): takes the write lock now, lets go after `seconds`."""
    h = sqlite3.connect(str(db.HOME / "library.db"), timeout=5, check_same_thread=False)
    h.execute("begin immediate")
    h.execute("update tracks set updated = updated where 1")
    t = threading.Timer(seconds, lambda: (h.rollback(), h.close()))
    t.start()
    return t


def library(n_missing, music):
    con = db.connect()
    con.execute("pragma busy_timeout=500")          # stands in for the 30 s a real connection waits: far shorter than the lock below
    for i in range(n_missing):
        f = music / f"track{i}.mp3"
        f.write_bytes(b"a" * (1000 + i))
        con.execute("insert into tracks(path,title,size,missing,created,updated) values(?,?,?,1,0,0)", (f"/Volumes/OLD/Set/track{i}.mp3", f"t{i}", 1000 + i))
    con.commit()
    return con


def main():
    music = TMP / "music"; music.mkdir()
    con = library(6, music)

    # 1. the relink waits for the lock instead of failing
    t = holder(2.5)
    t0 = time.time()
    try:
        res = server.relink(con, [str(music)], lambda *a: None)
        check("relink survives a held write lock", res["fixed"] == 6 and res["still_missing"] == 0, res)
        check("it really waited for the lock", time.time() - t0 >= 2.0, time.time() - t0)
    except sqlite3.OperationalError as e:
        check("relink survives a held write lock", False, f"{type(e).__name__}: {e}")
    t.join()
    con.rollback()

    # 2. a lock that does not let go: the job ends with a plain error the screen can retry
    con.execute("delete from tracks"); con.commit()
    for i in range(6):
        con.execute("insert into tracks(path,title,size,missing,created,updated) values(?,?,?,1,0,0)", (f"/Volumes/OLD/Set/track{i}.mp3", f"t{i}", 1000 + i))
    con.commit()
    old_budget = getattr(db, "LOCK_RETRY_SECONDS", None)
    db.LOCK_RETRY_SECONDS = 1.5
    old_timeout = getattr(db, "BUSY_TIMEOUT", None)
    db.BUSY_TIMEOUT = 0.3                         # the wait every new connection has (30 s in the app)
    t = holder(5)
    jid = server.start_job("relink", lambda c, p: server.relink(c, [str(music)], p))
    t0 = time.time()
    while server.JOBS[jid]["state"] == "running" and time.time() - t0 < 30:
        time.sleep(0.2)
    j = server.JOBS[jid]
    check("a lock that never lets go ends the job", j["state"] == "error", j["state"])
    check("the job says it can be retried", j.get("retry") is True, j)
    check("the message is the plain one", j.get("message_code") == "job.db_busy" and "locked" not in j.get("message", "").lower(), j.get("message"))
    t.join()
    if old_budget is not None:
        db.LOCK_RETRY_SECONDS = old_budget
    if old_timeout is not None:
        db.BUSY_TIMEOUT = old_timeout

    # 3. analyze_many: no write transaction open between two slow tracks
    con.execute("delete from tracks"); con.commit()
    ids = [con.execute("insert into tracks(path,title,created,updated) values(?,?,0,0)", (f"/x/{i}.mp3", f"s{i}")).lastrowid for i in range(14)]
    con.commit()
    real_worker = analyze.analyze_worker
    analyze.analyze_worker = lambda a: (time.sleep(0.25), (a[0], 120.0, None))[1]       # a slow analysis
    errors, tries = [], [0]
    stop = threading.Event()

    def other_writer():                      # the person's own edit / the relink, in the gaps, with a short wait of its own
        c = sqlite3.connect(str(db.HOME / "library.db"), timeout=0.05)
        while not stop.is_set():
            tries[0] += 1
            try:
                c.execute("update tracks set comment='x' where id=?", (ids[0],)); c.commit()
            except sqlite3.OperationalError as e:
                errors.append(str(e)); c.rollback()
            time.sleep(0.05)
        c.close()
    th = threading.Thread(target=other_writer); th.start()
    def store(c, tid, s):
        c.execute("update tracks set bpm=? where id=?", (s, tid)); return True
    try:
        r = analyze.analyze_many(con, ids, TMP / "anlz", workers=1, store=store)
    finally:
        stop.set(); th.join(); analyze.analyze_worker = real_worker
    check("analyze_many stored every track", r["analyzed"] == 14, r)
    check("another connection could write between the tracks", not errors, f"{len(errors)} of {tries[0]} writes locked, e.g. {errors[:1]}")

    # 4. gridcheck: the same
    from cratedeck import gridcheck
    con.execute("update tracks set anlz='/x', missing=0"); con.commit()
    real_gw = gridcheck.worker
    gridcheck.worker = None
    class Pool:                                   # in-process stand-in for the process pool: slow results, one by one
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def imap_unordered(self, f, rows, chunksize=1):
            for tid, path, anlz in rows:
                time.sleep(0.2)
                yield tid, dict(status="ok"), None
    import multiprocessing as mp
    real_pool, real_exists = mp.Pool, os.path.exists
    mp.Pool = Pool; os.path.exists = lambda p: True if str(p).startswith("/x/") else real_exists(p)
    errors.clear(); stop.clear()
    th = threading.Thread(target=other_writer); th.start()
    try:
        gridcheck.run(con)
    finally:
        stop.set(); th.join(); mp.Pool = real_pool; os.path.exists = real_exists; gridcheck.worker = real_gw
    check("gridcheck leaves gaps for other writers", not errors, f"{len(errors)} writes locked, e.g. {errors[:1]}")

    # 5. db.flush
    try:
        c = db.connect()
        c.execute("insert into tracks(path,title,created,updated) values('/y/1.mp3','y',0,0)")
        check("flush leaves a young transaction open", c.flush(5) is False and c.in_transaction)
        time.sleep(0.3)
        check("flush commits an old one", c.flush(0.2) is True and not c.in_transaction)
        check("flush with nothing open does nothing", c.flush(0) is False)
        c.close()
    except AttributeError as e:
        check("db.flush exists", False, str(e))

    print(f"db locked: {ok} ok, {fail} failed")
    sys.exit(1 if fail else 0)


main()
