"""The stem-splitting queue: ONE song at a time (splitting is heavy: memguard RULES.md), in order, with progress and cancel.

Each item: analyse the original first if it has no analysis (stems inherit its grid), split it (splitter.py: child process at
background priority, paused while memory is low), then save the stems as library tracks (stems.py). While the queue works, a
running job of kind "analyze" is listed in server.JOBS, so SpinList's own background re-analysis waits instead of running beside
it, and a restore from backup waits too."""
import itertools
import pathlib
import shutil
import threading
import time
import traceback

from . import db, msgs, splitter, stems
from .msgs import Msg

_LOCK = threading.RLock()
ITEMS = []                       # dicts, oldest first; finished ones kept (last KEEP) for the status list
KEEP = 60
_ids = itertools.count(1)
_wake = threading.Event()
_worker = None
_current = {"item": None, "control": None}


def _job_marker(on):
    """Tell server.py's background re-analysis that something heavy is running."""
    try:
        from . import server
    except Exception:
        return
    if on and "stems" not in server.JOBS:
        server.JOBS["stems"] = dict(id="stems", kind="analyze", state="running", done=0, total=0, message="Splitting stems", result=None, started=time.time())
        msgs.put(server.JOBS["stems"], "message", Msg("Splitting stems", "stems.splitting"))
    elif not on and "stems" in server.JOBS:
        server.JOBS.pop("stems", None)


def submit(con, track_ids, kinds, fmt="wav", out_dir=None):
    stems.ensure(con)
    kinds = [k for k in splitter.KINDS if k in set(kinds or [])]
    if not kinds:
        raise ValueError(Msg("Choose at least one stem.", "stems.err.choose_one"))
    if fmt not in stems.FORMATS:
        raise ValueError(Msg("Choose WAV or AIFF.", "stems.err.choose_format"))
    root = str(pathlib.Path(out_dir).expanduser()) if out_dir else str(stems.stems_dir(con))
    if not pathlib.Path(root).is_absolute():
        raise ValueError(Msg("Choose a full folder path for your stems.", "stems.err.full_path"))
    is_stem = stems.stem_ids(con)
    added = []
    with _LOCK:
        busy = {(i["track_id"]) for i in ITEMS if i["state"] in ("queued", "running")}
        for tid in dict.fromkeys(track_ids):
            r = con.execute("select id, title, artist, path, missing from tracks where id=?", (tid,)).fetchone()
            if not r or tid in busy or tid in is_stem:
                continue
            it = dict(id=next(_ids), track_id=tid, title=(f"{r['artist']} - {r['title']}" if r["artist"] else r["title"]) or pathlib.Path(r["path"]).name,
                      kinds=kinds, format=fmt, out_dir=root, state="queued", done=0, total=0, message="", stems=[], error=None,
                      backend=splitter.current().name, added=time.time())
            msgs.put(it, "message", Msg("Waiting", "multi.waiting"))
            if r["missing"] or not pathlib.Path(r["path"]).is_file():
                it.update(state="error")
                msgs.put(it, "error", Msg("The audio file is missing.", "stems.err.audio_missing"))
                msgs.put(it, "message", Msg("The audio file is missing.", "stems.err.audio_missing"))
            ITEMS.append(it)
            added.append(it["id"])
        old = [i for i in ITEMS if i["state"] not in ("queued", "running")]
        for i in old[:max(0, len(old) - KEEP)]:
            ITEMS.remove(i)
    _start()
    _wake.set()
    return dict(queued=len(added), skipped=len(list(dict.fromkeys(track_ids))) - len(added), ids=added)


def cancel(item_id=None):
    """Cancel one item (id) or everything still waiting or running (None)."""
    n = 0
    with _LOCK:
        for it in ITEMS:
            if it["state"] in ("queued", "running") and (item_id is None or it["id"] == item_id):
                if it["state"] == "queued":
                    it.update(state="cancelled")
                    msgs.put(it, "message", Msg("Cancelled", "job.cancelled"))
                elif _current["control"]:
                    _current["control"].cancel()
                n += 1
    return dict(cancelled=n)


