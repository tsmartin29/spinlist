"""Beat-grid editing from the zoomed waveform (SpinList 1.1.0): move the whole grid, set beat 1, set the tempo, undo.

The grid lives in the track's analysis files: PQTZ in ANLZ0000.DAT (beat-in-bar, tempo, whole ms) and PQT2 in ANLZ0000.EXT (the
microseconds after each ms), the same chunks the CDJ reads. Edits rewrite only those two chunks (analyze.grid_chunks, so both always
agree, with a tempo per beat when the grid has more than one). The files as they were before the first edit are kept beside them as
.orig (the same convention as the Beat-grid check's Fix, gridcheck.py), so "Undo grid edits" puts the original grid back.
"""
import pathlib
import struct

from . import analyze, anlz
from .msgs import Msg


def _dir(con, tid):
    r = con.execute("select anlz from tracks where id=?", (tid,)).fetchone()
    if not r or not r["anlz"] or not (pathlib.Path(r["anlz"]) / "ANLZ0000.DAT").exists():
        raise ValueError(Msg("This track has no beat grid yet. Analyze it first.", "gridedit.err.no_grid"))
    return pathlib.Path(r["anlz"])


def _pqt2_us(ext_bytes, n):
    """Microseconds after each PQTZ millisecond, from the EXT's PQT2 (zeros if it has none or it does not match)."""
    for tag, o, h, t in anlz.iter_chunks(ext_bytes):
        if tag == b"PQT2":
            count = struct.unpack_from(">I", ext_bytes, o + 40)[0]          # after (0, flag, 0), first beat, last beat
            if count == n and t - h >= 2 * n:
                return list(struct.unpack_from(f">{n}H", ext_bytes, o + h))
    return [0] * n


def read(con, tid):
    """The grid as SpinList's analysis result shape: beats_ms (float, with PQT2's microseconds), beat_bpms, bpm, downbeat_phase."""
    d = _dir(con, tid)
    g = anlz.beat_grid((d / "ANLZ0000.DAT").read_bytes())
    if not g:
        raise ValueError(Msg("This track has no beat grid yet. Analyze it first.", "gridedit.err.no_grid"))
    ext = d / "ANLZ0000.EXT"
    us = _pqt2_us(ext.read_bytes(), len(g)) if ext.exists() else [0] * len(g)
    beats = [ms + u / 1000.0 for (_, _, ms), u in zip(g, us)]
    bpms = [b for _, b, _ in g]
    bp = next((i for i, (b, _, _) in enumerate(g) if b == 1), 0) % 4
    bpm = max(set(bpms), key=bpms.count)
    return dict(beats_ms=beats, beat_bpms=bpms, bpm=bpm, downbeat_phase=bp, variable=len(set(bpms)) > 1,
                edited=(d / "ANLZ0000.DAT.orig").exists())


def _write(con, tid, res):
    d = _dir(con, tid)
    pqtz, pqt2 = analyze.grid_chunks(res)
    for name in ("ANLZ0000.DAT", "ANLZ0000.EXT"):
        f = d / name
        if not f.exists():
            continue
        orig = d / (name + ".orig")
        if not orig.exists():
            orig.write_bytes(f.read_bytes())
        header, chunks = anlz.split(f.read_bytes())
        new = [pqtz if tag == b"PQTZ" else raw for tag, raw in chunks if tag != b"PQT2"]
        if name == "ANLZ0000.EXT" and pqt2:                    # where Rekordbox puts it: after the last cue list
            tags = [t for t, _ in chunks if t != b"PQT2"]
            at = max((i + 1 for i, t in enumerate(tags) if t == b"PCO2"), default=len(new))
            new.insert(at, pqt2)
        tmp = d / (".tmp_" + name)
        tmp.write_bytes(anlz.build(header, new))
        tmp.replace(f)
    con.execute("update tracks set bpm=? where id=?", (round(res["bpm"], 2), tid))
    con.commit()
    return read(con, tid)


