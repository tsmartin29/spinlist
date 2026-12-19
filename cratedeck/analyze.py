"""Native track analysis: BPM + beat grid, musical key, waveforms, energy. Writes Pioneer ANLZ files.

Pipeline: macOS afconvert decode -> stereo 22.05 kHz float32 -> mono mix (see mono()) -> numpy DSP. No external analysis libraries.
"""
import struct
import subprocess

import numpy as np

from . import anlz, keys
from . import msgs
from .msgs import Msg

SR = 22050
# Which analysis made a track's grid, waveforms and automatic cues (stored in tracks.analysis_ver; no value = made before 1.0.3):
#   1 = SpinList up to 1.0.1 (grid ~10 ms late, wrong "1" on >4 in 10 tracks)   2 = 1.0.2 grid (never recorded: 1.0.2 had no marker)
#   3 = 1.0.3 development only, never released (3-band waveforms, but MP3 / AAC still on Apple's timeline)
#   4 = 1.0.3: the 1.0.2 grid + the CDJ 3-band waveforms (PWV6 / PWV7 in ANLZ0000.2EX) + the colour overview (PWV4) + MP3 / AAC on
#       Rekordbox's timeline (lead_in) + Rekordbox's entry counts and 4-bit tiny preview
#   5 = 1.0.4 development only, never released (0.5-step tempo, PQT2); not in this build
#   6 = 1.0.5: neural key detector (keynet), a typed key is never overwritten, half-beat check with the kick attack, tempo
#       family check incl. x2 / x0.5 (work/accuracy_95).
#   7 = 1.0.8: the 1.0.4 work on top of 6: the tempo is always on a 0.5 step (127.5, 128) and the grid is built at that tempo; the
#       extended grid (PQT2) Rekordbox writes in every EXT is written too, and PQTZ holds each beat's millisecond rounded down (PQT2
#       holds the microseconds after it)
# Raising it makes the background pass (reanalysis.py) redo every track SpinList analysed itself; Rekordbox's analysis is never touched.
from .features import CDJ_EXPORT_V2
#   8 = 1.1.0: tempomap.py on top of 7: tempo changes inside a track (a tempo per beat in PQTZ / PQT2), beat 1 from the arrangement,
#       a kick at 0:00 anchors the first beat at 0 ms, drum & bass at full tempo; keys get the minor tie rule (MINOR_TIE)
from . import tempomap as _tempomap
#   9 = 1.1.2: mid-mix analysis: the grid, cues and waveforms are measured on (L + R) / 2 like Rekordbox (decode_mixes / mono()); the key,
#       energy, features and the AAC 3-band waveform stay on the left-channel input the key networks were trained on
#   10 = 1.2.0: new beat-grid detection (beatgrid_ai.py): a beat-tracking network finds the beats and beat 1; SpinList's kick-locked
#        grid is kept where the two agree. Only NEW analyses are written as 10. A library made by an earlier SpinList is never re-gridded
#        by itself: the background pass (reanalysis.py) writes BASE_VERSION and the 1.1 grid; "Upgrade grids to the new engine"
#        (gridupgrade.py) is the person's own, undoable choice and skips every grid the person edited.
AI_GRID = True                 # 1.2.0's combined grid (False = the previous grid exactly; the helper program is then never started)
BASE_VERSION = (9 if _tempomap.ENABLED else 7) if CDJ_EXPORT_V2 else 6          # 6 = 1.0.7's analysis (features.CDJ_EXPORT_V2 off); 9 = 1.1.2's
ANALYSIS_VERSION = 10 if AI_GRID else BASE_VERSION
PLACEHOLDER = "/Contents/placeholder.wav"   # the PPTH path in ANLZ files SpinList writes itself (the exporter re-points it on the stick)
ONSET_LAG = 67           # samples from an onset-frame peak to the beat. Was 281; 67 puts beats where Rekordbox puts them (were ~10 ms late)
TEMPO_SWITCH = 1.15      # a 3:2 or 5:4 tempo must fit the beats this much better than the first estimate to replace it
HALF_BEAT_W = (1.0, .5, 1.0, 0.0, -.5)   # onset bands 20-120 Hz, 120-250, 250-2k, 2k-6k, 6k+: kick and clap say "on the beat", open hats "off"
NOTE = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
# Krumhansl-Schmuckler key profiles
KS_MAJ = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KS_MIN = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


# MP3 and AAC files start with encoder "priming" samples (and an MP3 decoder adds 529 samples of delay). Apple's decoder removes them;
# Rekordbox keeps them, so its grids, cues and waveforms (and the CDJ playing them) sit that much later: about 25 ms for an MP3 from
# LAME, about 48 ms for AAC. decode() puts the audio on Rekordbox's timeline by putting that much silence back in front.
LEAD_EXT = (".mp3", ".m4a", ".aac", ".mp4", ".m4b")
MP3_DECODER_DELAY = 529
_LEAD_CACHE = {}


