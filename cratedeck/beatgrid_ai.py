"""New beat-grid detection (SpinList 1.2.0): a beat-tracking network plus SpinList's own kick-locked grid.

The network is Beat This! (Foscarin, Schlüter, Widmer, ISMIR 2024; code and weights MIT, Institute of Computational Perception, JKU
Linz; see THIRD_PARTY_NOTICES.txt), the full-size model (checkpoint "final0", 78 MB), run through Core ML by the SpinListBeats helper program
(app_build/SpinListBeats.swift). It finds the beats and beat 1 from a log-mel spectrogram; this module does everything around it in
numpy: the spectrogram, the 30 s chunking, the peak picking, and the decision how the network's beats and SpinList's grid combine
(`combine`). Measured 19 Oct 2026 on 999 GTZAN clips, 698 club tracks and Serato's demo set: ties the best
contender on every set (work/grid_scoreboard, Grid_Program_Report_2026-10-19.md).

How the two grids combine (combine(), "v4" of the scoreboard):
  1. When SpinList's grid agrees with the network's beats (tempo within 2 %, 80 % of the beats within 35 ms of a SpinList beat), SpinList's
     grid is kept: it is kick-locked to the millisecond and matches rekordbox's placement; the network's beats are quantised to 20 ms.
     Only beat 1 is taken from the network. On club tracks this is the path for about 85 % of tracks.
  2. Otherwise the network decides (it reads the right tempo family and metric level far more often: slow hip-hop, swing, live playing):
     a constant-BPM line through its beats when 90 % of them sit within 30 ms of one, snapped to the kick with SpinList's rule when the kick
     is clear; else its own beat times as a per-beat tempo map.
  3. Beat 1 comes from the network's downbeats when they are sane (no more than 60 % of the beats are called beat 1); otherwise
     SpinList's own beat 1 (from the arrangement) stays.
If the helper is missing or fails, the track keeps SpinList's grid exactly as before (`analyze_x` falls back; nothing else changes).
"""
import os
import pathlib
import struct
import subprocess
import sys

import numpy as np

SR, N_FFT, HOP, FPS = 22050, 1024, 441, 50
CHUNK, BORDER = 1500, 6               # frames per network call (30 s), frames discarded at each chunk edge
N_MELS = 128
LAG = 0.027                           # s the kick-band rise peaks after SpinList's / rekordbox's beat line (575-track median)
HELPER = "SpinListBeats"
_fb = None


# ------------------------------------------------------------------ spectrogram (matches torchaudio's MelSpectrogram as the network was trained)
def _mel_fb():
    """Slaney mel filterbank, 513 bins x 128 bands, 30-11000 Hz, no normalisation (torchaudio melscale_fbanks)."""
    global _fb
    if _fb is None:
        f_min, f_max = 30.0, 11000.0
        hz2mel = lambda f: (f * 3.0 / 200.0 if f < 1000.0 else 15.0 + np.log(f / 1000.0) / (np.log(6.4) / 27.0))
        mel2hz = lambda m: (m * 200.0 / 3.0 if m < 15.0 else 1000.0 * np.exp((np.log(6.4) / 27.0) * (m - 15.0)))
        mels = np.linspace(hz2mel(f_min), hz2mel(f_max), N_MELS + 2)
        f_pts = np.array([mel2hz(m) for m in mels])
        freqs = np.linspace(0, SR / 2, N_FFT // 2 + 1)
        fd = np.diff(f_pts)
        slopes = f_pts[None, :] - freqs[:, None]
        down = -slopes[:, :-2] / fd[:-1]
        up = slopes[:, 2:] / fd[1:]
        _fb = np.maximum(0.0, np.minimum(down, up)).astype(np.float32)
    return _fb


def mel(x):
    """(T, 128) log-mel frames at 50 fps from mono 22.05 kHz float32: 1024 FFT, hop 441, periodic Hann, reflect padding,
    frame-length normalised magnitude, log1p(1000 * mel)."""
    x = np.asarray(x, np.float32)
    pad = N_FFT // 2
    xp = np.pad(x, (pad, pad), mode="reflect")
    n = 1 + (len(xp) - N_FFT) // HOP
    win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N_FFT) / N_FFT)).astype(np.float32)
    out = np.empty((n, N_MELS), np.float32)
    fb = _mel_fb()
    step = 4096                                                   # frames per block: ~16 MB of FFT input, not the whole track at once
    for a in range(0, n, step):
        idx = np.arange(N_FFT)[None, :] + HOP * np.arange(a, min(n, a + step))[:, None]
        mag = np.abs(np.fft.rfft(xp[idx] * win, axis=1)).astype(np.float32) / np.sqrt(N_FFT)
        out[a:a + len(idx)] = np.log1p(1000.0 * (mag @ fb))
    return out


