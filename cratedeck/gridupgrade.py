"""Upgrade grids to the new engine (SpinList 1.2.0): the person's own, undoable choice. Nothing here runs by itself.

SpinList 1.2.0 finds beats with a new engine (analyze.AI_GRID, beatgrid_ai.py). Tracks analysed from now on get its grid. A library made
by an earlier SpinList is never re-gridded on upgrade: the background pass (reanalysis.py) keeps writing the 1.1 grid. This module offers
the upgrade for the existing tracks and does it only when the person asks.

What it changes, per track: the beat grid only (the DAT's PQTZ and the EXT's PQT2 chunks), the track's BPM and its analysis version.
Never: cues (hot cues, memory cues, automatic cues), the key, the energy, the waveforms, ratings, playlists, the audio file.

Which grids are upgraded: tracks SpinList analysed itself (analyze.is_own_analysis) at the 1.1.2 analysis or newer. Skipped, and left
byte for byte as they are, every track whose grid or tempo the person set:
  - a grid edited in SpinList or fixed by Grid check (the .orig marker beside the analysis files, gridedit.MARK);
  - a BPM typed in (tracks.bpm_user);
  - any grid that no longer matches the automatic grid SpinList last wrote (tracks.grid_sig, gridedit.grid_sig). Tracks analysed before
    1.2.0 have no fingerprint yet: backfill_sigs() records the grid they have at the first 1.2.0 launch (every earlier edit left the
    .orig marker, so what it records is SpinList's own); a track with neither a marker nor a fingerprint is treated as edited.
Rekordbox's and Serato's imported grids are not SpinList's and never qualify.

Safety: before the first track is changed, a snapshot is written (db.HOME/grid_snapshots/<time>.db: every track's old grid chunks, BPM,
version and fingerprint) and a library snapshot (backup.py, "before grid upgrade"). "Undo grid upgrade" puts the old chunks back for
every track that was not edited since. A quit part-way through is recovered on the next start (rows marked 'writing' are rolled back).
Exports: the exporter compares file contents, so the next export to a USB drive carries the new grids.
"""
import json
import os
import pathlib
import sqlite3
import threading
import time

from . import analyze, anlz, db, gridedit, msgs
from .msgs import Msg

STATUS = dict(state="idle", done=0, total=0, message="", message_code=None)     # live state for the UI (GET /api/grid-upgrade)
_lock = threading.Lock()


def _dir():
    d = db.HOME / "grid_snapshots"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ------------------------------------------------------------------ the grid in the files
def read_chunks(d):
    """The grid chunks in analysis folder `d` as raw bytes: dict(pqtz, pqt2 or None); None without a grid."""
    d = pathlib.Path(d)
    try:
        pqtz = next((raw for tag, raw in anlz.split((d / "ANLZ0000.DAT").read_bytes())[1] if tag == b"PQTZ"), None)
        ext = d / "ANLZ0000.EXT"
        pqt2 = next((raw for tag, raw in anlz.split(ext.read_bytes())[1] if tag == b"PQT2"), None) if ext.exists() else None
    except (OSError, ValueError):
        return None
    return None if pqtz is None else dict(pqtz=pqtz, pqt2=pqt2)


def is_edited(row, d):
    """Did the person set this track's grid or tempo? `row` has bpm_user and grid_sig; `d` is the analysis folder. Conservative: anything
    that cannot be shown to be SpinList's own automatic grid counts as edited."""
    if (row["bpm_user"] or 0) == 1:
        return True
    if (pathlib.Path(d) / gridedit.MARK).exists():
        return True
    if not row["grid_sig"]:
        return True
    return gridedit.grid_sig(d) != row["grid_sig"]


def backfill_sigs(con, store_root):
    """Record the grid of every SpinList-analysed track that has no fingerprint yet and no edit marker (1.2.0's first launch: every
    earlier edit left the .orig marker, so the grid found now is SpinList's own). Cheap: reads two small files per track. Returns the count."""
    store = pathlib.Path(store_root).expanduser().resolve() / "anlz"
    n = 0
    rows = con.execute("select id, anlz from tracks where anlz is not null and anlz != '' and grid_sig is null").fetchall()
    for r in rows:
        d = pathlib.Path(r["anlz"])
        try:
            if d.resolve().parent != store or (d / gridedit.MARK).exists() or not analyze.is_own_analysis(d):
                continue
        except OSError:
            continue
        sig = gridedit.grid_sig(d)
        if sig:
            con.execute("update tracks set grid_sig=? where id=? and grid_sig is null", (sig, r["id"]))
            n += 1
            con.flush()                                          # a file read per track: do not hold the write lock meanwhile (db.py)
    con.commit()
    return n


