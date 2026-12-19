"""Background re-analysis (1.0.3): bring every track that SpinList analysed itself with an older analysis up to date.

Which tracks: the track's analysis folder is in SpinList's own store and every ANLZ file in it was written by SpinList
(analyze.is_own_analysis: SpinList's placeholder PPTH path, no Rekordbox-only chunks), and tracks.analysis_ver is older than
analyze.BASE_VERSION (or empty: everything analysed before 1.0.3). Rekordbox's analysis is never touched: the importer copies
Rekordbox's own ANLZ files, which carry the real file path and Rekordbox-only chunks, so they never qualify; the check runs again in the
worker just before it writes.

How: in batches through analyze.analyze_many, at low priority on at most half the cores, pausing while the person runs an import, export
or analysis. Progress survives a quit: a track counts as done only once its new version is stored, so the next launch carries on. Files
that are missing (drive not connected) are skipped and picked up when they come back. When the pass ends, one plain-English notice.

1.2.0: this pass brings tracks up to analyze.BASE_VERSION (1.1.2's analysis) with the 1.1 grid. The new beat-grid engine (version 10) is
never applied here: a track already at BASE_VERSION or newer is "current" for this pass, and gridupgrade.py offers the person the upgrade.

Cues: automatic cues ("Auto · " name) that are still exactly as SpinList placed them are replaced with a new plan from the new grid.
A grid the person edited (gridedit, .orig beside the files) is carried over byte for byte, BPM and cues included; only its key, energy
and waveforms are redone.
Every other cue stays: cues the person set, Rekordbox's cues, and automatic cues that were moved, renamed, recoloured or put on another
pad. Hot-cue pads taken by those stay theirs.
"""
import json
import os
import pathlib
import threading
import time

import numpy as np

from . import analyze, anlz, autocue, cueshift, db, msgs
from .msgs import Msg
from .workers import memory_tight

BATCH = 40
TOL_MS = 2                 # an automatic cue sits on its grid's beat to the millisecond (the grid is stored in whole ms)
AUTO_MEMORY = {"Start", "Intro", "Groove", "Breakdown", "Build", "Drop", "Outro"}
RECHECK_S = 300            # while files are missing, look for them again this often
STATUS = dict(state="idle", done=0, total=0, message="", waiting=0)      # live state for the UI (GET /api/reanalysis)


def _key():
    return f"reanalysis_v{analyze.BASE_VERSION}"


def load_state(con):
    st = db.get_setting(con, _key(), None) or {}
    st.setdefault("done", 0)
    st.setdefault("failed", {})        # track id -> [size, mtime] of a file that could not be analysed (retried when the file changes)
    st.setdefault("notice", None)      # None | "pending" | "seen"
    return st


def save_state(con, st):
    db.set_setting(con, _key(), st)


def _ensure_table(con):
    # the grid each queued track had before its re-analysis, saved before its files are rewritten, so the automatic cues can still
    # be recognised after a quit part-way through (the folder may already hold the new grid by then)
    con.execute("create table if not exists reanalysis_old_grid(track_id integer primary key, beats text)")


