"""Energy ratings (1-10).

An energy rating should answer "how hard does this track hit when it is going full on?", not "how loud is the first minute".
For every analyzed track this reads the fine waveform data (bass / mid / high / peak, 150 points a second) and measures the track's
FULL-ON sections: sustained intensity, bass drive, drum density and brightness, together with its loudness and tempo. Each is
ranked against your own library, blended, and scaled so ratings spread naturally across 1-10 (a library of bangers is allowed to
have many 8s and 9s, instead of being forced into equal-sized groups).

Ratings you set by hand are kept: a track is only re-rated if its current value is still the one this feature gave it.
"""
import json
import pathlib

import numpy as np

from . import anlz
from .msgs import Msg

RATE = 150
WEIGHTS = dict(loud=.12, sustain=.24, drive=.12, drums=.20, bass=.12, bright=.06, tempo=.14)       # raw loudness counts least: it reflects recording level as much as energy


def load_bands(anlz_dir):
    """peak, low, mid, high as float arrays in 0..1 (150 a second), from the finest data that exists, or None."""
    d = pathlib.Path(anlz_dir)
    try:
        b = d / "ANLZ0000.BND"
        if b.exists():
            a = np.frombuffer(b.read_bytes(), np.uint8).reshape(-1, 4) / 255.0
            return a[:, 0], a[:, 1], a[:, 2], a[:, 3]
        pk = lo = mi = hi = None
        ext = d / "ANLZ0000.EXT"
        if ext.exists():
            data = ext.read_bytes()
            for tag, o, h, t in anlz.iter_chunks(data):
                if tag == b"PWV5":
                    v = np.frombuffer(data[o + h:o + t], dtype=">u2")
                    pk = ((v >> 2) & 31) / 31.0
                    lo, mi, hi = ((v >> 13) & 7) / 7.0, ((v >> 10) & 7) / 7.0, ((v >> 7) & 7) / 7.0
        ex2 = d / "ANLZ0000.2EX"
        if ex2.exists():
            data = ex2.read_bytes()
            for tag, o, h, t in anlz.iter_chunks(data):
                if tag == b"PWV7":
                    a = np.frombuffer(data[o + h:o + t], np.uint8).reshape(-1, 3).astype(float)
                    def n(x):
                        pos = x[x > 0]
                        return np.clip(x / (np.percentile(pos, 99) if len(pos) else 1.0), 0, 1.3)
                    lo, mi, hi = n(a[:, 0]), n(a[:, 1]), n(a[:, 2])
                    if pk is None or len(pk) != len(lo):
                        pk = np.clip((lo * .9 + mi * .8 + hi) / 2.7, 0, 1)
        if pk is not None and lo is not None:
            m = min(len(pk), len(lo), len(mi), len(hi))
            return pk[:m], lo[:m], mi[:m], hi[:m]
    except Exception:
        return None
    return None


def band_features(bands):
    """Structure-aware features from the waveform bands (all relative to the track itself)."""
    pk, lo, mi, hi = [np.asarray(b, float) for b in bands]
    w = RATE                                               # 1-second windows
    n = len(pk) // w
    if n < 20:
        return None
    comp = np.clip((lo * .9 + mi * .8 + hi) / 2.7, 0, 1.3)
    win = lambda a: a[:n * w].reshape(n, w)
    C = win(comp).mean(axis=1)
    order = np.argsort(C)[::-1]
    top = order[:max(5, int(n * .35))]                    # the track's full-on moments
    ref = float(C[top].mean()) + 1e-9
    sustain = float((C >= .7 * C.max()).mean()) if C.max() > 0 else 0.0
    drive = ref / (float(C.max()) + 1e-9)
    LO, MI, HI, PK = win(lo).mean(axis=1), win(mi).mean(axis=1), win(hi).mean(axis=1), win(pk)
    bass = float(LO[top].mean())
    bright = float((HI[top] / (LO[top] + MI[top] + HI[top] + 1e-9)).mean())
    # drum density: transients per second inside the full-on moments (local peaks of the peak envelope that clearly stand out)
    dens = []
    for i in top[:60]:
        seg = PK[i]
        sm = np.convolve(seg, np.ones(9) / 9, mode="same")
        pkm = (seg[1:-1] > seg[:-2]) & (seg[1:-1] >= seg[2:]) & (seg[1:-1] > sm[1:-1] * 1.18) & (seg[1:-1] > .15)
        dens.append(float(pkm.sum()))
    drums = float(np.mean(dens)) if dens else 0.0
    breakdown = float((C < .35 * ref).mean())
    return dict(sustain=sustain, drive=drive, bass=bass, bright=bright, drums=drums, breakdown=breakdown)