# ------------------------------------------------------------------ which tracks
def classify(con, store_root):
    """Sort every track. Returns dict of id lists: upgrade (will be upgraded), edited (the person set the grid or BPM: kept as it is),
    missing (audio file not available: picked up later), waiting (older analysis: the background pass brings it to the 1.1.2 analysis
    first), current (already on the new engine), other (not SpinList's own analysis, trashed, no grid). Reads only file headers."""
    store = pathlib.Path(store_root).expanduser().resolve() / "anlz"
    out = {k: [] for k in ("upgrade", "edited", "missing", "waiting", "current", "other")}
    rows = con.execute("select id, path, anlz, analysis_ver, bpm_user, grid_sig, coalesce(trashed,0) trashed from tracks order by id").fetchall()
    for r in rows:
        tid = r["id"]
        if not r["anlz"] or r["trashed"]:
            out["other"].append(tid)
            continue
        ver = r["analysis_ver"] or 0
        if ver >= analyze.ANALYSIS_VERSION:
            out["current"].append(tid)
            continue
        d = pathlib.Path(r["anlz"])
        try:
            inside = d.resolve().parent == store
        except OSError:
            inside = False
        if not inside or not analyze.is_own_analysis(d) or read_chunks(d) is None:
            out["other"].append(tid)
            continue
        if ver < analyze.BASE_VERSION:
            out["waiting"].append(tid)
            continue
        if is_edited(r, d):
            out["edited"].append(tid)
            continue
        try:
            st = os.stat(r["path"])
        except OSError:
            st = None
        (out["missing"] if st is None or st.st_size == 0 else out["upgrade"]).append(tid)
    return out


# ------------------------------------------------------------------ the snapshot
SNAP_SCHEMA = """
create table if not exists info(k text primary key, v text);
create table if not exists tracks(track_id integer primary key, old_pqtz blob, old_pqt2 blob, old_bpm real, old_ver integer, old_sig text,
                                  new_sig text, new_bpm real, state text);   -- state: pending | writing | done | skipped | undone
"""


def _snap_open(name):
    c = sqlite3.connect(str(_dir() / name), timeout=30)
    c.row_factory = sqlite3.Row
    c.executescript(SNAP_SCHEMA)
    return c


def snapshots():
    """Grid-upgrade snapshots, newest first: [dict(name, when, tracks, upgraded, undone)]."""
    out = []
    for f in sorted(_dir().glob("*.db"), reverse=True):
        try:
            c = _snap_open(f.name)
            n = c.execute("select count(*) from tracks").fetchone()[0]
            up = c.execute("select count(*) from tracks where state='done'").fetchone()[0]
            un = c.execute("select count(*) from tracks where state='undone'").fetchone()[0]
            info = {r["k"]: r["v"] for r in c.execute("select k, v from info")}
            c.close()
        except sqlite3.Error:
            continue
        out.append(dict(name=f.name, when=info.get("when", ""), tracks=n, upgraded=up, undone=un))
    return out


def _snapshot(con, ids):
    """Write the snapshot of every track in `ids` before anything is changed. Returns its file name."""
    name = time.strftime("%Y%m%d-%H%M%S") + ".db"
    c = _snap_open(name)
    c.execute("insert or replace into info values('when', ?)", (time.strftime("%Y-%m-%d %H:%M:%S"),))
    c.execute("insert or replace into info values('engine', ?)", (str(analyze.ANALYSIS_VERSION),))
    for tid in ids:
        r = con.execute("select anlz, bpm, analysis_ver, grid_sig from tracks where id=?", (tid,)).fetchone()
        ch = read_chunks(r["anlz"]) if r and r["anlz"] else None
        if ch is None:
            continue
        c.execute("insert or replace into tracks(track_id, old_pqtz, old_pqt2, old_bpm, old_ver, old_sig, state) values(?,?,?,?,?,?,'pending')",
                  (tid, ch["pqtz"], ch["pqt2"], r["bpm"], r["analysis_ver"], r["grid_sig"]))
    c.commit()
    c.close()
    return name


