"""API for SpinList 1.1.0's analysis and library-view features (loaded by ext_routes.py; server.py's own routes always win).

GET  /api/beats/<id>                      the stored beat grid, beat by beat (tempo per beat when it changes)
GET  /api/peaks/<id>?t0=&t1=&n=           min / max of the audio in n columns between t0 and t1 seconds (CDJ timeline), for the zoomed waveform
POST /api/grid/<id>  {op, value, at_ms}   edit the grid (gridedit.py): shift, downbeat, bpm, half, double, revert
POST /api/bugreport  {what, expected, steps, email, diagnostics}
                                          saves the report in the local outbox and returns the text + the support address to send it to
POST /api/script/analyze {match, again}   AppleScript "analyze"
POST /api/script/export {playlist, drive} AppleScript "export playlist ... to ..."
"""
import base64
import json
import os
import pathlib
import threading
import time

import numpy as np

from . import db, msgs
from .msgs import Msg

_PEAKS = {"key": None, "x": None, "t": 0.0}
_PEAKS_LOCK = threading.Lock()
PEAK_RATE = 22050


def _audio(con, tid):
    """The track's audio (mono, 22.05 kHz, on the CDJ's timeline) as float16, cached for ONE track only (a 7-minute track is about
    18 MB). The cache is dropped after 3 minutes without a zoom request (see _drop_idle)."""
    from . import analyze
    r = con.execute("select path from tracks where id=?", (tid,)).fetchone()
    if not r or not os.path.exists(r["path"]):
        raise ValueError(Msg("The audio file is missing.", "stems.err.audio_missing"))
    st = os.stat(r["path"])
    key = (tid, r["path"], st.st_size, st.st_mtime)
    with _PEAKS_LOCK:
        if _PEAKS["key"] != key:
            _PEAKS.update(key=None, x=None)
            _PEAKS.update(key=key, x=analyze.decode(r["path"]).astype(np.float16))
        _PEAKS["t"] = time.time()
        return _PEAKS["x"]


def _drop_idle():
    while True:
        time.sleep(30)
        with _PEAKS_LOCK:
            if _PEAKS["x"] is not None and time.time() - _PEAKS["t"] > 180:
                _PEAKS.update(key=None, x=None)


threading.Thread(target=_drop_idle, daemon=True).start()


def peaks(con, tid, t0, t1, n):
    x = _audio(con, tid)
    n = int(max(16, min(4096, n)))
    a = int(max(0, t0) * PEAK_RATE)
    b = int(max(a + 1, min(len(x), t1 * PEAK_RATE)))
    lo = np.zeros(n, np.int8)
    hi = np.zeros(n, np.int8)
    if a < len(x):
        seg = x[a:b].astype(np.float32)
        edges = np.linspace(0, len(seg), n + 1).astype(int)
        has = edges[1:] > edges[:-1]
        if has.any():
            idx = edges[:-1][has]
            mn = np.minimum.reduceat(seg, idx)
            mx = np.maximum.reduceat(seg, idx)
            # columns before t0 (negative time) stay empty; scale: full scale = 127
            lo[has] = np.clip(np.round(mn * 127), -127, 127).astype(np.int8)
            hi[has] = np.clip(np.round(mx * 127), -127, 127).astype(np.int8)
    off = int(round(-min(0, t0) / max(t1 - t0, 1e-9) * n))      # a window that starts before 0:00 is shifted right
    if off:
        lo = np.concatenate([np.zeros(off, np.int8), lo])[:n]
        hi = np.concatenate([np.zeros(off, np.int8), hi])[:n]
    data = np.stack([lo, hi], axis=1).tobytes()
    return dict(t0=t0, t1=t1, n=n, data=base64.b64encode(data).decode())


# ------------------------------------------------------------------ bug reports
def outbox():
    d = db.HOME / "outbox"
    d.mkdir(parents=True, exist_ok=True)
    return d


def bug_report(con, body):
    from . import edition, server
    what = str(body.get("what") or "").strip()
    if not what:
        raise ValueError(Msg("Please say what happened.", "report.err.say_what"))
    email = str(body.get("email") or "").strip()
    if email and ("@" not in email or len(email) > 200):
        raise ValueError(Msg("That email address doesn't look right.", "report.err.email"))
    lines = [f"SpinList bug report ({server.VERSION})", time.strftime("%Y-%m-%d %H:%M:%S"), "",
             "What happened:", what[:5000], "", "What I expected:", str(body.get("expected") or "")[:3000], "",
             "Steps to reproduce:", str(body.get("steps") or "")[:3000]]
    if email:
        lines += ["", f"Reply to: {email}"]
    if body.get("diagnostics"):
        lines += ["", "Diagnostics (no titles, paths or file names):", server.diagnostics(con)]
    text = "\n".join(lines)
    f = outbox() / time.strftime("bug-%Y%m%d-%H%M%S.txt")
    f.write_text(text)
    support = edition.config().get("support_email", "")
    return dict(saved=str(f), text=text, support_email=support, subject=f"SpinList bug report ({server.VERSION})")