# ------------------------------------------------------------------ the helper program (Core ML)
def helper_path():
    """The SpinListBeats helper: SPINLIST_BEATS_HELPER (tests, development), or next to the app's executable (SpinList.app/Contents/MacOS),
    found by walking up from the running Python and from this file; in a source checkout, app_build/ (built with swiftc)."""
    p = os.environ.get("SPINLIST_BEATS_HELPER")
    if p and os.path.exists(p):
        return p
    here = os.path.dirname(os.path.abspath(__file__))
    roots = list(pathlib.Path(os.path.abspath(sys.executable)).parents[:6]) + list(pathlib.Path(here).parents[:4])
    for r in roots:
        for c in (r / "MacOS" / HELPER, r / "Contents" / "MacOS" / HELPER):
            if c.is_file() and os.access(c, os.X_OK):
                return str(c)
    c = os.path.join(here, "..", "app_build", HELPER)
    return os.path.abspath(c) if os.path.exists(c) else None


class Helper:
    """One helper process per analysis worker: send 1500 x 128 float32 frames, get 1500 beat + 1500 downbeat logits back."""

    def __init__(self, path=None):
        self.path = path or helper_path()
        self.p = None

    def start(self):
        if self.p is None or self.p.poll() is not None:
            self.p = subprocess.Popen([self.path], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        return self.p

    def run(self, frames):
        """frames (1500, 128) float32 -> (beat_logits (1500,), downbeat_logits (1500,))."""
        p = self.start()
        p.stdin.write(np.ascontiguousarray(frames, np.float32).tobytes())
        p.stdin.flush()
        want = 2 * CHUNK * 4
        buf = b""
        while len(buf) < want:
            chunk = p.stdout.read(want - len(buf))
            if not chunk:
                raise RuntimeError(f"{HELPER} stopped")
            buf += chunk
        o = np.frombuffer(buf, np.float32)
        return o[:CHUNK].copy(), o[CHUNK:].copy()

    def close(self):
        if self.p is not None:
            try:
                self.p.stdin.close(); self.p.wait(timeout=5)
            except Exception:
                self.p.kill()
            self.p = None


_helper = None


def network_beats(x, helper=None):
    """Beat and downbeat times (seconds) from the network for mono 22.05 kHz audio x. Raises if the helper is unavailable."""
    global _helper
    h = helper
    if h is None:
        if _helper is None:
            _helper = Helper()
        h = _helper
    if h.path is None:
        raise RuntimeError(f"{HELPER} helper not found")
    spect = mel(x)
    T = len(spect)
    starts = np.arange(-BORDER, T - BORDER, CHUNK - 2 * BORDER)
    if T > CHUNK - 2 * BORDER:
        starts[-1] = T - (CHUNK - BORDER)
    beat = np.full(T, -1000.0, np.float32)
    down = np.full(T, -1000.0, np.float32)
    done = []
    for s in starts:
        ch = spect[max(s, 0):min(s + CHUNK, T)]
        ch = np.pad(ch, ((max(0, -s), max(0, min(BORDER, s + CHUNK - T))), (0, 0)))
        if len(ch) < CHUNK:                                        # a track shorter than 30 s: pad to the network's fixed input
            ch = np.pad(ch, ((0, CHUNK - len(ch)), (0, 0)))
        b, d = h.run(ch)
        done.append((s, b[BORDER:-BORDER], d[BORDER:-BORDER]))
    for s, b, d in reversed(done):                                 # earlier chunks win in the overlap
        lo, hi = max(s + BORDER, 0), min(s + CHUNK - BORDER, T)
        beat[lo:hi] = b[lo - (s + BORDER):hi - (s + BORDER)]
        down[lo:hi] = d[lo - (s + BORDER):hi - (s + BORDER)]
    return peaks(beat, down)


def _dedup(pk, width=1):
    out = []
    it = iter(int(p) for p in pk)
    try:
        p = next(it)
    except StopIteration:
        return np.array(out)
    c = 1
    for p2 in it:
        if p2 - p <= width:
            c += 1
            p += (p2 - p) / c
        else:
            out.append(p)
            p, c = p2, 1
    out.append(p)
    return np.array(out)


def peaks(beat, down):
    """The network's post-processing: local maxima within +-70 ms with probability over 0.5, downbeats moved to the nearest beat."""
    def pick(l):
        pad = np.pad(l, (3, 3), constant_values=-1000.0)
        mx = np.max(np.stack([pad[i:i + len(l)] for i in range(7)]), axis=0)
        return np.nonzero((l == mx) & (l > 0))[0]
    bt, dt = _dedup(pick(beat)) / FPS, _dedup(pick(down)) / FPS
    if len(bt) and len(dt):
        dt = np.array([bt[np.argmin(np.abs(bt - d))] for d in dt])
    return bt, np.unique(dt)


# ------------------------------------------------------------------ combining with SpinList's grid
def line_fit(bt, tol=0.030):
    """One constant tempo + phase through the beats, in tightening passes (beats numbered from beat to beat first, then renumbered from each
    new line). Returns (period, phase, beat index of every input beat, mask of beats within tol of the final line)."""
    ibi = np.diff(bt)
    P = float(np.median(ibi))
    k = np.r_[0, np.cumsum(np.maximum(1, np.round(ibi / P)))].astype(int)
    t0 = float(bt[0])
    mask = np.ones(len(bt), bool)
    for win in (None, 0.25 * P, 0.125 * P, tol, tol):
        if mask.sum() >= 8:
            A = np.vstack([k[mask], np.ones(mask.sum())]).T
            (P, t0), *_ = np.linalg.lstsq(A, bt[mask], rcond=None)
        k = np.round((bt - t0) / P).astype(int)
        if win is not None:
            mask = np.abs(bt - (t0 + P * k)) < win
    return float(P), float(t0), k, mask


def kick_shift(beats, d, lag=LAG, span=0.030):
    """Shift (s) that puts the kick-band rise `lag` after the beat lines, with its sharpness and support; None if too few beats."""
    n = len(d)
    idx = np.round((beats + lag) * 1000).astype(int)
    idx = idx[(idx > 40) & (idx < n - 40)]
    if len(idx) < 16:
        return None
    sh = np.arange(-int(span * 1000), int(span * 1000) + 1)
    score = np.array([d[idx + s].sum() for s in sh])
    j = int(np.argmax(score))
    sharp = float(score[j] / (np.median(score) + 1e-9))
    top = np.percentile(d[idx[:, None] + np.arange(-30, 31)[None, :]].max(axis=1), 90)
    win = d[idx[:, None] + (sh[j] + np.arange(-12, 13))[None, :]]
    support = float(np.mean(win.max(axis=1) >= 0.3 * top)) if top > 0 else 0.0
    return sh[j] / 1000.0, sharp, support


def agreement(bt, spin_beats):
    """(period ratio SpinList / network, share of the network's beats within 35 ms of a SpinList beat), from the beats themselves."""
    s = np.asarray(spin_beats, float)
    if len(s) < 16:
        return None
    P = float(np.median(np.diff(bt)))
    Ps = float(np.median(np.diff(s)))
    j = np.clip(np.searchsorted(s, bt), 1, len(s) - 1)
    near = np.minimum(np.abs(s[j] - bt), np.abs(s[j - 1] - bt))
    return Ps / P, float((near < 0.035).mean())


def combine(bt_beats, bt_downbeats, spin_beats, d, dur, tol=0.030, line_min=0.9, agree_min=0.8, sharp_min=2.0, support_min=0.6):
    """bt_*: the network's beats / downbeats (s). spin_beats: SpinList's beats (s). d: SpinList's 1 kHz kick-attack curve (or None).
    Returns dict(beats (s), downbeat_phase (0-3, or None = keep SpinList's beat 1), bpm, how, conf) or None when the network gave too few
    beats (keep SpinList's grid)."""
    bt = np.asarray(bt_beats, float)
    if len(bt) < 16:
        return None
    conf = {}
    sp = np.asarray(spin_beats, float)
    db_all = np.asarray(bt_downbeats, float)

    def fin(beats, how, bpm):
        """_finish, with one safety net for the network's own result: a tempo under 55 BPM that is a whole-number fraction (2, 3, 4...) of
        SpinList's tempo is the network counting bars or half-bars, not a DJ-range tempo. SpinList's grid stays (never triggered on the 999
        GTZAN clips, once on the 698 club tracks, where the network read a 132 BPM track as 33 BPM)."""
        if how.startswith("net_") and len(sp) >= 16 and len(beats) > 1:
            nb = 60.0 / float(np.median(np.diff(beats)))
            q = (60.0 / float(np.median(np.diff(sp)))) / nb
            if nb < 55.0 and round(q) >= 2 and abs(q - round(q)) < 0.06:
                conf["octave_guard"] = round(nb, 2)
                return _finish(sp, db_all, "spinlist_octave", conf, None)
        return _finish(beats, db_all, how, conf, bpm)

    ag = agreement(bt, sp)
    db = np.asarray(bt_downbeats, float)
    if ag is not None:
        conf.update(spin_ratio=round(ag[0], 4), spin_agree=round(ag[1], 3))
        if abs(ag[0] - 1.0) < 0.02 and ag[1] >= agree_min:
            beats, how = sp, "spinlist_agree"
            return _finish(beats, db, how, conf, None)
    P, t0, k, mask = line_fit(bt, tol)
    inl = float(mask.mean())
    conf.update(inlier=round(inl, 3), bpm=round(60.0 / P, 3))
    if inl >= line_min:
        kk = np.arange(int(np.floor(-t0 / P)) + 1, int(np.floor((dur - t0) / P)) + 1)
        beats = t0 + P * kk
        how = "net_line"
        ks = kick_shift(beats, d) if d is not None else None
        if ks is not None:
            s, sharp, sup = ks
            conf.update(sharp=round(sharp, 2), support=round(sup, 2), shift_ms=round(s * 1000, 1))
            if sharp >= sharp_min and sup >= support_min:
                beats, how = beats + s, "net_line_kick"
        return fin(beats, how, 60.0 / P)
    # not line-like (live playing, tempo changes): the network's own beat times as a tempo map, as in the scoreboard's v4
    return fin(bt, "net_map", None)


def _finish(beats, db, how, conf, bpm):
    beats = np.asarray(beats, float)
    beats = beats[beats >= 0]
    if len(beats) > 1:                                             # no two beats closer than 60 ms (a stray peak next to a real beat)
        keep = np.r_[True, np.diff(beats) >= 0.060]
        beats = beats[keep]
    phase = None                                                   # None: the network's beat 1 is not decisive, keep SpinList's
    if len(db):
        idx = np.array([int(np.argmin(np.abs(beats - x))) for x in db])
        votes = np.sort(np.bincount(idx % 4, minlength=4))[::-1]
        order = np.argsort(np.bincount(idx % 4, minlength=4))[::-1]
        conf["db_votes"] = [int(v) for v in np.bincount(idx % 4, minlength=4)]
        # sane downbeats (at most 60 % of the beats; a network calling most beats "beat 1" has no bar sense on this audio) with a winner
        if votes[0] >= 4 and len(db) <= 0.6 * len(beats):
            phase = int(order[0])
    if bpm is None:
        bpm = 60.0 / float(np.median(np.diff(beats))) if len(beats) > 1 else 0.0
    return dict(beats=beats, downbeat_phase=phase, bpm=float(bpm), how=how, conf=conf)