# ------------------------------------------------------------------ which tracks
def classify(con, store_root, state=None):
    """Sort every track. Returns dict of id lists: queue (to re-analyse now), missing (would be re-analysed; file not available),
    failed (could not be analysed last time; file unchanged), current (already up to date), rekordbox (analysis from Rekordbox: left
    alone), grid_fixed (the part of rekordbox whose grid was replaced with SpinList's by Grid check > Fix), other (analysis folder
    outside SpinList's store or without a grid file: left alone), unanalysed. Reads only file headers; changes nothing."""
    state = state or load_state(con)
    store = pathlib.Path(store_root).expanduser().resolve() / "anlz"
    out = {k: [] for k in ("queue", "missing", "failed", "current", "rekordbox", "grid_fixed", "other", "unanalysed")}
    rows = con.execute("select id, path, anlz, analysis_ver, coalesce(trashed,0) trashed from tracks order by id").fetchall()
    for r in rows:
        tid = r["id"]
        if not r["anlz"]:
            out["unanalysed"].append(tid)
            continue
        if (r["analysis_ver"] or 0) >= analyze.BASE_VERSION:
            out["current"].append(tid)
            continue
        d = pathlib.Path(r["anlz"])
        try:
            inside = d.resolve().parent == store
        except OSError:
            inside = False
        if not inside or not (d / "ANLZ0000.DAT").is_file():
            out["other"].append(tid)
            continue
        if not analyze.is_own_analysis(d):
            out["rekordbox"].append(tid)
            if (d / "ANLZ0000.DAT.orig").exists():
                out["grid_fixed"].append(tid)
            continue
        if r["trashed"]:                                   # moved to the Trash from SpinList: not coming back by itself
            out["other"].append(tid)
            continue
        try:
            st = os.stat(r["path"])
        except OSError:
            st = None
        if st is None or st.st_size == 0:
            out["missing"].append(tid)
        elif state["failed"].get(str(tid)) == [st.st_size, st.st_mtime]:
            out["failed"].append(tid)
        else:
            out["queue"].append(tid)
    return out


# ------------------------------------------------------------------ cues
def _old_beats(con, tid, anlz_dir):
    r = con.execute("select beats from reanalysis_old_grid where track_id=?", (tid,)).fetchone()
    if r:
        return json.loads(r["beats"])
    try:
        return [t for (_, _, t) in anlz.beat_grid((pathlib.Path(anlz_dir) / "ANLZ0000.DAT").read_bytes())]
    except (OSError, ValueError):
        return []


def _on_grid(ms, beats):
    """Is `ms` on a beat of the grid (to TOL_MS)? Counts beats extended before the grid's first one, and 0:00 (an automatic Start cue
    is moved to 0:00 when its bar starts just before the file does)."""
    if ms <= TOL_MS:
        return True
    b = np.asarray(beats, float)
    if len(b) < 2:
        return False
    if ms < b[0]:
        step = float(np.median(np.diff(b)))
        k = round((b[0] - ms) / step)
        return abs(b[0] - k * step - ms) <= TOL_MS + 1
    i = int(np.searchsorted(b, ms))
    return any(abs(b[j] - ms) <= TOL_MS for j in (i - 1, i) if 0 <= j < len(b))


def untouched_auto(c, beats):
    """An automatic cue exactly as SpinList made it: its name, pad and colour are the ones autocue gives, and it sits on a beat of the
    grid it was planned on. Anything else counts as the person's cue."""
    comment = c.get("comment") or ""
    if not comment.startswith(autocue.PREFIX) or (c.get("end_ms") if c.get("end_ms") is not None else -1) != -1:
        return False
    name = comment[len(autocue.PREFIX):]
    if c["kind"] == "hot":
        n = c.get("num") or 0
        shape = n in autocue.NAMES and c.get("color") == autocue.COLORS[n] and (name == autocue.NAMES[n] or (n == 6 and name == "Break 2"))
    elif c["kind"] == "memory":
        shape = (c.get("num") or 0) == 0 and c.get("color") in (-1, None) and name in AUTO_MEMORY
    else:
        shape = False
    return bool(shape) and _on_grid(int(c["start_ms"]), beats)


def redo_cues(con, tid, old_beats, plan):
    """Replace the untouched automatic cues with `plan` (from the new grid). Returns (removed, added). A track that had no cues at all
    gets the plan, like any fresh analysis; a track with only the person's cues keeps exactly those."""
    cues = [dict(r) for r in con.execute("select * from cues where track_id=?", (tid,))]
    if not plan:
        return 0, 0
    auto = [c["id"] for c in cues if untouched_auto(c, old_beats)]
    if cues and not auto:
        return 0, 0
    for cid in auto:
        con.execute("delete from cues where id=?", (cid,))
    return len(auto), autocue.apply(con, tid, plan, "missing")      # 'missing': pads still holding the person's cues are skipped