# ------------------------------------------------------------------ AppleScript
def script_analyze(con, body):
    from . import analyze, server
    q = str(body.get("match") or "").strip().lower()
    again = bool(body.get("again"))
    sql = "select id, title, artist, analyzed, bpm from tracks where missing=0 and coalesce(trashed,0)=0"
    ids = []
    for r in con.execute(sql):
        if q and q not in f"{r['artist'] or ''} {r['title'] or ''}".lower():
            continue
        if not again and r["analyzed"] and r["bpm"]:
            continue
        ids.append(r["id"])
    if not ids:
        return dict(queued=0, message="Nothing to analyze.")

    def work(c, p):
        return analyze.analyze_many(c, ids, db.HOME, progress=p, workers=1, low_priority=True)
    return dict(queued=len(ids), job=server.start_job("analyze", work))


def script_export(con, body):
    from . import server, usb, usbadd
    name = str(body.get("playlist") or "").strip()
    drive = str(body.get("drive") or "").strip()
    pls = [dict(r) for r in con.execute("select id, name, is_folder from playlists")]
    hit = [p for p in pls if (p["name"] or "").lower() == name.lower() and not p["is_folder"]]
    if not hit:
        hit = [p for p in pls if name.lower() in (p["name"] or "").lower() and not p["is_folder"]]
    if not hit:
        raise ValueError(f"No playlist called \"{name}\".")
    if len(hit) > 1:
        raise ValueError(f"\"{name}\" matches {len(hit):,} playlists: " + ", ".join(p["name"] for p in hit[:5]))
    target = drive if drive.startswith("/Volumes/") else "/Volumes/" + drive.strip("/")
    vols = {v["path"]: v for v in usb.volumes()}
    if target not in vols:
        raise ValueError(f"No drive called \"{drive}\" is connected.")
    if not vols[target]["has_pioneer"]:
        raise ValueError(f"\"{drive}\" has no CDJ library yet. Send something to it from SpinList once, then scripts can add to it.")
    why = usb.protected_volume(target)
    if why:
        raise PermissionError(why)
    pid = hit[0]["id"]
    jid = server.start_job("export", lambda c, p: usbadd.add(c, target, [], [pid], progress=p))
    return dict(job=jid, message=f"Adding \"{hit[0]['name']}\" to {vols[target]['name']}.")


# ------------------------------------------------------------------ hooks for ext_routes
def get(con, parts, q):
    try:
        return _get(con, parts, q)
    except ValueError as e:                     # a plain message for the person, not a crash report
        return msgs.fields("error", e)


def _get(con, parts, q):
    if len(parts) >= 3 and parts[1] == "beats":
        from . import gridedit
        return gridedit.read(con, int(parts[2]))
    if len(parts) >= 3 and parts[1] == "peaks":
        return peaks(con, int(parts[2]), float(q.get("t0", 0)), float(q.get("t1", 10)), int(q.get("n", 1600)))
    if parts[1:] == ["features"]:                  # what this build has switched on (features.py), for the UI
        from . import features, tempomap
        return dict(link_export=features.LINK_EXPORT, stems=features.STEMS, cdj_export_v2=features.CDJ_EXPORT_V2, tempo_map=tempomap.ENABLED)
    if parts[1:] == ["outbox"]:
        return dict(dir=str(outbox()), reports=sorted(p.name for p in outbox().glob("bug-*.txt"))[-20:])
    return None


def mutate(con, method, parts, body):
    try:
        return _mutate(con, method, parts, body)
    except ValueError as e:
        return msgs.fields("error", e)


def _mutate(con, method, parts, body):
    if method != "POST":
        return None
    if len(parts) >= 3 and parts[1] == "grid":
        from . import gridedit
        return gridedit.edit(con, int(parts[2]), body.get("op"), body.get("value"), body.get("at_ms"))
    if parts[1:] == ["bugreport"]:
        return bug_report(con, body)
    if parts[1:] == ["script", "analyze"]:
        return script_analyze(con, body)
    if parts[1:] == ["script", "export"]:
        return script_export(con, body)
    return None
