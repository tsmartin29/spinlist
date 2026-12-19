"""Musical key from audio with a small neural network (numpy only). On 604 human-labelled dance-music clips (GiantSteps Key):
67.4 % exact, 81.3 % safe to mix (exact, one step or relative); Rekordbox 58.8 % / 73.3 %; SpinList 1.0.x's profile method
52.2 % / 73.3 %. Seven networks trained on the GiantSteps MTG Key set vote (work/accuracy_95/train_cnn.py, Oct 2026).

    detect(x) -> (camelot, confidence)     x = mono float32 audio at analyze.SR

The trained weights (resources/keynet_weights.npz) are NOT part of the open-source tree: they were trained on the GiantSteps
MTG Key clips (Beatport previews), whose audio carries no licence that allows redistributing a model trained on it under the GPL.
Without the file, analyze.detect_key falls back to the key-profile method. Put weights you trained on data you may use at
resources/keynet_weights.npz (same array names) to turn the network back on.
"""
import pathlib

import numpy as np

from . import keys

SR = 22050
N, HOP = 16384, 4410                    # 0.74 s windows, 5 frames a second
BPS, F0, NBINS = 2, 32.703, 168         # 2 bins per semitone from C1 (32.7 Hz) to B7
NOTE = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
CHUNK, MARGIN = 256, 12                 # frames per piece; the five 5x5 layers see 10 frames each side
_FB = None
_NETS = None


def _filterbank():
    f = np.fft.rfftfreq(N, 1 / SR)
    keep = f < F0 * 2 ** ((NBINS + 2) / (12 * BPS))
    f = f[keep]
    cents = 1200 * np.log2(np.maximum(f, 1e-3) / F0)
    centres = np.arange(NBINS) * 1200 / (12 * BPS)
    W = np.maximum(0, 1 - np.abs(cents[:, None] - centres[None, :]) / (1200 / (12 * BPS)))
    W /= W.sum(axis=0, keepdims=True) + 1e-9
    return int(keep.sum()), W.astype(np.float32)


def spectrogram(x):
    global _FB
    if _FB is None:
        _FB = _filterbank()
    nk, W = _FB
    x = np.asarray(x, np.float32)
    win = np.hanning(N).astype(np.float32)
    frames = max(0, 1 + (len(x) - N) // HOP)
    out = np.empty((frames, NBINS), np.float32)
    for a in range(0, frames, 128):
        b = min(frames, a + 128)
        idx = np.arange(N)[None, :] + HOP * np.arange(a, b)[:, None]
        out[a:b] = np.abs(np.fft.rfft(x[idx] * win, axis=1)[:, :nk]) @ W
    return np.log1p(100 * out).astype(np.float16).astype(np.float32)


def _load():
    global _NETS
    if _NETS is None:
        z = np.load(pathlib.Path(__file__).parent / "resources" / "keynet_weights.npz")
        nets = {}
        for k in z.files:
            n, name = k.split("/", 1)
            nets.setdefault(n, {})[name] = z[k].astype(np.float32)
        _NETS = [nets[k] for k in sorted(nets)]
    return _NETS


def _conv(x, w, b, pad):
    pt, pf = pad
    if pt or pf:
        x = np.pad(x, ((0, 0), (pt, pt), (pf, pf)))
    C, T, F = x.shape
    O, _, kt, kf = w.shape
    To, Fo = T - kt + 1, F - kf + 1
    s = x.strides
    cols = np.lib.stride_tricks.as_strided(x, (C, kt, kf, To, Fo), (s[0], s[1], s[2], s[1], s[2]))
    return np.tensordot(w, cols, axes=([1, 2, 3], [0, 1, 2])) + b[:, None, None]


def _elu(x):
    return np.where(x > 0, x, np.expm1(np.minimum(x, 0)))


def _bn(x, p, i):
    g, b, m, v = p[f"{i}.weight"], p[f"{i}.bias"], p[f"{i}.running_mean"], p[f"{i}.running_var"]
    return (x - m[:, None, None]) / np.sqrt(v[:, None, None] + 1e-5) * g[:, None, None] + b[:, None, None]


def _frames(p, spec):
    """Per-frame key logits (24, T) for one network."""
    x = spec[None]
    for c in (0, 3, 6, 9, 12):
        x = _bn(_elu(_conv(x, p[f"{c}.weight"], p[f"{c}.bias"], (2, 2))), p, c + 2)
    x = _bn(_elu(_conv(x, p["16.weight"], p["16.bias"], (0, 0))), p, 18)
    return _conv(x, p["20.weight"], p["20.bias"], (0, 0))[:, :, 0]


def _logits(p, spec):
    """Mean over time of the per-frame logits, worked out a piece at a time (a few MB instead of ~0.5 GB on a long track).
    Each piece carries MARGIN frames of real context on both sides, so the result equals the whole-track computation."""
    T = len(spec)
    if T <= CHUNK + 2 * MARGIN:
        return _frames(p, spec).mean(axis=1)
    total = np.zeros(24, np.float64)
    for a in range(0, T, CHUNK):
        b = min(T, a + CHUNK)
        lo, hi = max(0, a - MARGIN), min(T, b + MARGIN)
        z = _frames(p, spec[lo:hi])
        total += z[:, a - lo:a - lo + (b - a)].sum(axis=1)
    return (total / T).astype(np.float32)


def probabilities(spec):
    out = []
    for p in _load():
        z = _logits(p, spec)
        z = np.exp(z - z.max())
        out.append(z / z.sum())
    return np.mean(out, axis=0)


def camelot(k):
    root = {"C#": "Db", "D#": "Eb", "G#": "Ab", "A#": "Bb"}.get(NOTE[k % 12], NOTE[k % 12])
    return keys.to_camelot(root + ("m" if k >= 12 else ""))


def detect(x):
    pr = probabilities(spectrogram(x))
    k = int(pr.argmax())
    return camelot(k), float(pr[k])