def _afinfo(path):
    """(lead in seconds, is AAC) from `afinfo`, for the compressed types only (cached per file). (0.0, False) when it can't be read."""
    import os
    import pathlib
    import re
    if pathlib.Path(str(path)).suffix.lower() not in LEAD_EXT:
        return 0.0, False
    try:
        st = os.stat(path)
        key = (str(path), st.st_size, st.st_mtime)
        if key in _LEAD_CACHE:
            return _LEAD_CACHE[key]
        out = subprocess.run(["afinfo", str(path)], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return 0.0, False
    fmt = re.search(r"Data format:\s+\d+ ch,\s+(\d+) Hz,\s*(\S*)", out)
    if not fmt:
        return 0.0, False
    m = re.search(r"\d+ valid frames \+ (\d+) priming", out)
    frames = (int(m.group(1)) if m else 0) + (MP3_DECODER_DELAY if str(path).lower().endswith(".mp3") else 0)
    _LEAD_CACHE[key] = frames / int(fmt.group(1)), fmt.group(2).strip("'").lower().startswith("aac")
    return _LEAD_CACHE[key]


def lead_in(path):
    """Seconds Rekordbox's timeline (and so the CDJ's) runs ahead of the audio Apple's decoder returns for this file: the priming that
    CoreAudio strips (as `afinfo` reports it), plus the MP3 decoder delay. 0 for WAV, AIFF and FLAC, and when it can't be read."""
    return _afinfo(path)[0]


def decode(path, sr=SR, mix="mid"):
    """Decode any supported file to mono float32 at `sr` using Apple's built-in afconvert (no third-party codecs), on Rekordbox's
    timeline: sample 0 is the CDJ's 0:00 (see lead_in). `mix`: see mono()."""
    return decode_mixes(path, sr, (mix,))[mix]


def decode_mixes(path, sr=SR, mixes=("mid", "left")):
    """decode() for several mixes of the same file in one pass: {mix: mono float32}. A mono file gives the same array for every mix."""
    lead, aac = _afinfo(path)
    return _decode_mixes(path, sr, mixes, aac, int(round(lead * sr)))


def mono(s, mix="mid", aac=False):
    """(frames, channels) -> mono float32.
    "mid" = (L + R) / 2: the grid, cues and waveforms (Rekordbox analyses both channels: measured 19 Oct 2026 against its grids, cues
    and ANLZ waveforms, report spinlist_left_vs_mid_2026-10-19.md).
    "left" = what SpinList heard up to 1.0.8 with `afconvert -c 1`, which does not mix: it keeps the left channel, except for AAC, where
    Apple's decoder mixes 0.7071 (L + R). The key networks were trained on it, so the key (and the energy rating) stay on it."""
    if s.shape[1] == 1:
        return np.ascontiguousarray(s[:, 0])
    if mix == "left":
        return (s[:, 0] + s[:, 1]) * np.float32(.70710677) if aac else np.ascontiguousarray(s[:, 0])
    return (s[:, 0] + s[:, 1]) * np.float32(.5)


def _decode(path, sr=SR, mix="mid"):
    """Apple's decode alone (no lead_in), mono."""
    return _decode_mixes(path, sr, (mix,), _afinfo(path)[1], 0)[mix]


def _decode_mixes(path, sr, mixes, aac, pad):
    import os
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        p = subprocess.run(["afconvert", "-f", "WAVE", "-d", f"LEF32@{sr}", str(path), tmp], capture_output=True)
        if p.returncode != 0 or os.path.getsize(tmp) <= 44:
            # optional fallback for formats CoreAudio can't read, only if the user happens to have ffmpeg installed
            import shutil
            q = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-vn", "-ac", "2", "-ar", str(sr), "-c:a", "pcm_f32le", "-f", "wav", tmp],
                               capture_output=True) if shutil.which("ffmpeg") else None
            if q is None or q.returncode != 0 or os.path.getsize(tmp) <= 44:
                raise RuntimeError((p.stderr.decode(errors="ignore")[:160] or "could not decode audio"))
        with open(tmp, "rb") as f:
            return _wav_mixes(f, mixes, aac, pad)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _wav_mixes(f, mixes, aac, pad, frames_per_read=1 << 20):
    """The mixes of a float32 WAVE file, read in blocks (a full stereo copy of a long track is never in memory). `pad` zero samples go in
    front (the lead_in)."""
    f.seek(12)
    ch = 1
    while True:
        head = f.read(8)
        if len(head) < 8:
            raise RuntimeError("no audio data")
        cid, sz = head[:4], int.from_bytes(head[4:8], "little")
        if cid == b"fmt ":
            fmt = f.read(sz + (sz & 1))
            ch = max(int.from_bytes(fmt[2:4], "little"), 1)
        elif cid == b"data":
            break
        else:
            f.seek(sz + (sz & 1), 1)
    n = sz // (4 * ch)
    if ch == 1:
        out = np.zeros(pad + n, np.float32)
        out[pad:] = np.frombuffer(f.read(n * 4), np.float32)
        return {m: out for m in mixes}
    out = {m: np.zeros(pad + n, np.float32) for m in mixes}
    done = 0
    while done < n:
        k = min(frames_per_read, n - done)
        s = np.frombuffer(f.read(k * ch * 4), np.float32).reshape(-1, ch)
        for m in mixes:
            out[m][pad + done:pad + done + len(s)] = mono(s, m, aac)
        done += len(s)
        if len(s) < k:
            break
    return out


def _stft_mag(x, n, hop):
    win = np.hanning(n).astype(np.float32)
    frames = 1 + (len(x) - n) // hop
    idx = np.arange(n)[None, :] + hop * np.arange(frames)[:, None]
    return np.abs(np.fft.rfft(x[idx] * win, axis=1)).astype(np.float32)


def onset_envelope(x, hop=256, n=1024):
    """Returns (full envelope, kick-band envelope, fps). Frame i is centred at (i*hop + n/2)/SR seconds."""
    mag = np.log1p(_stft_mag(x, n, hop) * 10)
    flux = np.maximum(mag[1:] - mag[:-1], 0)
    def clean(e):
        e = np.concatenate([[0], e])
        e = e - np.convolve(e, np.ones(43) / 43, mode="same")
        e = np.maximum(e, 0)
        return e / (e.max() + 1e-9)
    full = clean((flux * np.where(np.arange(flux.shape[1]) < 40, 2.0, 1.0)).sum(axis=1))
    kick = clean(flux[:, 1:10].sum(axis=1))
    return full, kick, SR / hop


def estimate_tempo(env, fps, lo=78.0, hi=178.0):
    n = len(env)
    ac = np.correlate(env, env, mode="full")[n - 1:]
    lags = np.arange(len(ac))
    bpms = 60.0 * fps / np.maximum(lags, 1)
    ok = (bpms >= lo * 0.5) & (bpms <= hi * 2)
    prior = np.exp(-0.5 * ((np.log2(np.maximum(bpms, 1)) - np.log2(124.0)) / 0.55) ** 2)
    score = np.where(ok, ac * prior, 0)
    best = int(np.argmax(score[1:])) + 1
    bpm = 60.0 * fps / best
    while bpm < lo:
        bpm *= 2
    while bpm > hi:
        bpm /= 2
    return bpm


def _comb(env, fps, bpm, phase_frames):
    period = 60.0 * fps / bpm
    k = np.arange(int((len(env) - phase_frames) / period))
    pos = phase_frames + k * period
    i0 = np.floor(pos).astype(int)
    fr = pos - i0
    i1 = np.minimum(i0 + 1, len(env) - 1)
    return float((env[i0] * (1 - fr) + env[i1] * fr).sum()) / max(len(k), 1)


def snap_bpm(bpm):
    """The nearest 0.5 step (127.66 -> 127.5, 127.9 -> 128)."""
    return round(float(bpm) * 2) / 2


def refine_grid(env, kick, fps, bpm0):
    mix = env * 0.35 + kick * 1.0
    best = (-1, bpm0, 0.0)
    for bpm in np.arange(bpm0 * 0.985, bpm0 * 1.015, 0.01):
        period = 60.0 * fps / bpm
        for ph in np.arange(0, period, 0.5):
            s_ = _comb(mix, fps, bpm, ph)
            if s_ > best[0]:
                best = (s_, bpm, ph)
    if CDJ_EXPORT_V2:
        bpm = snap_bpm(best[1])      # every tempo is on a 0.5 step (9 Oct 2026); the phase below is picked for it
    else:                            # 1.0.7: snap only when the tempo is already within 0.02 of a whole, half or tenth step
        bpm = best[1]
        for cand in (round(bpm), round(bpm * 2) / 2, round(bpm, 1)):
            if abs(cand - bpm) < 0.02:
                bpm = float(cand)
                break
    # re-pick phase for the (possibly snapped) tempo
    period = 60.0 * fps / bpm
    phs = np.arange(0, period, 0.25)
    sc = [_comb(mix, fps, bpm, p) for p in phs]
    ph = float(phs[int(np.argmax(sc))])
    # frame -> time: frame centre is (i*hop + n/2)/SR; onset rises ~ half a window before the centre
    t_ms = (ph * 256 + 512 + ONSET_LAG) / SR * 1000.0
    period_ms = 60000.0 / bpm
    return bpm, t_ms % period_ms


def _best_comb(mix, fps, bpm):
    period = 60.0 * fps / bpm
    return max(_comb(mix, fps, bpm, p) for p in np.arange(0, period, 1.0))