# ------------------------------------------------------------------ the upgrade
def _grid_worker(args):
    """Pool worker: (id, path) -> (id, new grid | None, error | None). Only the grid is computed (no key, no waveforms)."""
    tid, path = args
    try:
        x = analyze.decode(path)
        r = analyze.analyze_x(x, key=False, full=False, ai_grid=True)
        return tid, dict(beats_ms=r["beats_ms"], beat_bpms=r.get("beat_bpms"), bpm=r["bpm"], downbeat_phase=r["downbeat_phase"]), None
    except Exception as e:
        return tid, None, f"{type(e).__name__}: {str(e)[:140]}"


def _apply(con, snap, tid, grid):
    """Write the new grid into the track's files and its row. Returns 'done', or 'skipped' when the person edited it meanwhile."""
    r = con.execute("select anlz, bpm_user, grid_sig from tracks where id=?", (tid,)).fetchone()
    if r is None or not r["anlz"]:
        return "skipped"
    d = pathlib.Path(r["anlz"])
    if is_edited(r, d) or not analyze.is_own_analysis(d):        # checked again just before writing
        return "skipped"
    pqtz, pqt2 = analyze.grid_chunks(grid)
    snap.execute("update tracks set state='writing' where track_id=?", (tid,))
    snap.commit()
    gridedit.put_user_grid(d, dict(pqtz=pqtz, pqt2=pqt2))
    sig = gridedit.grid_sig(d)
    con.execute("update tracks set bpm=?, analysis_ver=?, grid_sig=? where id=?", (round(grid["bpm"], 2), analyze.ANALYSIS_VERSION, sig, tid))
    con.commit()
    snap.execute("update tracks set state='done', new_sig=?, new_bpm=? where track_id=?", (sig, con.execute("select bpm from tracks where id=?", (tid,)).fetchone()[0], tid))
    snap.commit()
    return "done"


def recover(con):
    """A quit part-way through a track's write: roll those rows back to the snapshot's grid. Returns how many."""
    n = 0
    for s in snapshots():
        c = _snap_open(s["name"])
        for r in c.execute("select * from tracks where state='writing'").fetchall():
            row = con.execute("select anlz from tracks where id=?", (r["track_id"],)).fetchone()
            if row and row["anlz"]:
                gridedit.put_user_grid(pathlib.Path(row["anlz"]), dict(pqtz=r["old_pqtz"], pqt2=r["old_pqt2"]))
                c.execute("update tracks set state='pending' where track_id=?", (r["track_id"],))
                n += 1
        c.commit()
        c.close()
    return n


