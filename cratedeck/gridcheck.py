"""Beat-grid check: does a track's stored grid really sit on its beats?

Reads the grid from the track's analysis file, decodes the audio, and measures against the kick drum:
  * offset  - how far the grid beats sit from the kick onsets (median, ms; + = grid is late)
  * drift   - how much that offset changes between the start and the end of the track (ms)
  * tempo   - the tempo the audio suggests against the grid's tempo (half / double time, or just wrong)
  * downbeat - whether the grid's "beat 1" is where the music's bar really starts
A grid with a small constant offset or a clean tempo is fine; the flags below say what a DJ would notice (sync and loops off the beat).
"""
import pathlib

import numpy as np

from . import analyze, anlz, autocue, msgs
from .msgs import Msg

OFFSET_MS = 25.0
DRIFT_MS = 30.0


def _grid(anlz_dir):
    dat = pathlib.Path(anlz_dir) / "ANLZ0000.DAT"
    if not dat.exists():
        return None
    g = anlz.beat_grid(dat.read_bytes())
    if not g or len(g) < 16:
        return None
    return dict(ms=np.array([t for (_, _, t) in g], float), bpm=g[0][1], first_down=next((i for i, (b, _, _) in enumerate(g) if b == 1), 0))


def check_file(path, anlz_dir):
    g = _grid(anlz_dir)
    if g is None:
        return dict(status="no grid")
    x = analyze.decode(path)
    if len(x) < analyze.SR * 20:
        return dict(status="too short")
    env, kick, fps = analyze.onset_envelope(x)
    kick = np.asarray(kick, float)
    if kick.max() <= 0:
        return dict(status="no kick")
    kick = kick / (np.percentile(kick, 98) + 1e-9)
    beat_s = g["ms"] / 1000.0
    win = int(.11 * fps)                                      # look +-110 ms around each grid beat (a quarter of a beat at most)
    offs, pos = [], []
    for t in beat_s:
        c = int(round(t * fps))
        if c - win < 0 or c + win >= len(kick):
            continue
        seg = kick[c - win:c + win + 1]
        if seg.max() < .6:
            continue                                          # no clear kick here (breakdown etc.)
        offs.append((int(np.argmax(seg)) - win) / fps * 1000.0); pos.append(t)
    if len(offs) < 24:
        return dict(status="unclear", beats_used=len(offs))
    offs = np.array(offs); pos = np.array(pos)
    third = max(8, len(offs) // 3)
    offs = offs + (analyze.SR and 512 / analyze.SR * 1000.0)          # the analysis window is 1024 samples: its peak frame sits half a window before the real onset
    off_med = float(np.median(offs)); drift = float(np.median(offs[-third:]) - np.median(offs[:third]))
    # tempo from the audio against the grid
    est = analyze.estimate_tempo(env * .5 + kick, fps)
    ratio = est / g["bpm"] if g["bpm"] else 1.0
    tempo = "ok"                                              # only clear mistakes: a small tempo error would already show as drift
    if any(abs(ratio - r) < .03 for r in (2 / 3, .8, 1.5, 1.25)) and g["bpm"]:
        # the quick estimate can lock onto 2/3 or 4/5 of the real tempo (drum & bass): believe the grid if its beats fit at least as well
        mix = env * .35 + kick
        if analyze._best_comb(mix, fps, g["bpm"]) >= analyze._best_comb(mix, fps, est):
            ratio = 1.0
    if abs(ratio - 1) > .03:
        tempo = "double" if abs(ratio - .5) < .03 else "half" if abs(ratio - 2) < .06 else "off"        # ratio = audio / grid: the grid is double time when the audio is half of it
    # downbeat
    pk, lo, mi, hi = analyze.waveform(x)
    P, L = [autocue._norm(autocue._per_beat(a, beat_s, autocue.RATE)) for a in (pk, lo)]
    down = autocue._find_downbeat(P, L, g["first_down"])
    down_ok = (down % 4) == (g["first_down"] % 4)
    problems = []
    if abs(off_med) > OFFSET_MS:
        problems.append("off-beat")
    if abs(drift) > DRIFT_MS:
        problems.append("drifts")
    if tempo != "ok":
        problems.append({"half": "half-time", "double": "double-time", "off": "wrong tempo"}[tempo])
    notes = [] if down_ok else ["downbeat looks different"]
    return dict(status="ok" if not problems else "problem", problems=problems, notes=notes, offset_ms=round(off_med, 1), drift_ms=round(drift, 1),
                grid_bpm=round(g["bpm"], 2), audio_bpm=round(float(est), 2), tempo=tempo, downbeat_ok=bool(down_ok), beats_used=len(offs))


def worker(args):
    tid, path, anlz_dir = args
    try:
        return tid, check_file(path, anlz_dir), None
    except Exception as e:
        return tid, None, f"{type(e).__name__}: {str(e)[:120]}"


# ------------------------------------------------------------------ results table, bulk run, fix and undo
def ensure_table(con):
    con.execute("""create table if not exists grid_check(track_id integer primary key, status text, problems text, notes text,
        offset_ms real, drift_ms real, grid_bpm real, audio_bpm real, checked_at real)""")


def run(con, ids=None, progress=None):
    """Check tracks (default: every analyzed track whose audio file exists). Parallel; results are stored."""
    import json
    import multiprocessing as mp
    import os
    import time
    ensure_table(con)
    q = "select id,path,anlz from tracks where anlz is not null and anlz!='' and missing=0 and coalesce(trashed,0)=0"
    rows = [(r["id"], r["path"], r["anlz"]) for r in con.execute(q) if (ids is None or r["id"] in set(ids)) and os.path.exists(r["path"])]
    done = 0
    stats = dict(checked=0, problems=0, unclear=0, errors=0)
    if rows:
        from . import workers
        with mp.Pool(workers.pool_size("gridcheck", len(rows)), maxtasksperchild=workers.MAX_TASKS_PER_WORKER) as pool:
            for tid, res, err in pool.imap_unordered(worker, rows, chunksize=2):
                done += 1
                if res is None:
                    stats["errors"] += 1
                else:
                    con.execute("insert or replace into grid_check values(?,?,?,?,?,?,?,?,?)",
                                (tid, res["status"], json.dumps(res.get("problems", [])), json.dumps(res.get("notes", [])), res.get("offset_ms"), res.get("drift_ms"),
                                 res.get("grid_bpm"), res.get("audio_bpm"), time.time()))
                    stats["checked"] += 1
                    stats["problems"] += res["status"] == "problem"
                    stats["unclear"] += res["status"] in ("unclear", "no kick", "too short", "no grid")
                con.commit()             # after every result: the next one may be far off, and an open write transaction locks everyone else out (db.py)
                if done % 20 == 0 and progress:
                    progress(done, len(rows), Msg("Checking beat grids against the audio", "gridcheck.checking"))
        con.commit()
    return dict(stats, total=len(rows))


PROBLEM_MSGS = {"off-beat": Msg("off-beat", "gridcheck.off_beat"), "drifts": Msg("drifts", "gridcheck.drifts"),
                "half-time": Msg("half-time", "gridcheck.half_time"), "double-time": Msg("double-time", "gridcheck.double_time"),
                "wrong tempo": Msg("wrong tempo", "gridcheck.wrong_tempo"), "downbeat looks different": Msg("downbeat looks different", "gridcheck.downbeat")}


def results(con):
    import json
    ensure_table(con)
    out = []
    for r in con.execute("""select g.*, t.title, t.artist, t.bpm from grid_check g join tracks t on t.id=g.track_id
                            where t.missing=0 and coalesce(t.trashed,0)=0 order by (g.status='problem') desc, abs(coalesce(g.offset_ms,0)) desc"""):
        d = dict(r)
        d["problems"] = json.loads(d["problems"] or "[]"); d["notes"] = json.loads(d["notes"] or "[]")
        msgs.put_list(d, "problems", [PROBLEM_MSGS.get(p, p) for p in d["problems"]])
        msgs.put_list(d, "notes", [PROBLEM_MSGS.get(p, p) for p in d["notes"]])
        d["fixed"] = (pathlib.Path(_anlz_dir(con, d["track_id"]) or "/nonexistent") / "ANLZ0000.DAT.orig").exists()
        out.append(d)
    counts = dict(ok=sum(1 for d in out if d["status"] == "ok"), problem=sum(1 for d in out if d["status"] == "problem"),
                  unclear=sum(1 for d in out if d["status"] not in ("ok", "problem")), total=len(out))
    return dict(items=out, counts=counts)


def _anlz_dir(con, tid):
    r = con.execute("select anlz from tracks where id=?", (tid,)).fetchone()
    return r["anlz"] if r else None


def fix(con, tid):
    """Replace the track's grid with BoothProof's own (measured from the audio). Only the grid changes: the original analysis files are kept
    beside it as .orig so it can be undone. The extended grid (PQT2) is rewritten from the same grid, so the two always agree."""
    row = con.execute("select path, anlz from tracks where id=?", (tid,)).fetchone()
    if not row or not row["anlz"]:
        raise ValueError(Msg("this track has no analysis to fix", "gridcheck.err.no_analysis"))
    d = pathlib.Path(row["anlz"])
    res = analyze.analyze(row["path"])
    pqtz, pqt2 = analyze.grid_chunks(res)
    for name in ("ANLZ0000.DAT", "ANLZ0000.EXT", "ANLZ0000.2EX"):
        f = d / name
        if not f.exists():
            continue
        orig = d / (name + ".orig")
        if not orig.exists():
            orig.write_bytes(f.read_bytes())
        header, chunks = anlz.split(f.read_bytes())
        new = []
        for tag, raw in chunks:
            if tag == b"PQTZ":
                raw = pqtz
            elif tag == b"PQT2":
                continue
            new.append(raw)
        if name == "ANLZ0000.EXT" and pqt2:                 # where Rekordbox puts it: after the last cue list (PCO2)
            tags = [t for t, _ in chunks if t != b"PQT2"]
            at = max((i + 1 for i, t in enumerate(tags) if t == b"PCO2"), default=len(new))
            new.insert(at, pqt2)
        f.write_bytes(anlz.build(header, new))
    ensure_table(con)
    con.execute("update tracks set bpm=? where id=?", (res["bpm"], tid))
    con.execute("delete from grid_check where track_id=?", (tid,))
    con.commit()
    return dict(bpm=res["bpm"])


def revert(con, tid):
    d = pathlib.Path(_anlz_dir(con, tid) or "")
    n = 0
    for name in ("ANLZ0000.DAT", "ANLZ0000.EXT", "ANLZ0000.2EX"):
        o = d / (name + ".orig")
        if o.exists():
            (d / name).write_bytes(o.read_bytes()); o.unlink(); n += 1
    if n:
        g = _grid(d)
        if g:
            con.execute("update tracks set bpm=? where id=?", (g["bpm"], tid))
        ensure_table(con)
        con.execute("delete from grid_check where track_id=?", (tid,))
        con.commit()
    return dict(restored=n)