def _rank(v):
    v = np.asarray(v, float)
    return v.argsort().argsort() / max(len(v) - 1, 1)


def rate_all(con, progress=None):
    """(Re)rate every analyzed track. Returns dict(rated, kept, no_data)."""
    rows = []
    for r in con.execute("select id, anlz, feat, energy, bpm from tracks where missing=0 and anlz is not null and feat is not null"):
        try:
            f = json.loads(r["feat"])
        except Exception:
            continue
        rows.append((r["id"], r["anlz"], f, r["energy"] or 0, r["bpm"] or f.get("bpm") or 0))
    if len(rows) < 10:
        return dict(rated=0, kept=0, no_data=0)
    feats, keep = [], []
    for i, (tid, d, f, e, bpm) in enumerate(rows):
        if progress and i % 100 == 0:
            progress(i, len(rows), Msg("Measuring the full-on sections of every track", "energy.measuring_sections"))
        bands = load_bands(d)
        bf = band_features(bands) if bands is not None else None
        feats.append(bf); keep.append(bf is not None)
    ok = [i for i, k in enumerate(keep) if k]
    if len(ok) < 10:
        return dict(rated=0, kept=0, no_data=len(rows))
    g = lambda key: np.array([feats[i][key] for i in ok])
    loud = np.array([rows[i][2].get("loud", -20) for i in ok], float)
    bpm = np.array([rows[i][4] if rows[i][4] else 120 for i in ok], float)
    bpm = np.where(bpm < 90, bpm * 2, bpm)                     # half-time readings
    parts = dict(loud=_rank(loud), sustain=_rank(g("sustain") * .6 + g("drive") * .4), drive=_rank(g("drive")), drums=_rank(g("drums")),
                 bass=_rank(g("bass")), bright=_rank(g("bright")), tempo=_rank(np.clip(bpm, 100, 150)))
    score = sum(WEIGHTS[k] * parts[k] for k in WEIGHTS)
    s5, s95 = np.percentile(score, [5, 95])
    absolute = np.clip((score - s5) / max(s95 - s5, 1e-9), 0, 1)
    final = np.clip(np.round(1 + 9 * (.45 * _rank(score) + .55 * absolute)), 1, 10).astype(int)
    changed = kept = 0
    for j, i in enumerate(ok):
        tid, _, f, cur, _ = rows[i]
        prev_auto = f.get("energy_auto")
        manual = cur and prev_auto is not None and int(cur) != int(prev_auto)      # the person changed it after we rated it
        f.update(feats[i]); f["energy_auto"] = int(final[j])
        f["parts"] = {k: int(round(1 + 9 * float(parts[k][j]))) for k in parts}
        if manual:
            kept += 1
            con.execute("update tracks set feat=? where id=?", (json.dumps(f), tid))
        else:
            con.execute("update tracks set feat=?, energy=case when coalesce(energy_user,0)=1 then energy else ? end where id=?", (json.dumps(f), int(final[j]), tid)); changed += 1
    con.commit()
    return dict(rated=changed, kept=kept, no_data=len(rows) - len(ok))
