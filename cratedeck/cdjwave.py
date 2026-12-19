"""CDJ waveform colourways.

In RGB mode a CDJ draws the colour stored in each column of the track's analysis file (the PWV5 "colour detail" waveform: per entry
3 bits red, 3 bits green, 3 bits blue, 5 bits height). Rekordbox fills those with low = red, mid = green, high = blue. This rewrites
only the colour bits of PWV5, choosing each column's colour from a palette by that moment's spectral balance (bass-heavy to bright),
exactly as SpinList's own waveform does. Heights, the beat grid, cues and every other chunk are left byte-for-byte alone, and it only
touches the copy written to the stick: Rekordbox's data and your library are never modified.

Not changed: the colour overview strip (PWV4) keeps Rekordbox's colours (its format is not safe to reproduce), and the player must
be set to the RGB waveform. The 3-band and blue waveform modes use colours fixed in the player.
"""
import json
import pathlib

import numpy as np

from . import anlz, energy

RES = pathlib.Path(__file__).parent / "resources"
_DATA = json.loads((RES / "waveform_palettes.json").read_text())
ORDER = _DATA["order"]
NAMES = _DATA["names"]
PALETTES = {k: [(p, tuple(c)) for p, c in v] for k, v in _DATA["palettes"].items()}
PALETTES["testgreen"] = [(0.0, (0, 255, 0)), (1.0, (0, 255, 0))]          # an unmistakable pattern for checking what a player reads: every column pure green
NAMES["testgreen"] = "Test pattern (all green)"


def choices():
    return [dict(key=k, name=NAMES[k], stops=[[p, list(c)] for p, c in PALETTES[k]]) for k in ORDER]


def palette_rgb(key, t):
    """Vector palette lookup: t in 0..1 (array) -> (n, 3) float RGB 0..255."""
    P = PALETTES[key]
    t = np.clip(np.asarray(t, float), 0, 1)
    out = np.zeros((len(t), 3))
    for (p0, c0), (p1, c1) in zip(P[:-1], P[1:]):
        m = (t >= p0) & (t <= p1)
        if m.any():
            u = ((t[m] - p0) / (p1 - p0))[:, None]
            out[m] = np.array(c0) * (1 - u) + np.array(c1) * u
    return out


def _colors(key, pk, lo, mi, hi):
    """Per-column 3-bit R, G, B (0..7) from the bands, matching SpinList's on-screen waveform."""
    tot = lo + mi + hi
    cen = np.where(tot > 1e-6, (mi * .5 + hi) / np.maximum(tot, 1e-6), 0)
    sel = (lo > .12) & (pk > .1)
    vals = cen[sel] if sel.any() else cen
    clo, chi, med = np.percentile(vals, 5), np.percentile(vals, 95), np.percentile(vals, 50)
    if chi - clo < .1:
        clo, chi = med - .05, med + .05
    t = .42 + (cen - med) / (chi - clo) * 1.35
    if len(t) > 8:                                                    # a few columns of smoothing: on a CDJ every column is several pixels wide, so noise would look like stripes
        k = np.ones(5) / 5.0
        t = np.convolve(np.pad(t, 2, mode="edge"), k, mode="valid")
    rgb = palette_rgb(key, t)
    loud = np.clip(np.maximum(pk, (lo * .9 + mi * .8 + hi) / 2.2), 0, 1)
    top = np.maximum(rgb.max(axis=1, keepdims=True), 1.0)
    level = (7.0 * (.62 + .38 * loud))[:, None]                       # the strongest channel: 7 when loud, dimmer when quiet
    v = rgb / top * level
    q = np.rint(v).clip(0, 7).astype(np.uint16)
    return q[:, 0], q[:, 1], q[:, 2]


def _bands_for(entries_n, src_dir, v5):
    """Finest bands available, resampled to the PWV5 entry count; else the 3-bit bands in PWV5 itself."""
    pk = ((v5 >> 2) & 31) / 31.0
    b = energy.load_bands(src_dir) if src_dir else None
    if b is not None and len(b[1]) >= 50:
        _, lo, mi, hi = [np.asarray(x, float) for x in b]
        if len(lo) != entries_n:
            idx = np.minimum((np.arange(entries_n) * len(lo) / entries_n).astype(int), len(lo) - 1)
            lo, mi, hi = lo[idx], mi[idx], hi[idx]
        return pk, lo, mi, hi
    return pk, ((v5 >> 13) & 7) / 7.0, ((v5 >> 10) & 7) / 7.0, ((v5 >> 7) & 7) / 7.0


def recolor_pwv5_payload(payload, key, src_dir=None):
    v5 = np.frombuffer(payload, dtype=">u2").astype(np.uint16)
    pk, lo, mi, hi = _bands_for(len(v5), src_dir, v5)
    r, g, b = _colors(key, pk, lo, mi, hi)
    out = (v5 & np.uint16(0x007F)) | (r << 13) | (g << 10) | (b << 7)        # keep the 5 height bits and the 2 low bits as they were
    return out.astype(">u2").tobytes()


def recolor_ext(ext_bytes, key, src_dir=None):
    """Return the .EXT file with only the PWV5 colour bits rewritten (same length, same chunk layout)."""
    if key not in PALETTES:
        return ext_bytes
    header, chunks = anlz.split(ext_bytes)
    new = []
    for tag, raw in chunks:
        if tag == b"PWV5":
            hl = int.from_bytes(raw[4:8], "big")
            body = recolor_pwv5_payload(raw[hl:], key, src_dir)
            if len(body) == len(raw) - hl:
                raw = raw[:hl] + body
        new.append(raw)
    return anlz.build(header, new)