def other_tempo(env, kick, fps, bpm):
    """The tempo estimate can lock onto a related tempo: drum & bass read as 116 or 88 (2/3 or 1/2 of 174), a 128 track as
    102.4 (4/5). Try x1.5, x2/3, x1.25, x0.8, x2 and x0.5 within 90-180 BPM, scoring the beats on the full onset mix plus the
    kick band alone, and keep whichever fits best. Held-out tracks: right tempo family on 570 of 573 (563 before)."""
    mix = env * 0.35 + kick * 1.0
    score = lambda c: _best_comb(mix, fps, c) + _best_comb(kick, fps, c)
    best, best_bpm = score(bpm), bpm
    for r in (1.5, 2 / 3, 1.25, 0.8, 2.0, 0.5):
        c = bpm * r
        if 90.0 <= c <= 180.0:
            sc = score(c)
            if sc > best:
                best, best_bpm = sc, c
    return best_bpm


def band_onsets(x, hop=256, n=1024):
    """Onset strength in five bands (20-120 Hz, 120-250, 250-2k, 2k-6k, 6k+), each cleaned like onset_envelope()."""
    mag = np.log1p(_stft_mag(x, n, hop) * 10)
    flux = np.maximum(mag[1:] - mag[:-1], 0)
    fr = np.fft.rfftfreq(n, 1 / SR)
    out = []
    for lo, hi in ((20, 120), (120, 250), (250, 2000), (2000, 6000), (6000, SR)):
        e = np.concatenate([[0], flux[:, (fr >= lo) & (fr < hi)].sum(axis=1)])
        e = np.maximum(e - np.convolve(e, np.ones(43) / 43, mode="same"), 0)
        out.append(e / (e.max() + 1e-9))
    return out


HALF_BEAT_COEF = (7.883, 8.97, 28.386, 4.931, -18.894, -12.034, 19.172)   # per (half-off minus on): 5 bands, click, kick attack
HALF_BEAT_BIAS = 0.171        # fitted on 1,664 development tracks against Rekordbox's grid (work/accuracy_95/halfbeat_data.py)


def _kick_attack(x):
    """1 ms kick-band (40-150 Hz) attack strength: how fast its loudness rises over 5 ms. A kick rises sharply, a bass note
    doesn't, so this tells an off-beat bassline from the kick. Built in ~47 s blocks (a few tens of MB)."""
    x = np.asarray(x, np.float32)
    env = np.empty(len(x), np.float32)
    block, pad = 1 << 20, 1 << 15
    for a in range(0, len(x), block):
        lo, hi = max(0, a - pad), min(len(x), a + block + pad)
        seg = x[lo:hi]
        X = np.fft.rfft(seg)
        f = np.fft.rfftfreq(len(seg), 1 / SR)
        X[(f < 40) | (f > 150)] = 0
        full = np.zeros(len(seg), np.complex128)
        full[:len(X)] = 2 * X
        e = np.abs(np.fft.ifft(full)).astype(np.float32)
        env[a:min(len(x), a + block)] = e[a - lo:a - lo + min(block, len(x) - a)]
    k = int(SR / 1000)
    env = np.convolve(env, np.ones(k, np.float32) / k, mode="same")
    env = env[(np.arange(int(len(x) * 1000 / SR)) * SR / 1000).astype(int)]
    d = np.zeros_like(env)
    d[5:] = np.maximum(env[5:] - env[:-5], 0)
    return d


def on_the_beat(x, fps, bpm, phase_ms, d=None):
    """House and techno put open hi-hats and often the bass on the off-beat, and the onset tracker can lock onto them, half a
    beat out. Weigh the evidence for the beat vs half a beat later: five onset bands, a kick 'click' (low thump with a 2-6 kHz
    click) and the kick-band attack. Shift when the half-beat side wins. 98.0 % agreement with Rekordbox on held-out tracks
    (93.6 % before), 0.7 % wrongly shifted."""
    period = 60.0 * fps / bpm
    ph = (phase_ms / 1000.0 * SR - 512 - ONSET_LAG) / 256
    bands = band_onsets(x)
    click = np.sqrt(bands[0] * bands[3])
    diffs = [_comb(e, fps, bpm, (ph + period / 2) % period) - _comb(e, fps, bpm, ph % period) for e in bands + [click]]
    d = _kick_attack(x) if d is None else d
    per_ms = 60000.0 / bpm
    W = np.arange(-40, 41)
    beats = np.arange(phase_ms, len(d) - 70, per_ms)
    on = np.mean([d[int(b) + W].max() for b in beats if b > 60]) if len(beats) else 0.0
    off = np.mean([d[int(b + per_ms / 2) + W].max() for b in beats if b > 60 and b + per_ms / 2 < len(d) - 70]) if len(beats) else 0.0
    diffs.append(float(off - on))
    if float(np.dot(HALF_BEAT_COEF, diffs)) + HALF_BEAT_BIAS > 0:
        return (phase_ms + per_ms / 2) % per_ms
    return phase_ms


def downbeat(beats_ms, peak, low):
    """Which beat (0-3) is beat 1: where the music starts and where its sections change (see autocue.estimate_downbeat)."""
    from . import autocue
    b = np.asarray(beats_ms, float) / 1000.0
    if len(b) < 2:
        return 0
    # The grid's first beat can sit up to a beat into the file (music starting at 0.00 s gets its beat 1 just before the
    # grid's first entry). Score one extra beat in front so that start still counts, then map back to the grid's own beats.
    b = np.concatenate([[b[0] - (b[1] - b[0])], b])
    P, L = [autocue._norm(autocue._per_beat(np.asarray(a, float), b)) for a in (peak, low)]
    return (autocue.estimate_downbeat(P, L) - 1) % 4


_PROFILES = None


def _profiles():
    global _PROFILES
    if _PROFILES is None:
        import json
        import pathlib
        p = json.loads((pathlib.Path(__file__).parent / "resources" / "key_profiles.json").read_text())
        _PROFILES = (np.array(p["major"]), np.array(p["minor"]))
    return _PROFILES


def chroma_peaks(x, n=16384, hop=8192, lo=90, hi=1400, pw=0.6):
    """Tuning-corrected chroma from spectral peaks only (drums/noise contribute little)."""
    mag = _stft_mag(x, n, hop)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    sel = (freqs > lo) & (freqs < hi)
    f, m = freqs[sel], mag[:, sel]
    peak = (m > np.roll(m, 1, axis=1)) & (m >= np.roll(m, -1, axis=1)) & (m > np.median(m, axis=1, keepdims=True) * 4)
    semis = 12 * np.log2(f / 440.0)
    w = (m * peak).sum(axis=0)
    frac = semis - np.round(semis)
    dev = np.angle((w * np.exp(2j * np.pi * frac)).sum()) / (2 * np.pi)
    pc = (np.round(semis - dev) + 9) % 12
    ww = w ** pw
    ch = np.array([ww[pc == c].sum() for c in range(12)])
    return ch / (ch.sum() + 1e-9)


# 1.1.0 minor tie rule: when the network's top key is major and the relative minor (same Camelot number) has at least 30 % of its
# probability, report the minor. GiantSteps Key (604 clips, human labels): 67.4 % -> 69.5 % exact, mixable 81.3 -> 81.5 %; with the
# margin chosen on one half and scored on the other: 68.5 % vs 67.4 % (work/parity_1.1/key_tie_eval.py). None = off (the 1.0.9 key).
MINOR_TIE = 0.7