def run(con, store_root, workers=None, progress=None, stop=None, batch=40, snapshot_library=True, busy=None):
    """Upgrade every track classify() lists as 'upgrade'. Returns dict(upgraded, edited, failed, missing, waiting, snapshot).
    Does nothing when nothing qualifies, or while the background pass is still running. busy(): waits (between batches) while the person
    runs an import, export or analysis, like the background pass."""
    from . import reanalysis
    if not _lock.acquire(blocking=False):
        return dict(upgraded=0, error=Msg("A grid upgrade is already running.", "gridup.err.running"))
    try:
        if reanalysis.STATUS.get("state") in ("running", "paused"):
            return dict(upgraded=0, error=Msg("SpinList is still updating your tracks in the background. Try again when that has finished.", "gridup.err.busy"))
        recover(con)
        backfill_sigs(con, store_root)
        cls = classify(con, store_root)
        ids = cls["upgrade"]
        got = dict(upgraded=0, edited=len(cls["edited"]), failed=0, missing=len(cls["missing"]), waiting=len(cls["waiting"]), snapshot=None)
        if not ids:
            return got
        STATUS.update(state="running", total=len(ids), done=0)
        msgs.put(STATUS, "message", Msg("Saving a backup before upgrading", "gridup.saving"))
        if snapshot_library:
            from . import backup
            backup.snapshot("before-grid-upgrade")
        got["snapshot"] = snap_name = _snapshot(con, ids)
        snap = _snap_open(snap_name)
        msgs.put(STATUS, "message", Msg("Upgrading grids", "gridup.working"))
        import multiprocessing as mp
        from . import workers as _workers
        w = workers or _workers.pool_size("analyze", len(ids))
        ok = 0
        done = 0
        paths = {}
        for tid in ids:
            paths[tid] = con.execute("select path from tracks where id=?", (tid,)).fetchone()["path"]

        def take(tid, grid, err):
            nonlocal ok, done
            done += 1
            if grid is None:
                got["failed"] += 1
                snap.execute("update tracks set state='skipped' where track_id=?", (tid,))
            else:
                st = _apply(con, snap, tid, grid)
                if st == "done":
                    ok += 1
                else:
                    got["edited"] += 1
                    snap.execute("update tracks set state='skipped' where track_id=?", (tid,))
            if done % 10 == 0:
                snap.commit()
                con.commit()
            STATUS.update(done=done)
            if progress:
                progress(done, len(ids), Msg("Upgrading grids", "gridup.working"))

        for i in range(0, len(ids), batch):
            if stop and stop():
                break
            while busy and busy():
                msgs.put(STATUS, "message", Msg("Paused while your other job runs", "reanalysis.paused_busy"))
                time.sleep(3)
            msgs.put(STATUS, "message", Msg("Upgrading grids", "gridup.working"))
            chunk = [(t, paths[t]) for t in ids[i:i + batch]]
            if w == 1:
                for a in chunk:
                    t, g, e = _grid_worker(a)
                    take(t, g, e)
            else:
                workers = min(w, len(chunk))           # w comes from workers.pool_size (memory-aware)
                with mp.Pool(workers, initializer=analyze._low_priority, maxtasksperchild=_workers.MAX_TASKS_PER_WORKER) as pool:
                    for t, g, e in pool.imap_unordered(_grid_worker, chunk, chunksize=1):
                        take(t, g, e)
        snap.commit()
        snap.close()
        con.commit()
        got["upgraded"] = ok
        st = _state(con)
        st["last"] = dict(snapshot=snap_name, upgraded=ok, edited=got["edited"], failed=got["failed"], when=time.strftime("%Y-%m-%d %H:%M:%S"), seen=False)
        st["offer_dismissed"] = True
        _save(con, st)
        invalidate()
        STATUS.update(state="done", done=done, message="", message_code=None)
        return got
    except Exception as e:
        STATUS.update(state="error")
        msgs.put(STATUS, "message", e, f"{type(e).__name__}: ")
        raise
    finally:
        if STATUS["state"] == "running":
            STATUS.update(state="idle")
        _lock.release()


def start(store_root=None, busy=None, workers=None):
    """Run the upgrade in a background thread (the window polls status()). Returns dict(started) or dict(error)."""
    if STATUS["state"] in ("running", "undoing"):
        return dict(started=False, error=Msg("A grid upgrade is already running.", "gridup.err.running"))
    from . import reanalysis
    if reanalysis.STATUS.get("state") in ("running", "paused"):
        return dict(started=False, error=Msg("SpinList is still updating your tracks in the background. Try again when that has finished.", "gridup.err.busy"))

    def go():
        c = db.connect()
        try:
            run(c, store_root or db.HOME, workers=workers, busy=busy)
        except Exception as e:
            try:
                from . import crashlog
                crashlog.record("gridupgrade", e, "upgrade grids")
            except Exception:
                pass
        finally:
            c.close()
    STATUS.update(state="running", done=0, total=0)
    msgs.put(STATUS, "message", Msg("Saving a backup before upgrading", "gridup.saving"))
    threading.Thread(target=go, daemon=True, name="gridupgrade").start()
    return dict(started=True)