def _store(con, tid, s):
    """analyze_many's store step for the re-analysis: the track's new analysis, its version, and its cues."""
    row = con.execute("select anlz from tracks where id=?", (tid,)).fetchone()
    if row is None:
        return False
    beats = _old_beats(con, tid, row["anlz"])
    if not analyze.store_summary(con, tid, dict(s, cue_plan=None)):
        return False
    if not s.get("grid_kept"):                       # a grid the person edited was carried over (gridedit.user_grid): its cues stay as they are
        redo_cues(con, tid, beats, s.get("cue_plan"))
    con.execute("delete from reanalysis_old_grid where track_id=?", (tid,))
    return True


# ------------------------------------------------------------------ the pass
def default_workers():
    """The background pass is polite (1.1.1): at most half the cores, at most 2 workers, fewer when memory is short, and 1 while a DJ or
    music program (rekordbox, Serato, Traktor, Live...) is open. One analysis holds about 1.5 GB (workers.py). Asked again before every batch."""
    from . import workers
    return max(1, min(workers.pool_size("reanalysis", background=True), (os.cpu_count() or 2) // 2))


def run_pass(con, store_root, workers=None, busy=None, progress=None, batch=BATCH, stop=None):
    """Re-analyse every queued track. Returns dict(reanalysed, missing, failed, skipped, notice). Safe to call any number of times:
    with nothing queued it does nothing."""
    _ensure_table(con)
    state = load_state(con)
    cls = classify(con, store_root, state)
    queue = cls["queue"]
    fixed_workers = workers
    got = dict(reanalysed=0, missing=list(cls["missing"]), failed=0, skipped=0)
    STATUS.update(total=len(queue), done=0, waiting=len(cls["missing"]))
    for i in range(0, len(queue), batch):
        if stop and stop():
            break
        while busy and busy():
            STATUS.update(state="paused")
            msgs.put(STATUS, "message", Msg("Paused while your other job runs", "reanalysis.paused_busy"))
            time.sleep(3)
        while not fixed_workers and memory_tight():                              # the Mac is already short of memory: wait rather than make it worse
            STATUS.update(state="paused")
            msgs.put(STATUS, "message", Msg("Paused while the Mac is short of memory", "reanalysis.paused_memory"))
            time.sleep(10)
        workers = fixed_workers or default_workers()        # looked at again for every batch: a DJ program may have been opened since
        STATUS.update(state="running")
        msgs.put(STATUS, "message", Msg("Improving beat grids", "reanalysis.improving"))
        ids = queue[i:i + batch]
        for tid in ids:                                    # remember the grid the automatic cues were placed on, before it is rewritten
            if not con.execute("select 1 from reanalysis_old_grid where track_id=?", (tid,)).fetchone():
                a = con.execute("select anlz from tracks where id=?", (tid,)).fetchone()
                beats = _old_beats(con, tid, a["anlz"]) if a else []
                con.execute("insert or replace into reanalysis_old_grid(track_id, beats) values(?,?)", (tid, json.dumps(beats)))
        con.commit()
        base = i

        def prog(k, n, msg=""):
            STATUS.update(done=base + k)
            if progress:
                progress(base + k, len(queue), Msg("Improving beat grids", "reanalysis.improving"))
        analyze.analyze_many(con, ids, store_root, progress=prog, workers=min(workers, len(ids)), low_priority=True, store=_store, only_ours=True,
                             ai_grid=False)                  # 1.2.0: never silently re-grids; the new engine is the person's choice (gridupgrade.py)
        for tid in ids:                                    # what happened to each, from the library itself
            r = con.execute("select path, anlz, analysis_ver from tracks where id=?", (tid,)).fetchone()
            if r is None:
                continue
            if (r["analysis_ver"] or 0) >= analyze.BASE_VERSION:
                got["reanalysed"] += 1
                state["done"] += 1
                state["failed"].pop(str(tid), None)
                continue
            con.execute("delete from reanalysis_old_grid where track_id=?", (tid,))
            try:
                st = os.stat(r["path"])
            except OSError:
                st = None
            if st is None or st.st_size == 0:
                got["missing"].append(tid)
            elif not analyze.is_own_analysis(r["anlz"]):
                got["skipped"] += 1
            else:
                got["failed"] += 1
                state["failed"][str(tid)] = [st.st_size, st.st_mtime]
        con.commit()
        save_state(con, state)
        STATUS.update(done=min(len(queue), i + len(ids)), waiting=len(got["missing"]))
    else:
        # the queue is empty: the pass is finished (files that are missing are picked up when they come back)
        if state["done"] and state["notice"] is None:
            state["notice"] = "pending"
            state["waiting_at_notice"] = len(got["missing"])
        state.setdefault("finished_at", time.time())
        save_state(con, state)
    got["notice"] = notice(con)
    got["missing"] = len(got["missing"])
    return got


def notice(con):
    """The one message shown when the pass has finished (with the hand-set cues moved on MP3/AAC, see cueshift), or None."""
    st = load_state(con)
    cue = cueshift.notice_text(con)
    grids = st["notice"] == "pending"
    if not grids and not (cue and st.get("finished_at")):          # cues alone: once the pass has finished, so it is one message
        return None
    n = st["done"] if grids else 0
    w = (st.get("waiting_at_notice") or 0) if grids else 0
    parts = []                                  # the text is these sentences joined with one space; each has its own code (grammar differs per language)
    if grids:
        parts.append(Msg(f"Beat grids improved: {n:,} track{'s' if n != 1 else ''} re-analyzed, with new beat grids, automatic cues and CDJ waveforms.", "reanalysis.notice.grids", n=n))
        if cue:
            parts.append(cue["text"])
        parts.append(Msg("USB drives you exported before still have the old grids and cues: export to them again to put the new ones on.", "reanalysis.notice.old_grids_cues") if cue
                     else Msg("USB drives you exported before still have the old grids: export to them again to put the new ones on.", "reanalysis.notice.old_grids"))
        if w:
            parts.append(Msg(f"{w:,} track{'s are' if w != 1 else ' is'} on a drive that isn't connected; {'they' if w != 1 else 'it'} will be updated when it is.", "reanalysis.notice.waiting", n=w))
    else:
        parts = [cue["text"], Msg("USB drives you exported before still have the old cues: export to them again to put the new ones on.", "reanalysis.notice.old_cues")]
    out = dict(count=n, waiting=w, cues=cue["count"] if cue else 0, undo=bool(cue), text=" ".join(parts), text_parts=[str(p) for p in parts])
    msgs.put_list(out, "text_parts", parts)
    out.update(msgs.fields("title", Msg("Beat grids improved", "reanalysis.notice.title_grids") if grids else Msg("Cues moved", "reanalysis.notice.title_cues")))
    return out


def mark_seen(con):
    cueshift.mark_seen(con)
    st = load_state(con)
    if st["notice"] == "pending":
        st["notice"] = "seen"
        save_state(con, st)
    return dict(ok=True)


def status(con):
    return dict(STATUS, notice=notice(con), cue_undo=cueshift.undo_available(con))


# ------------------------------------------------------------------ in the app
def start_background(store_root=None, busy=None, delay=20):
    """Run the pass in a background thread shortly after launch; while files are missing, look for them again every few minutes."""
    def loop():
        time.sleep(delay)
        while True:
            con = db.connect()
            try:
                r = run_pass(con, store_root or db.HOME, busy=busy)
                waiting = r["missing"]
                STATUS.update(state="waiting" if waiting else "done", waiting=waiting)
                msgs.put(STATUS, "message", "")
            except Exception as e:                       # never take the app down; try again next launch
                STATUS.update(state="error")
                msgs.put(STATUS, "message", e, f"{type(e).__name__}: ")
                try:
                    from . import crashlog
                    crashlog.record("reanalysis", e, "background pass")
                except Exception:
                    pass
                return
            finally:
                con.close()
            if not waiting:
                return
            while True:                                  # some files were missing: wait until one is back (a drive plugged in)
                time.sleep(RECHECK_S)
                con = db.connect()
                try:
                    back = classify(con, store_root or db.HOME)["queue"]
                finally:
                    con.close()
                if back:
                    break
    t = threading.Thread(target=loop, daemon=True, name="reanalysis")
    t.start()
    return t