def clear_finished():
    with _LOCK:
        ITEMS[:] = [i for i in ITEMS if i["state"] in ("queued", "running")]
    return status()


def status():
    with _LOCK:
        active = [i for i in ITEMS if i["state"] in ("queued", "running")]
        return dict(items=[dict(i) for i in ITEMS[-KEEP:]], active=len(active),
                    running=next((dict(i) for i in ITEMS if i["state"] == "running"), None), backend=splitter.current().info())


def wait_idle(timeout=600):
    """Tests: block until nothing is queued or running."""
    end = time.time() + timeout
    while time.time() < end:
        with _LOCK:
            if not any(i["state"] in ("queued", "running") for i in ITEMS):
                return True
        time.sleep(0.2)
    return False


def _start():
    global _worker
    with _LOCK:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_loop, name="stem-queue", daemon=True)
            _worker.start()


def _next():
    with _LOCK:
        return next((i for i in ITEMS if i["state"] == "queued"), None)


def _loop():
    while True:
        it = _next()
        if it is None:
            _job_marker(False)
            _wake.wait(30)
            _wake.clear()
            continue
        _job_marker(True)
        _run(it)


def _run(it):
    control = splitter.Control()
    with _LOCK:
        if it["state"] != "queued":
            return
        it.update(state="running", started=time.time())
        msgs.put(it, "message", Msg("Starting", "multi.starting"))
        _current.update(item=it, control=control)

    def prog(done, total, msg=""):
        it.update(done=done, total=total, paused=control.paused)
        if msg:                                           # no new text: the previous message (and its code) stays
            msgs.put(it, "message", msg)
    con = db.connect()
    work = None
    try:
        row = con.execute("select path, anlz from tracks where id=?", (it["track_id"],)).fetchone()
        if not row:
            raise splitter.SplitError(Msg("The song is no longer in the library.", "stems.err.song_gone"))
        if not row["anlz"] or not pathlib.Path(row["anlz"]).is_dir():
            prog(0, 0, Msg("Analysing the original first (beat grid, key)", "stems.analysing_original"))
            from . import analyze
            r = analyze.analyze_many(con, [it["track_id"]], db.HOME, workers=1, low_priority=True)
            if not r.get("analyzed"):
                raise splitter.SplitError(Msg("The original couldn't be analysed, so its stems would have no beat grid.", "stems.err.original_unanalysable"))
        if control.cancelled:
            raise splitter.Stopped()
        root = pathlib.Path(it["out_dir"])
        root.mkdir(parents=True, exist_ok=True)
        work = root / f".splitting-{it['id']}"
        shutil.rmtree(work, ignore_errors=True)
        backend = splitter.BACKENDS.get(it["backend"]) or splitter.current()
        files = backend.split(row["path"], it["kinds"], work, prog, control)
        if control.cancelled:
            raise splitter.Stopped()
        ids = stems.add_stems(con, it["track_id"], files, it["format"], root, backend.name, prog, lambda: control.cancelled)
        it.update(state="done", stems=ids, done=1, total=1)
        msgs.put(it, "message", Msg(f"{len(ids):,} stem{'s' if len(ids) != 1 else ''} ready", "stems.ready", n=len(ids)))
    except splitter.Stopped:
        it.update(state="cancelled")
        msgs.put(it, "message", Msg("Cancelled", "job.cancelled"))
    except (splitter.SplitError, ValueError, OSError) as e:
        it.update(state="error")
        msgs.put(it, "error", e)
        msgs.put(it, "message", e)
    except Exception as e:
        traceback.print_exc()
        it.update(state="error")
        msgs.put(it, "error", e, f"{type(e).__name__}: ")
        msgs.put(it, "message", e, f"{type(e).__name__}: ")
    finally:
        it["ended"] = time.time()
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
        con.close()
        with _LOCK:
            _current.update(item=None, control=None)