def minor_tie(pr, margin=None):
    """Index (0-11 major, 12-23 minor, keynet's order) of the key to report from the network's 24 probabilities."""
    margin = MINOR_TIE if margin is None else margin
    k = int(np.argmax(pr))
    if margin is not None and k < 12:
        m = (k + 9) % 12 + 12                       # relative minor: 9 semitones up (C -> Am)
        if pr[m] >= (1 - margin) * pr[k]:
            return m
    return k


def detect_key(x):
    """Camelot key and confidence (0-1) from the neural detector (keynet), with the minor tie rule. Falls back to the older
    profile method if the network can't run."""
    try:
        from . import keynet
        pr = keynet.probabilities(keynet.spectrogram(x))
        k = minor_tie(pr)
        return keynet.camelot(k), float(pr[k])
    except Exception:
        return _detect_key_profiles(x)


def _detect_key_profiles(x):
    seg = x[SR * 15:SR * 165] if len(x) > SR * 180 else x
    ch = chroma_peaks(seg)
    maj, mn = _profiles()
    best, name = -2, None
    for i in range(12):
        for prof, minor in ((maj, False), (mn, True)):
            r = np.corrcoef(ch, np.roll(prof, i))[0, 1]
            if r > best:
                best, name = r, NOTE[i] + ("m" if minor else "")
    return keys.to_camelot(name), float(best)