def edit(con, tid, op, value=None, at_ms=None):
    """op: "shift" (value = ms, + = later), "downbeat" (at_ms: the beat nearest this time becomes beat 1), "bpm" (value = new tempo,
    kept at the beat nearest at_ms, or the first beat), "half" / "double" (tempo), "revert" (the grid before the first edit)."""
    if op == "revert":
        return revert(con, tid)
    g = read(con, tid)
    beats = list(g["beats_ms"])
    per = list(g["beat_bpms"])
    dur_ms = beats[-1] + 60000.0 / per[-1]
    if op == "shift":
        v = float(value)
        if abs(v) > 2000:
            raise ValueError(Msg("Move the grid by less than 2 seconds at a time.", "gridedit.err.move_limit"))
        beats = [b + v for b in beats]
        while beats and beats[0] < 0:                          # never before 0:00
            beats.pop(0); per.pop(0)
            g["downbeat_phase"] = (g["downbeat_phase"] - 1) % 4
        first_p = 60000.0 / per[0]
        while beats[0] - first_p >= 0:                          # fill in a beat that moved into view at the start
            beats.insert(0, beats[0] - first_p); per.insert(0, per[0])
            g["downbeat_phase"] = (g["downbeat_phase"] + 1) % 4
    elif op == "downbeat":
        t = float(at_ms)
        i = min(range(len(beats)), key=lambda k: abs(beats[k] - t))
        g["downbeat_phase"] = i % 4
    elif op in ("bpm", "half", "double"):
        if g["variable"] and op == "bpm":
            raise ValueError(Msg("This grid follows tempo changes, so it has no single tempo to set. Use Undo grid edits or re-analyze.", "gridedit.err.tempo_map"))
        new = float(value) if op == "bpm" else g["bpm"] * (0.5 if op == "half" else 2.0)
        if not 40 <= new <= 300:
            raise ValueError(Msg("Tempo must be between 40 and 300 BPM.", "gridedit.err.tempo_range"))
        t0 = float(at_ms) if at_ms is not None else beats[0]
        i = min(range(len(beats)), key=lambda k: abs(beats[k] - t0))
        anchor, lab = beats[i], (i - g["downbeat_phase"]) % 4
        P = 60000.0 / new
        k0 = int(anchor // P)
        beats = [anchor - k * P for k in range(k0, 0, -1)] + [anchor + k * P for k in range(int((dur_ms - anchor) // P) + 1)]
        beats = [b for b in beats if b >= 0]
        ia = min(range(len(beats)), key=lambda k: abs(beats[k] - anchor))
        g["downbeat_phase"] = (ia - lab) % 4
        per = [new] * len(beats)
        g["bpm"] = new
    else:
        raise ValueError("unknown grid edit")
    res = dict(beats_ms=beats, beat_bpms=per if len(set(round(p, 2) for p in per)) > 1 else None, bpm=g["bpm"] if op in ("bpm", "half", "double") else g["bpm"],
               downbeat_phase=g["downbeat_phase"])
    return _write(con, tid, res)


def revert(con, tid):
    d = _dir(con, tid)
    n = 0
    for name in ("ANLZ0000.DAT", "ANLZ0000.EXT"):
        o = d / (name + ".orig")
        if o.exists():
            (d / name).write_bytes(o.read_bytes())
            o.unlink()
            n += 1
    if n:
        g = read(con, tid)
        con.execute("update tracks set bpm=? where id=?", (round(g["bpm"], 2), tid))
        con.commit()
    return read(con, tid)


# ------------------------------------------------------------------ carrying a person's grid over a re-analysis
MARK = "ANLZ0000.DAT.orig"     # beside the files whenever a person edited the grid here, or Grid check > Fix replaced it (gridcheck.py)


def user_grid(d):
    """The grid a person edited (or fixed) in analysis folder `d`, as the raw PQTZ / PQT2 chunks to carry over a re-analysis byte for
    byte: dict(pqtz, pqt2 or None, bpm), or None when the grid is SpinList's own unedited analysis (no .orig beside the files).
    The one rule for every path that rewrites a track's analysis files (analyze.analyze_worker: Analyze and the background
    re-analysis): the person's grid, and the cues placed on it, stay; the key, energy and waveforms are redone."""
    d = pathlib.Path(d)
    dat = d / "ANLZ0000.DAT"
    if not (d / MARK).exists() or not dat.exists():
        return None
    data = dat.read_bytes()
    pqtz = next((raw for tag, raw in anlz.split(data)[1] if tag == b"PQTZ"), None)
    g = anlz.beat_grid(data)
    if pqtz is None or not g:
        return None
    ext = d / "ANLZ0000.EXT"
    pqt2 = next((raw for tag, raw in anlz.split(ext.read_bytes())[1] if tag == b"PQT2"), None) if ext.exists() else None
    bpms = [b for _, b, _ in g]
    return dict(pqtz=pqtz, pqt2=pqt2, bpm=max(set(bpms), key=bpms.count))


def put_user_grid(d, kept):
    """Put `kept` (from user_grid) into freshly written analysis files in `d`: the DAT's PQTZ and the EXT's PQT2 become the person's
    chunks again (a PQT2 the person's files did not have is dropped). Each file is written whole, then renamed into place."""
    d = pathlib.Path(d)
    for name, tag, raw in (("ANLZ0000.DAT", b"PQTZ", kept["pqtz"]), ("ANLZ0000.EXT", b"PQT2", kept["pqt2"])):
        f = d / name
        if not f.exists():
            continue
        header, chunks = anlz.split(f.read_bytes())
        new = [r for t, r in chunks if t != tag]
        if raw is not None:
            at = next((i for i, (t, _) in enumerate(chunks) if t == tag), None)
            if at is None:                                       # where Rekordbox puts PQT2: after the last cue list
                at = max((i + 1 for i, (t, _) in enumerate(chunks) if t == b"PCO2"), default=len(new))
            new.insert(at, raw)
        tmp = d / (".tmp_" + name)
        tmp.write_bytes(anlz.build(header, new))
        tmp.replace(f)


def grid_sig(d):
    """Fingerprint (sha1 hex) of the grid in analysis folder `d`: the DAT's PQTZ and the EXT's PQT2 chunks, byte for byte. None without a grid.
    analyze stores it (tracks.grid_sig) whenever it writes an automatic grid, so a grid in the files that no longer matches it was changed
    by the person (gridupgrade.py)."""
    import hashlib
    d = pathlib.Path(d)
    try:
        h = hashlib.sha1()
        pqtz = next((raw for tag, raw in anlz.split((d / "ANLZ0000.DAT").read_bytes())[1] if tag == b"PQTZ"), None)
        if pqtz is None:
            return None
        h.update(pqtz)
        ext = d / "ANLZ0000.EXT"
        if ext.exists():
            h.update(next((raw for tag, raw in anlz.split(ext.read_bytes())[1] if tag == b"PQT2"), b""))
        return h.hexdigest()
    except (OSError, ValueError):
        return None