# ------------------------------------------------------------------ undo
def undo(con, store_root=None, name=None):
    """Put the old grids back (the newest snapshot that still has upgraded tracks, or `name`). A track the person edited since the
    upgrade (marker, BPM typed, or a grid that is no longer the one the upgrade wrote) keeps their edit. Returns dict(restored, kept)."""
    ss = [s for s in snapshots() if s["upgraded"] > 0 and (name is None or s["name"] == name)]
    if not ss:
        return dict(restored=0, kept=0)
    with _lock:
        STATUS.update(state="undoing", total=ss[0]["upgraded"], done=0)
        msgs.put(STATUS, "message", Msg("Putting the old grids back", "gridup.undoing"))
        try:
            c = _snap_open(ss[0]["name"])
            restored = kept = 0
            for r in c.execute("select * from tracks where state='done'").fetchall():
                tid = r["track_id"]
                row = con.execute("select anlz, bpm_user, grid_sig from tracks where id=?", (tid,)).fetchone()
                if row is None or not row["anlz"]:
                    continue
                d = pathlib.Path(row["anlz"])
                if (row["bpm_user"] or 0) == 1 or (d / gridedit.MARK).exists() or gridedit.grid_sig(d) != r["new_sig"]:
                    kept += 1                                   # edited since the upgrade: the person's grid stays
                    continue
                gridedit.put_user_grid(d, dict(pqtz=r["old_pqtz"], pqt2=r["old_pqt2"]))
                con.execute("update tracks set bpm=?, analysis_ver=?, grid_sig=? where id=?", (r["old_bpm"], r["old_ver"], r["old_sig"], tid))
                c.execute("update tracks set state='undone' where track_id=?", (tid,))
                restored += 1
                STATUS.update(done=restored + kept)
            con.commit()
            c.commit()
            c.close()
            st = _state(con)
            st["last"] = dict(snapshot=ss[0]["name"], undone=restored, kept=kept, when=time.strftime("%Y-%m-%d %H:%M:%S"), seen=False)
            _save(con, st)
            invalidate()
            STATUS.update(state="done", message="", message_code=None)
            return dict(restored=restored, kept=kept)
        finally:
            if STATUS["state"] == "undoing":
                STATUS.update(state="idle")


# ------------------------------------------------------------------ state shown in the window
def _state(con):
    return db.get_setting(con, "grid_upgrade", None) or {}


def _save(con, st):
    db.set_setting(con, "grid_upgrade", st)


_cache = dict(counts=None, at=0.0, busy=False)


def invalidate():
    _cache["at"] = 0.0


def _refresh(store_root):
    c = db.connect()
    try:
        cls = classify(c, store_root)
        _cache.update(counts={k: len(v) for k, v in cls.items() if k != "other"}, at=time.time())
    except Exception:
        _cache["at"] = 0.0
    finally:
        c.close()
        _cache["busy"] = False


def counts(store_root, wait=False, max_age=300):
    """How many tracks can be upgraded / keep their edited grid / wait for the background pass / are on the new engine. Sorting a big
    library reads every track's analysis files (seconds to minutes), so the window gets the last result and a new one is made in a thread
    (None until the first one is ready). wait=True computes it here (tests)."""
    if wait:
        _cache["busy"] = False
        c0 = _conn()
        try:
            cls = classify(c0, store_root)
        finally:
            c0.close()
        _cache.update(counts={k: len(v) for k, v in cls.items() if k != "other"}, at=time.time())
    elif not _cache["busy"] and (_cache["counts"] is None or time.time() - _cache["at"] > max_age):
        _cache["busy"] = True
        threading.Thread(target=_refresh, args=(store_root,), daemon=True, name="gridcounts").start()
    return _cache["counts"]


def _conn():
    return db.connect()


def status(con, store_root=None, wait=False):
    """For the window (GET /api/grid-upgrade): how many tracks can be upgraded and how many keep their edited grid (counts is None while the
    first count is being made: checking), the running job, whether to offer the upgrade (once, until dismissed), and the last result with its undo."""
    store_root = store_root or db.HOME
    st = _state(con)
    running = STATUS["state"] in ("running", "undoing")
    if running:
        c = dict(upgrade=STATUS.get("total", 0), edited=0, missing=0, waiting=0, current=0)
    else:
        c = counts(store_root, wait=wait)
    snaps = snapshots()
    undoable = next((s for s in snaps if s["upgraded"] > 0), None)
    last = st.get("last")
    n_up = (c or {}).get("upgrade", 0)
    out = dict(STATUS, counts=c or dict(upgrade=0, edited=0, missing=0, waiting=0, current=0), checking=c is None and not running,
               can_upgrade=bool(c) and n_up > 0 and not running,
               offer=bool(c) and n_up > 0 and not st.get("offer_dismissed") and not running,
               undo=dict(snapshot=undoable["name"], tracks=undoable["upgraded"], when=undoable["when"]) if undoable and not running else None,
               last=last if last and not last.get("seen") else None)
    return out


def dismiss_offer(con):
    st = _state(con)
    st["offer_dismissed"] = True
    _save(con, st)
    return dict(ok=True)


def mark_seen(con):
    st = _state(con)
    if st.get("last"):
        st["last"]["seen"] = True
    _save(con, st)
    return dict(ok=True)