def waveform(x, per_sec=150):
    """Return (height 0-31, low, mid, high) arrays with per_sec entries per second."""
    w = SR // per_sec            # 147 samples
    n = -(-len(x) // w)          # a last partial entry counts, as in Rekordbox's files (150 entries a second, rounded up)
    seg = np.concatenate([x, np.zeros(n * w - len(x), x.dtype)]).reshape(n, w)
    peak = np.abs(seg).max(axis=1)
    fft = np.abs(np.fft.rfft(seg * np.hanning(w), axis=1))
    freqs = np.fft.rfftfreq(w, 1 / SR)
    low = fft[:, freqs < 250].sum(axis=1)
    mid = fft[:, (freqs >= 250) & (freqs < 2500)].sum(axis=1)
    high = fft[:, freqs >= 2500].sum(axis=1)
    return peak, low, mid, high


# CDJ "3-Band" waveforms, as Rekordbox writes them in ANLZ0000.2EX: PWV7 (detail, 150 entries a second) and PWV6 (overview, 1200
# columns). Each entry is 3 bytes, low / mid / high, 0-127. Without them a CDJ-3000 in 3-Band mode draws the waveform itself, as slowly as
# the song plays. Crossovers, fall-off and scaling were fitted to Rekordbox's own files for the same audio (work/reanalysis_1.0.3).
B3_SPLIT = (250.0, 2500.0)                                   # Hz: low < 250 <= mid < 2500 <= high
B3_RELEASE = (.94, .90, .85)                                 # detail: Rekordbox draws a peak envelope that falls by this much per entry
B3_DETAIL = ((99.1, .85), (81.1, .80), (165.8, 1.70))       # detail value = c * envelope ** g (envelope in full-scale units)
B3_OVERVIEW = ((76.6, .65), (68.4, .45), (338.8, .85))      # overview value = c * mean level ** g
B3_COLUMNS = 1200
PWVC = (80, 100, 100)                                        # the most common values in Rekordbox's PWVC chunk (meaning unknown)
# PWV4, the colour overview in .EXT (what a CDJ-3000 shows as the RGB overview): 1200 columns x 6 bytes, header (6, 1200, 0) like
# Rekordbox's. Byte 0 = peak height, 3 / 4 / 5 = low / mid / high (red / green / blue), 2 = low-band body, 1 = 0x80 + a brightness value
# (0 in silence). Each is c * (column maximum) ** g, fitted to Rekordbox's own PWV4 for the same audio (work/reanalysis_1.0.3/parity).
PWV4_FIT = {0: ("wf_peak", 127.0, 1.05), 2: ("wf_low", 10.08, .55), 3: ("wf_low", 1.612, .95), 4: ("wf_mid", 1.701, .85), 5: ("wf_high", 1.701, .75)}
PWV4_B1 = (-.175, -.254, -.035, -.120, -.148, 72.595)       # byte 1 (low 7 bits) from bytes 0, 2, 3, 4, 5 and a constant


def _band_split(x, block=1 << 18, pad=1 << 13):
    """x split into low / mid / high signals (float32), in blocks so memory stays small on long tracks."""
    n = len(x)
    out = [np.zeros(n, np.float32) for _ in range(3)]
    lims = (0.0,) + B3_SPLIT + (float(SR),)
    for s in range(0, n, block):
        a, b = max(0, s - pad), min(n, s + block + pad)
        X = np.fft.rfft(x[a:b])
        f = np.fft.rfftfreq(b - a, 1 / SR)
        m = min(block, n - s)
        for k in range(3):
            y = np.fft.irfft(np.where((f >= lims[k]) & (f < lims[k + 1]), X, 0), b - a)
            out[k][s:s + m] = y[s - a:s - a + m]
    return out


def three_band(x, per_sec=150):
    """(detail (n, 3) uint8 with n = ceil(len(x) / (SR // per_sec)), the same count as waveform(); overview (1200, 3) uint8)."""
    w = SR // per_sec
    n = -(-len(x) // w)
    if n * w > len(x):
        x = np.concatenate([x, np.zeros(n * w - len(x), np.float32)])
    idx = np.linspace(0, len(x), B3_COLUMNS + 1).astype(int)
    det, ov = [], []
    for k, y in enumerate(_band_split(x)):
        v = np.abs(y[:n * w]).reshape(n, w).max(axis=1).astype(np.float64) + 1e-9
        j = np.arange(n)
        lr = np.log(B3_RELEASE[k])
        env = np.exp(j * lr + np.maximum.accumulate(np.log(v) - j * lr))      # peak hold with fall-off: max over i<=j of v[i] * r**(j-i)
        lvl = np.add.reduceat(np.abs(y), idx[:-1], dtype=np.float64) / np.maximum(np.diff(idx), 1)
        for out, (c, g), a in ((det, B3_DETAIL[k], env), (ov, B3_OVERVIEW[k], lvl)):
            out.append(np.clip(np.rint(c * np.maximum(a, 0) ** g), 0, 127).astype(np.uint8))
    return np.stack(det, axis=1), np.stack(ov, axis=1)


def _chunk_info(f):
    """(PPTH path, set of chunk tags) of an ANLZ file, reading only the chunk headers and the path (fast on large libraries)."""
    import struct
    tags, path = set(), None
    with open(f, "rb") as fh:
        head = fh.read(12)
        if head[:4] != anlz.MAGIC:
            raise ValueError("not an ANLZ file")
        o, size = struct.unpack(">I", head[4:8])[0], fh.seek(0, 2)
        while o + 12 <= size:
            fh.seek(o)
            tag, h, t = fh.read(4), *struct.unpack(">II", fh.read(8))
            if t < 12:
                raise ValueError("corrupt chunk")
            tags.add(tag)
            if tag == b"PPTH" and path is None:
                fh.seek(o + 12)
                n = struct.unpack(">I", fh.read(4))[0]
                path = fh.read(max(n - 2, 0)).decode("utf-16-be")
            o += t
    return path, tags


def pwv4(res, columns=B3_COLUMNS):
    """The colour overview (PWV4 entries, 1200 x 6 bytes) from the analysis's 150-a-second bands."""
    n = len(res["wf_peak"])
    idx = np.linspace(0, n, columns + 1).astype(int)
    hi_idx = np.maximum(idx[1:], idx[:-1] + 1)
    out = np.zeros((columns, 6), np.float64)
    for b, (key, c, g) in PWV4_FIT.items():
        a = np.asarray(res[key], np.float64)
        colmax = np.array([a[i:j].max() if j <= len(a) and j > i else 0.0 for i, j in zip(idx[:-1], hi_idx)])
        out[:, b] = np.clip(np.rint(c * np.maximum(colmax, 0) ** g), 0, 127)
    low7 = np.clip(np.rint(out[:, [0, 2, 3, 4, 5]] @ np.array(PWV4_B1[:5]) + PWV4_B1[5]), 0, 127)
    out[:, 1] = np.where(out[:, 0] > 1, 128 + low7, 0)
    return out.astype(np.uint8)


def is_own_analysis(anlz_dir):
    """True when every ANLZ file in the folder was written by SpinList's own analysis: its PPTH is SpinList's placeholder path and it has
    none of the chunks only Rekordbox writes (PSSI, PVDI; SpinList writes PQT2 too since 1.0.8). Rekordbox's files (imported from master.db,
    or adopted from a stick) carry the real path."""
    import pathlib
    d = pathlib.Path(anlz_dir)
    if not (d / "ANLZ0000.DAT").is_file():
        return False
    try:
        for ext in ("DAT", "EXT", "2EX"):
            f = d / f"ANLZ0000.{ext}"
            if f.exists():
                path, tags = _chunk_info(f)
                if path != PLACEHOLDER or tags & ({b"PSSI", b"PVDI"} if CDJ_EXPORT_V2 else {b"PQT2", b"PSSI", b"PVDI"}):   # PWV4 is ours too since 1.0.3, PQT2 since 1.0.8
                    return False
    except (OSError, ValueError, UnicodeDecodeError):
        return False
    return True


def energy_rating(x, bpm):
    rms = float(np.sqrt(np.mean(x ** 2)) + 1e-9)
    db = 20 * np.log10(rms)
    spec = np.abs(np.fft.rfft(x[: SR * 60] * np.hanning(min(len(x), SR * 60))))
    freqs = np.fft.rfftfreq(min(len(x), SR * 60), 1 / SR)
    centroid = float((spec * freqs).sum() / (spec.sum() + 1e-9))
    e = 0.55 * np.clip((db + 24) / 14, 0, 1) + 0.25 * np.clip((centroid - 800) / 2500, 0, 1) + 0.2 * np.clip((bpm - 95) / 55, 0, 1)
    return int(np.clip(round(1 + e * 9), 1, 10))


def analyze(path, ai_grid=None):
    """ai_grid: None = the release setting (AI_GRID); False = the previous (1.1) grid, as the background pass needs."""
    m = decode_mixes(path)
    return analyze_x(m["mid"], xl=m["left"], aac=_afinfo(path)[1], ai_grid=ai_grid)


def ai_grid_refine(x, beats_ms, d):
    """1.2.0: run the beat-tracking network (beatgrid_ai) and combine its beats with SpinList's grid `beats_ms`. Returns a dict like
    tempomap.refine's (beats_ms, downbeat_phase or None, bpm, bpms) or None, in which case the caller keeps the grid it has: any failure
    of the helper program (missing, crashed, timed out) leaves the track with 1.1's grid and is logged once."""
    global _ai_failed
    if _ai_failed:
        return None
    try:
        from . import beatgrid_ai
        bt, db = beatgrid_ai.network_beats(x)
        r = beatgrid_ai.combine(bt, db, np.asarray(beats_ms, float) / 1000.0, d, len(x) / SR)
    except Exception as e:
        _ai_failed = True
        import sys
        print(f"SpinList: new beat-grid detection unavailable, keeping the previous grid: {e!r}"[:200], file=sys.stderr, flush=True)
        return None
    if r is None or len(r["beats"]) < 2:
        return None
    b = [float(t) * 1000.0 for t in r["beats"]]
    bpms = None
    if r["how"] == "net_map":                      # the network's own beat times: a tempo per beat, as PQTZ / PQT2 can hold
        ib = np.diff(np.asarray(b, float))
        sm = np.array([np.median(ib[max(0, i - 2):i + 3]) for i in range(len(ib))])    # a 5-beat running median: no spikes from a stray beat
        per = np.clip(60000.0 / np.maximum(sm, 1.0), 40.0, 300.0)                     # PQTZ holds the tempo x100 in 16 bits
        bpms = [round(float(v), 2) for v in np.r_[per, per[-1]]]
    return dict(beats_ms=b, downbeat_phase=r["downbeat_phase"], bpm=float(r["bpm"]), bpms=bpms, how=r["how"], conf=r["conf"])


_ai_failed = False


def analyze_x(x, tempo_map=None, key=True, full=True, xl=None, aac=False, ai_grid=None):
    """analyze() on audio already decoded (mono float32 at SR). ai_grid: None = the release setting (AI_GRID), False = 1.1's grid (tests,
    before/after measurements). tempo_map: None = the release setting (tempomap.ENABLED), False = the
    1.0.9 constant-tempo grid exactly (used for before/after measurements). key / full = False skip the key and the waveforms (tests).
    x is the mid mix (grid, cues, waveforms); xl, when given, is 1.0.8's mono (see mono()) for the key, the energy and the features, and
    for the 3-band waveforms of AAC files (Rekordbox's 3-band level matches it there)."""
    xl = x if xl is None else xl
    if len(x) < SR * 10:
        raise RuntimeError("track too short to analyze")
    env, kick, fps = onset_envelope(x)
    bpm0 = estimate_tempo(env * 0.5 + kick, fps)
    bpm, phase_ms = refine_grid(env, kick, fps, bpm0)
    from . import tempomap
    use_map = tempo_map if tempo_map is not None else tempomap.ENABLED
    alt = tempomap.tempo_family(env, kick, fps, bpm) if use_map else other_tempo(env, kick, fps, bpm)
    if alt != bpm:
        bpm, phase_ms = refine_grid(env, kick, fps, alt)
    dur_ms = len(x) / SR * 1000.0
    d = _kick_attack(x)
    phase_ms = on_the_beat(x, fps, bpm, phase_ms, d)
    period_ms = 60000.0 / bpm
    beats = []
    t = phase_ms
    while t < dur_ms:
        beats.append(t)
        t += period_ms
    key, kconf = detect_key(xl) if key else (None, 0.0)
    peak, low, mid, high = waveform(x)
    bp = downbeat(beats, peak, low)
    beat_bpms = None
    if use_map:                                # 1.1.0: tempo changes, beat 1 from the arrangement, a kick at 0:00 (tempomap.py)
        g = tempomap.refine(x, bpm, beats, bp, (peak, low, mid, high), d=d)
        if g:
            beats, bp, bpm, beat_bpms = g["beats_ms"], g["downbeat_phase"], g["bpm"], g["bpms"]
            phase_ms = beats[0]
    if AI_GRID and (ai_grid if ai_grid is not None else True):
        g = ai_grid_refine(x, beats, d)            # 1.2.0: the network's beats + beat 1, SpinList's grid kept where they agree (beatgrid_ai.py)
        if g:
            if not g["how"].startswith("spinlist"):    # where SpinList's own grid is kept, so are its tempo and its tempo per beat (the 1.1 tempo map)
                beats, bpm, beat_bpms = g["beats_ms"], g["bpm"], g["bpms"]
            if g["downbeat_phase"] is not None:    # the network's beat 1 only when its downbeats are decisive; else the arrangement's
                bp = g["downbeat_phase"]
            phase_ms = beats[0]
    if not full:
        return dict(bpm=round(bpm, 2), first_beat_ms=phase_ms, beats_ms=beats, downbeat_phase=bp, beat_bpms=beat_bpms, key=key, key_conf=kconf,
                    duration=len(x) / SR)
    b3, b3_overview = three_band(xl if aac else x)
    return dict(bpm=round(bpm, 2), first_beat_ms=phase_ms, beats_ms=beats, downbeat_phase=bp, beat_bpms=beat_bpms, key=key, key_conf=kconf,
                duration=len(x) / SR, energy=energy_rating(xl, bpm), feat=features(xl, bpm), wf_peak=peak, wf_low=low, wf_mid=mid, wf_high=high,
                b3=b3, b3_overview=b3_overview)


# ------------------------------------------------------------------ ANLZ generation
def _tag(fourcc, header_extra, payload):
    hl = 12 + len(header_extra)
    return fourcc + struct.pack(">II", hl, hl + len(payload)) + header_extra + payload


def _norm(a, hi):
    p = np.percentile(a, 99.5) + 1e-9
    return np.clip(a / p, 0, 1) * hi


def grid_chunks(res):
    """(PQTZ, PQT2) for an analysis result: the classic grid (whole milliseconds) and the extended grid Rekordbox writes beside it in
    the EXT file. PQT2, as measured on 2,986 of 2,994 Rekordbox files in a real library (9 Oct 2026): a header holding the first and
    the last beat of the PQTZ grid (beat in bar, tempo x100, ms), flag 0x01000002 (one tempo; 0x02000002 when it varies), the beat count
    and a checksum (the sum of beat-in-bar + tempo + ms over every PQTZ beat, mod 2^32), then one u16 per beat: the microseconds after its
    PQTZ millisecond (0-999), so PQTZ holds each beat's time rounded down."""
    bp = res["downbeat_phase"]
    if not CDJ_EXPORT_V2:            # 1.0.7: PQTZ only, each beat's millisecond rounded to nearest, no PQT2
        per = res.get("beat_bpms")
        ticks = b"".join(struct.pack(">HHI", ((i - bp) % 4) + 1, int(round((per[i] if per and i < len(per) else res["bpm"]) * 100)), int(round(t)))
                         for i, t in enumerate(res["beats_ms"]))
        return _tag(b"PQTZ", struct.pack(">III", 0, 0x80000, len(res["beats_ms"])), ticks), None
    tempo = int(round(res["bpm"] * 100))
    per = res.get("beat_bpms")                 # 1.1.0: a tempo for every beat when the tempo changes inside the track (tempomap.py)
    beats = []
    for i, t in enumerate(res["beats_ms"]):
        us = int(round(max(t, 0.0) * 1000))
        tp = int(round(per[i] * 100)) if per and i < len(per) else tempo
        beats.append((((i - bp) % 4) + 1, tp, us // 1000, us % 1000))
    pqtz = _tag(b"PQTZ", struct.pack(">III", 0, 0x80000, len(beats)), b"".join(struct.pack(">HHI", b, tp, ms) for b, tp, ms, _ in beats))
    if not beats:
        return pqtz, None
    first, last = beats[0][:3], beats[-1][:3]
    check = sum(b + tp + ms for b, tp, ms, _ in beats) & 0xFFFFFFFF
    flag = 0x01000002 if len({tp for _, tp, _, _ in beats}) == 1 else 0x02000002
    head = struct.pack(">III", 0, flag, 0) + struct.pack(">HHI", *first) + struct.pack(">HHI", *last) + struct.pack(">IIII", len(beats), check, 0, 0)
    pqt2 = _tag(b"PQT2", head, b"".join(struct.pack(">H", us) for *_, us in beats))
    return pqtz, pqt2


def build_anlz(res, dev_path):
    """Return {'DAT': bytes, 'EXT': bytes} for an analysis result."""
    hdr = b"PMAI" + struct.pack(">II", 28, 0) + struct.pack(">IIII", 1, 0x10000, 0x10000, 0)
    # grid: the classic one in the DAT, the extended one (PQT2, written by Rekordbox in every EXT) after the cue lists in the EXT
    pqtz, pqt2 = grid_chunks(res)
    peak, low, mid, high = res["wf_peak"], res["wf_low"], res["wf_mid"], res["wf_high"]
    height = np.clip(np.round(_norm(peak, 31)), 0, 31).astype(np.uint8)
    white = np.clip(np.round(_norm(high / (low + mid + high + 1e-9), 7)), 0, 7).astype(np.uint8)
    detail = (height | (white << 5)).astype(np.uint8)
    # preview 400 columns, tiny preview 100
    def resample(a, n, fn=np.max):
        idx = np.linspace(0, len(a), n + 1).astype(int)
        return np.array([fn(a[idx[i]:max(idx[i + 1], idx[i] + 1)]) for i in range(n)])
    prev = resample(detail.astype(np.int32) & 31, 400).astype(np.uint8) | (resample(detail >> 5, 400, np.mean).astype(np.uint8) << 5)
    tiny = np.rint(resample(height.astype(np.int32), 100) * 15 / 31).astype(np.uint8)       # PWV2 heights are 4 bits (0-15), as Rekordbox writes them
    pwav = _tag(b"PWAV", struct.pack(">II", 400, 0x10000), prev.tobytes())
    pwv2 = _tag(b"PWV2", struct.pack(">II", 100, 0x10000), tiny.tobytes())
    pvbr = _tag(b"PVBR", struct.pack(">I", 0), b"\x00" * 1604)
    ppth = anlz.ppth_chunk(dev_path)
    empty_hot = anlz.build_pcob("hot", [])
    empty_mem = anlz.build_pcob("memory", [])
    dat = anlz.build(hdr, [ppth, pvbr, pqtz, pwav, pwv2, empty_hot, empty_mem])
    # EXT: detail waveforms
    pwv3 = _tag(b"PWV3", struct.pack(">III", 1, len(detail), 0x00960000), detail.tobytes())
    r = np.clip(np.round(_norm(low, 7)), 0, 7).astype(np.uint16)
    g = np.clip(np.round(_norm(mid, 7)), 0, 7).astype(np.uint16)
    b = np.clip(np.round(_norm(high, 7)), 0, 7).astype(np.uint16)
    col = ((r << 13) | (g << 10) | (b << 7) | (height.astype(np.uint16) << 2)).astype(">u2")
    pwv5 = _tag(b"PWV5", struct.pack(">III", 2, len(col), 0x00960305), col.tobytes())
    p4 = pwv4(res)
    pwv4_chunk = _tag(b"PWV4", struct.pack(">III", 6, len(p4), 0), p4.tobytes())                # after PWV5, as Rekordbox orders them
    ext = anlz.build(hdr, [ppth, pwv3, anlz.build_pcob("hot", []), anlz.build_pcob("memory", []),
                           anlz.build_pco2("hot", []), anlz.build_pco2("memory", [])] + ([pqt2] if pqt2 else []) + [pwv5, pwv4_chunk])
    out = dict(DAT=dat, EXT=ext)
    if res.get("b3") is not None:
        # 2EX: the CDJ 3-band waveforms, in Rekordbox's order (PPTH, PWV7, PWV6, PWVC; Rekordbox may add PVDI, which is optional)
        b3, ov = np.asarray(res["b3"], np.uint8), np.asarray(res["b3_overview"], np.uint8)
        pwv7 = _tag(b"PWV7", struct.pack(">III", 3, len(b3), 0x00960000), b3.tobytes())
        pwv6 = _tag(b"PWV6", struct.pack(">II", 3, len(ov)), ov.tobytes())
        pwvc = _tag(b"PWVC", struct.pack(">H", 0), struct.pack(">HHH", *PWVC))
        out["2EX"] = anlz.build(hdr, [ppth, pwv7, pwv6, pwvc])
    return out



def fine_bands(res):
    """peak, low, mid, high as 8-bit values (150 a second), each scaled by its own 99th percentile, for the high-resolution waveform view."""
    out = []
    for key in ("wf_peak", "wf_low", "wf_mid", "wf_high"):
        a = np.asarray(res[key], dtype=np.float64)
        ref = np.percentile(a[a > 0], 99) if (a > 0).any() else 1.0
        out.append(np.clip(a / max(ref, 1e-12), 0, 1.4) / 1.4 * 255)
    return np.stack(out, axis=1).round().astype(np.uint8)

def write_files(d, res):
    """Write a track's analysis files. Each file is written whole, then renamed into place, so an export or a quit part-way through
    never sees half a file. A 2EX left from earlier (e.g. Rekordbox's, before the track was re-analysed here) is replaced, or removed
    if this analysis has none, so the folder never mixes two analyses."""
    import os
    d.mkdir(parents=True, exist_ok=True)
    files = {f"ANLZ0000.{ext}": data for ext, data in build_anlz(res, PLACEHOLDER).items()}
    files["ANLZ0000.BND"] = fine_bands(res).tobytes()
    for name, data in files.items():
        tmp = d / (".tmp_" + name)
        tmp.write_bytes(data)
        os.replace(tmp, d / name)
    if "ANLZ0000.2EX" not in files and (d / "ANLZ0000.2EX").exists():
        (d / "ANLZ0000.2EX").unlink()


# Which key a fresh analysis stores. A key the user typed in is kept, and a Rekordbox-imported track keeps Rekordbox's key;
# otherwise the analysed key replaces whatever was there (including a key in the file's tags: on human-labelled dance music the
# detector is right 67 % of the time, Rekordbox 59 %, Beatport's tags 26 %; work/accuracy_95, 9 Oct 2026). Parameter: the
# analysed key.
# 1.1.2: a BPM or energy the user typed in (server.update_track sets bpm_user / energy_user) is kept the same way.
BPM_SQL = "case when coalesce(bpm_user,0)=1 then bpm else ? end"
ENERGY_SQL = "case when coalesce(energy_user,0)=1 then energy else ? end"
KEY_SQL = "case when coalesce(key_user,0)=1 or (rb_id is not null and key is not null) then key else coalesce(?, key) end"
# 19 Oct 2026 (Serato import, serato.py): a key that came in from the DJ's Serato library is kept the same way as rekordbox's.
KEY_SQL_SERATO = ("case when coalesce(key_user,0)=1 or (rb_id is not null and key is not null) or (key is not null and exists (select 1 "
                  "from serato_tracks s where s.track_id=tracks.id and json_extract(s.imported, '$.key') is not null)) "
                  "then key else coalesce(?, key) end")


def _has_serato(con):
    return con.execute("select 1 from sqlite_master where type='table' and name='serato_tracks'").fetchone() is not None


def key_sql(con):
    return KEY_SQL_SERATO if _has_serato(con) else KEY_SQL


def keep_serato(con, tid):
    """A track imported from Serato keeps Serato's beat grid and BPM after a fresh SpinList analysis (serato.after_analysis)."""
    if not _has_serato(con):
        return False
    from . import serato
    return serato.after_analysis(con, tid)


def analyze_and_store(con, tid, store_root):
    import pathlib
    from . import gridedit
    row = con.execute("select * from tracks where id=?", (tid,)).fetchone()
    d = pathlib.Path(store_root) / "anlz" / str(tid)
    kept = gridedit.user_grid(d)                          # a grid the person edited: carried over byte for byte, with its BPM and cues
    res = analyze(row["path"])
    write_files(d, res)
    if kept:
        gridedit.put_user_grid(d, kept)
        res.update((k, v) for k, v in gridedit.read(con, tid).items() if k in ("beats_ms", "beat_bpms", "bpm", "downbeat_phase"))
        res["first_beat_ms"] = res["beats_ms"][0]         # callers that plan cues from this result plan them on the person's grid
    sig = None if kept else gridedit.grid_sig(d)           # the automatic grid as written: a later difference means the person edited it (gridupgrade.py)
    con.execute(f"update tracks set bpm={BPM_SQL}, key={key_sql(con)}, energy={ENERGY_SQL}, analyzed=1, anlz=?, duration=?, feat=?, analysis_ver=?, grid_sig=coalesce(?, grid_sig) where id=?",
                (res["bpm"], res["key"], res["energy"], str(d), row["duration"] or res["duration"], __import__("json").dumps(res["feat"]), ANALYSIS_VERSION, sig, tid))
    keep_serato(con, tid)
    if not kept and not con.execute("select 1 from cues where track_id=?", (tid,)).fetchone():       # a fresh analysis gets automatic cues if the track has none
        try:
            from . import autocue
            plan = autocue.plan_from_analysis(res)
            if plan:
                autocue.apply(con, tid, plan, "missing")
        except Exception:
            pass
    con.commit()
    return res


SKIPPED_NOT_OURS = "skipped: this track's analysis is not SpinList's"


def analyze_worker(args):
    """Pure compute step for a pool worker: (id, path, store_root[, only_ours[, serato_grid[, options]]]) -> (id, summary | None, error | None).
    options: dict(ai_grid=False) writes the previous (1.1) grid and BASE_VERSION (the background pass, which never re-grids by itself).
    Writes this track's ANLZ files (each track has its own folder, so workers never collide). The database is updated by the caller.
    only_ours: leave the folder alone unless it holds SpinList's own analysis (checked again just before writing).
    serato_grid: (beats_ms, bpms, beat-in-bar) of a track imported from Serato: written into the new files in place of SpinList's grid.
    A grid the person edited in SpinList (gridedit.user_grid: .orig beside the files) is put back into the new files byte for byte, its
    BPM is kept and no cue plan is made, so the cues placed on it stay; only the key, energy and waveforms are redone."""
    import json
    import pathlib
    tid, path, store_root = args[:3]
    only_ours = len(args) > 3 and args[3]
    serato_grid = args[4] if len(args) > 4 else None
    opts = args[5] if len(args) > 5 and args[5] else {}
    ai = opts.get("ai_grid")
    ver = ANALYSIS_VERSION if (AI_GRID and ai is not False) else BASE_VERSION
    try:
        d = pathlib.Path(store_root) / "anlz" / str(tid)
        if only_ours and not is_own_analysis(d):
            return tid, None, SKIPPED_NOT_OURS
        from . import gridedit
        kept = gridedit.user_grid(d)                      # a grid the person edited: carried over byte for byte, with its BPM and cues
        res = analyze(path, ai_grid=ai)
        if only_ours and not is_own_analysis(d):          # e.g. a Rekordbox import replaced the folder while this track was being analysed
            return tid, None, SKIPPED_NOT_OURS
        write_files(d, res)
        if serato_grid:
            from . import serato
            serato.write_grid(d, *serato_grid)
        if kept:
            gridedit.put_user_grid(d, kept)
            res["bpm"] = kept["bpm"]
        try:
            from . import autocue
            cue_plan = None if kept else autocue.plan_from_analysis(res)     # no plan on a grid that was thrown away
        except Exception:
            cue_plan = None
        sig = None if (kept or serato_grid) else gridedit.grid_sig(d)
        return tid, dict(bpm=res["bpm"], key=res["key"], energy=res["energy"], duration=res["duration"], feat=json.dumps(res["feat"]), anlz=str(d), cue_plan=cue_plan,
                         ver=ver, grid_kept=bool(kept), grid_sig=sig), None
    except Exception as e:
        return tid, None, f"{type(e).__name__}: {str(e)[:140]}"


def store_summary(con, tid, s):
    row = con.execute("select duration from tracks where id=?", (tid,)).fetchone()
    if row is None:                     # the track was deleted while it was being analyzed
        return False
    con.execute(f"update tracks set bpm={BPM_SQL}, key={key_sql(con)}, energy={ENERGY_SQL}, analyzed=1, anlz=?, duration=?, feat=?, analysis_ver=?, grid_sig=coalesce(?, grid_sig) where id=?",
                (s["bpm"], s["key"], s["energy"], s["anlz"], row["duration"] or s["duration"], s["feat"], s.get("ver"), s.get("grid_sig"), tid))
    keep_serato(con, tid)
    if s.get("cue_plan") and not con.execute("select 1 from cues where track_id=?", (tid,)).fetchone():
        from . import autocue
        autocue.apply(con, tid, s["cue_plan"], "missing")
    return True


def _low_priority():
    import os
    try:
        os.nice(15)
    except OSError:
        pass


def analyze_many(con, ids, store_root, progress=None, workers=None, low_priority=False, store=None, only_ours=False, keep_serato_grid=True, ai_grid=None):
    """Analyze tracks on several CPU cores. Returns dict(analyzed, failed, errors). Safe for any number of ids, including zero.
    low_priority: the worker processes run niced (the app's own process is untouched). store(con, id, summary) replaces store_summary.
    only_ours: tracks whose folder does not hold SpinList's own analysis are skipped (see analyze_worker).
    keep_serato_grid: tracks imported from Serato keep Serato's grid in the files written (serato.analyze_imported turns it off: it
    compares SpinList's own grid with Serato's first).
    ai_grid: None = the release setting; False = the previous (1.1) grid and BASE_VERSION (the background pass: it never re-grids by itself)."""
    import multiprocessing as mp
    import os
    store = store or store_summary
    rows = []
    serato_grid = None
    if keep_serato_grid and _has_serato(con):
        from . import serato
        serato_grid = serato.grid_for_analysis
    for tid in ids:
        r = con.execute("select path from tracks where id=?", (tid,)).fetchone()
        if r:
            g = serato_grid(con, tid) if serato_grid else None
            if ai_grid is not None:
                rows.append((tid, r["path"], str(store_root), only_ours, g, dict(ai_grid=ai_grid)))
            elif g:
                rows.append((tid, r["path"], str(store_root), only_ours, g))
            else:
                rows.append((tid, r["path"], str(store_root), True) if only_ours else (tid, r["path"], str(store_root)))
    ok = err = 0
    errors = []
    n = len(rows)
    if not n:
        return dict(analyzed=0, failed=0, errors=[])
    from . import workers as _workers
    workers = workers or _workers.pool_size("analyze", n)          # at most 4, fewer when memory is short (workers.py)
    def take(tid, s, e, i):
        nonlocal ok, err
        if s and store(con, tid, s):
            ok += 1
        elif e or not s:
            err += 1
            errors.append(dict(id=tid, **msgs.fields("error", e or Msg("track removed", "analysis.track_removed"))))
        con.commit()                     # after EVERY track: the next result may be minutes away, and an open write transaction locks everyone else out (db.py)
        if progress:
            progress(i, n, Msg("Analyzing", "analysis.analyzing"))
    if workers == 1 and not low_priority:
        for i, args in enumerate(rows, 1):
            take(*analyze_worker(args), i)
    else:
        with mp.Pool(workers, initializer=_low_priority if low_priority else None, maxtasksperchild=_workers.MAX_TASKS_PER_WORKER) as pool:   # a fresh process every few tracks: memory climbs with every track otherwise
            for i, (tid, s, e) in enumerate(pool.imap_unordered(analyze_worker, rows, chunksize=1), 1):
                take(tid, s, e, i)
    con.commit()
    return dict(analyzed=ok, failed=err, errors=errors[:20])


def quick_energy(args):
    """Worker for parallel energy-only pass: (id, path, bpm) -> (id, energy | None). Keeps existing grids untouched."""
    tid, path, bpm = args
    try:
        x = decode(path, mix="left")[: SR * 240]
        return tid, energy_rating(x, bpm or 124.0)
    except Exception:
        return tid, None


def features(x, bpm):
    """Raw energy features: loudness, drum/onset density, brightness, bass weight."""
    seg = x[: SR * 240]
    rms_db = 20 * np.log10(float(np.sqrt(np.mean(seg ** 2))) + 1e-9)
    # short-term loudness: mean of the loudest 60% windows (ignores long breakdowns/intros)
    w = SR * 2
    n = len(seg) // w
    if n >= 3:
        wr = np.sqrt((seg[: n * w].reshape(n, w) ** 2).mean(axis=1))
        loud_db = 20 * np.log10(np.sort(wr)[int(n * 0.4):].mean() + 1e-9)
    else:
        loud_db = rms_db
    env, kick, fps = onset_envelope(seg)
    peaks = (env[1:-1] > env[:-2]) & (env[1:-1] >= env[2:]) & (env[1:-1] > 0.25)
    onset_rate = float(peaks.sum()) / (len(seg) / SR)
    m = min(len(seg), SR * 60)
    spec = np.abs(np.fft.rfft(seg[:m] * np.hanning(m)))
    freqs = np.fft.rfftfreq(m, 1 / SR)
    centroid = float((spec * freqs).sum() / (spec.sum() + 1e-9))
    bass = float(spec[(freqs > 30) & (freqs < 150)].sum() / (spec.sum() + 1e-9))
    return dict(loud=float(loud_db), onset=onset_rate, centroid=centroid, bass=bass, bpm=float(bpm or 0))


def quick_features(args):
    """Parallel worker: (id, path, bpm) -> (id, features | None)."""
    tid, path, bpm = args
    try:
        return tid, features(decode(path, mix="left"), bpm)
    except Exception:
        return tid, None
