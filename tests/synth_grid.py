"""Synthetic grid test set for SpinList 1.1.0 (rbxport parity, 18 Oct 2026). Every track is rendered from a known tempo map, so
the true beat times, bar starts and tempo are exact. Nothing is read from anyone's library; nothing is written to disk.

    from synth_grid import cases, render
    for case in cases(): x, truth = render(case)      # x: mono float32 at 22.05 kHz (SpinList's analysis rate)

truth = dict(beats=seconds of every beat (the kick's attack), down=index of every bar start in `beats`, bpm=the main tempo,
             variable=bool, kind=category, start0=bool (a beat sits at 0.000 s: the "kick at file start" cases))
Categories (what rbxport's analysis page claims, plus SpinList's own regressions):
  steady    4/4 house/techno, arrangement changes on bar starts, off-beat bass + open hats (half-beat traps), files that start mid-bar
  ramp      a linear or curved tempo ramp between two steady parts
  cut       an abrupt tempo change at a bar start or in the middle of a bar (DJ edit)
  shift     same tempo after a beatless breakdown, but the beats come back shifted (an edit)
  hold      a long beatless breakdown that comes back on the same grid (the grid must hold)
  start0    the file starts on a kick, cut by 0-15 ms (should anchor beat 1 at 0 ms); controls with a 30-45 ms cut or silence first
  dnb       drum & bass 170-176 BPM, two-step and broken patterns (must not come out at half tempo)
  offbeat   kicks soft in the intro, loud off-beat bass stabs (half-beat-shifted grid traps)
"""
import numpy as np

SR = 22050


# ------------------------------------------------------------------ instruments (rendered once per seed)
def _noise(rng, n):
    return rng.standard_normal(n).astype(np.float32)


def _band(x, lo, hi):
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / SR)
    X[(f < lo) | (f > hi)] = 0
    return np.fft.irfft(X, len(x)).astype(np.float32)


def kit(rng, kick_hz=50.0):
    t = np.arange(int(.32 * SR)) / SR
    f = kick_hz + 115 * np.exp(-t * 32)
    kick = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 8.5)
    kick[:int(.003 * SR)] += _band(_noise(rng, int(.003 * SR)), 1500, 8000) * .5        # click
    kick *= np.minimum(1, t / .0008)                                                        # attack starts exactly at sample 0
    tc = np.arange(int(.14 * SR)) / SR
    clap = _band(_noise(rng, len(tc)), 900, 5000) * np.exp(-tc * 28) * 1.6
    th = np.arange(int(.035 * SR)) / SR
    hat = _band(_noise(rng, len(th)), 7000, 10500) * np.exp(-th * 90) * 1.4
    to = np.arange(int(.16 * SR)) / SR
    ohat = _band(_noise(rng, len(to)), 6000, 10500) * np.exp(-to * 18) * 1.2
    return dict(kick=kick.astype(np.float32), clap=clap.astype(np.float32), hat=hat.astype(np.float32), ohat=ohat.astype(np.float32))


def _tone(freq, dur, kind="saw", decay=6.0):
    t = np.arange(int(dur * SR)) / SR
    if kind == "saw":
        y = sum(np.sin(2 * np.pi * freq * k * t) / k for k in range(1, 7))
    else:
        y = np.sin(2 * np.pi * freq * t)
    env = np.minimum(1, t / .004) * np.exp(-t * decay)
    return (y * env).astype(np.float32)


def _pad(freqs, dur):
    t = np.arange(int(dur * SR)) / SR
    y = sum(np.sin(2 * np.pi * f * t) + .3 * np.sin(2 * np.pi * 2 * f * t) for f in freqs)
    env = np.minimum(1, t / .6) * np.minimum(1, (dur - t) / .4)
    return (y * env * .12).astype(np.float32)


# ------------------------------------------------------------------ tempo maps
def steady_beats(bpm, nbeats, t0=0.0):
    return t0 + np.arange(nbeats) * 60.0 / bpm


def map_beats(parts, t0=0.0):
    """parts: list of (nbeats, bpm_from, bpm_to, curve) -> beat times. Within a part the period moves from 60/bpm_from to 60/bpm_to
    (linear, or curved with curve > 1)."""
    out, t = [], t0
    for n, b0, b1, curve in parts:
        for i in range(n):
            u = (i / max(n - 1, 1)) ** curve
            out.append(t)
            t += 60.0 / (b0 + (b1 - b0) * u)
    return np.array(out)


# ------------------------------------------------------------------ rendering
def _add(y, sig, at, gain=1.0):
    i = int(round(at * SR))
    if i >= len(y) or i + len(sig) <= 0:
        return
    a = max(0, -i)
    j = min(len(y), i + len(sig))
    y[max(i, 0):j] += sig[a:a + j - max(i, 0)] * gain


def _sub(beats, k, frac):
    """Time of beat k + frac (fraction of that beat's own interval)."""
    if k + 1 < len(beats):
        return beats[k] + frac * (beats[k + 1] - beats[k])
    return beats[k] + frac * (beats[k] - beats[k - 1])


def render(case):
    rng = np.random.default_rng(case["seed"])
    K = kit(rng, case.get("kick_hz", 50.0))
    beats = np.asarray(case["beats"], float)
    first_bar_beat = case.get("bar_phase", 0)        # index of the first bar start in `beats`
    sections = case["sections"]                       # list of (from_beat, to_beat, set of parts)
    lead = case.get("lead", 0.0)                      # seconds of audio before beats[0] (negative = file starts after beat 0, cut)
    dur = beats[-1] + 2.0
    y = np.zeros(int((dur + max(lead, 0)) * SR) + SR, np.float32)
    shift = max(lead, 0.0)
    root = case.get("root", 55.0)
    prog = [1.0, 1.189, 0.891, 1.335]
    for a, b, parts in sections:
        for k in range(max(a, 0), min(b, len(beats))):
            t = beats[k] + shift
            pos = (k - first_bar_beat) % 4
            bar = (k - first_bar_beat) // 4
            vel = 1.0 + rng.normal(0, .04)
            hum = rng.normal(0, .0006)
            if "kick" in parts:
                _add(y, K["kick"], t + hum, .95 * vel * (case.get("kick_gain", 1.0)))
            if "dnbkick" in parts and pos in (0,):
                _add(y, K["kick"], t + hum, .95 * vel)
            if "dnbkick" in parts and pos == 2:
                _add(y, K["kick"], _sub(beats, k, .5) + shift, .85 * vel)
            if "dnbsnare" in parts and pos in (1, 3):
                _add(y, K["clap"], t, .9 * vel)
            if "ghost" in parts and pos in (1, 3):
                _add(y, K["clap"], _sub(beats, k, .75) + shift, .25)
            if "clap" in parts and pos in (1, 3):
                _add(y, K["clap"], t, .55 * vel)
            if "hats" in parts:
                _add(y, K["hat"], t, .18); _add(y, K["hat"], _sub(beats, k, .25) + shift, .12)
                _add(y, K["hat"], _sub(beats, k, .5) + shift, .2); _add(y, K["hat"], _sub(beats, k, .75) + shift, .12)
            if "ohat" in parts:
                _add(y, K["ohat"], _sub(beats, k, .5) + shift, .38 * case.get("ohat_gain", 1.0))
            if "bass" in parts:                       # off-beat bass (house): the classic half-beat trap
                f = root * prog[bar % 4]
                per = _sub(beats, k, 1.0) - beats[k]
                _add(y, _tone(f, per * .45, "saw", 7), _sub(beats, k, .5) + shift, .42 * case.get("bass_gain", 1.0))
            if "rollbass" in parts:                   # 16th rolling bass (techno)
                f = root * prog[bar % 4]
                per = _sub(beats, k, 1.0) - beats[k]
                for q in (1, 2, 3):
                    _add(y, _tone(f, per * .2, "saw", 14), _sub(beats, k, q / 4) + shift, .3)
            if "reese" in parts and pos == 0:
                f = root * prog[bar % 4] * .5
                per = (_sub(beats, min(k + 3, len(beats) - 1), 1.0) - beats[k])
                _add(y, _tone(f, per, "saw", .6), t, .35)
            if "stab" in parts and pos == 0 and bar % 2 == 0:
                f = 220 * prog[bar % 4]
                _add(y, sum(_tone(f * m, .25, "saw", 9) for m in (1, 1.19, 1.5)) * .25, t, .5)
            if "pad" in parts and pos == 0 and bar % 2 == 0:
                per = _sub(beats, min(k + 7, len(beats) - 1), 1.0) - beats[k]
                _add(y, _pad([root * 4 * prog[bar % 4] * m for m in (1, 1.19, 1.5)], per), t, 1.0)
            if "riser" in parts and pos == 0:
                per = _sub(beats, min(k + 3, len(beats) - 1), 1.0) - beats[k]
                n = int(per * SR)
                _add(y, _band(_noise(rng, n), 2000, 9000) * np.linspace(0, .25, n, dtype=np.float32), t, 1.0)
    y += _noise(rng, len(y)) * 10 ** (-62 / 20)
    if lead < 0:                                     # the file starts after beats[0]: cut the front off
        y = y[int(round(-lead * SR)):]
        bt = beats + lead
    else:
        bt = beats + shift
    y /= max(1e-9, float(np.abs(y).max())) / 0.89
    keep = bt >= -1e-9
    if case.get("start0"):                           # a kick cut by < 20 ms at the file start: its beat belongs at exactly 0 ms
        keep = bt >= -0.020
        bt = np.maximum(bt, 0.0)
    down_all = np.arange(len(beats))[(np.arange(len(beats)) - first_bar_beat) % 4 == 0]
    idx_map = -np.ones(len(beats), int)
    idx_map[keep] = np.arange(keep.sum())
    down = [int(idx_map[i]) for i in down_all if keep[i]]
    # the beats a grid can be judged on: inside the file, and played (sections cover them)
    played = np.zeros(len(beats), bool)
    for a, b, parts in sections:
        if parts & {"kick", "dnbkick", "clap", "hats", "bass", "rollbass", "dnbsnare"}:
            played[max(a, 0):min(b, len(beats))] = True
    truth = dict(beats=bt[keep], down=down, played=played[keep], bpm=case["bpm"], variable=case.get("variable", False), kind=case["kind"],
                 start0=case.get("start0", None), name=case["name"])
    return y.astype(np.float32), truth


# ------------------------------------------------------------------ the set
def _house_sections(nb, rng, intro_bars=16, brk=(64, 96), kick_in_intro=True):
    """A typical club arrangement in beats (bars x 4): intro (kick + hats), groove (+ bass + clap), breakdown (pad, riser),
    drop (everything + stabs), outro (kick + hats)."""
    i = intro_bars * 4
    a, b = brk[0] * 4 // 4 * 4, brk[1] * 4 // 4 * 4
    a, b = min(a, nb - 64), min(b, nb - 32)
    intro = {"kick", "hats"} if kick_in_intro else {"hats"}
    return [(0, i, intro), (i, a, {"kick", "hats", "ohat", "bass", "clap"}), (a, b - 16, {"pad"}), (b - 16, b, {"pad", "riser", "hats"}),
            (b, nb - 32, {"kick", "hats", "ohat", "bass", "clap", "stab"}), (nb - 32, nb, {"kick", "hats"})]


def cases(n_steady=12):
    out = []
    rng = np.random.default_rng(2026)
    # steady (regression guard): includes files that start part-way through a bar
    for i in range(n_steady):
        bpm = float(rng.choice([118, 120, 122, 123, 124, 125, 126, 127, 128, 130, 132, 124.5]))
        nb = 4 * int(rng.integers(72, 96))
        phase = int(rng.choice([0, 0, 1, 2, 3]))                  # the file starts on beat 1, 2, 3 or 4 of a bar
        t0 = float(rng.uniform(0.05, 0.6))
        beats = steady_beats(bpm, nb, t0)
        sec = _house_sections(nb, rng, intro_bars=int(rng.choice([8, 16])), brk=(int(rng.integers(36, 48)), int(rng.integers(52, 60))))
        sec = [(a + phase, b + phase, p) if a else (0, b + phase, p) for a, b, p in sec]
        out.append(dict(name=f"steady_{i:02d}_{bpm:g}", kind="steady", seed=100 + i, bpm=bpm, beats=beats, bar_phase=phase,
                        sections=sec, root=float(rng.choice([49.0, 55.0, 61.7, 43.6])), ohat_gain=float(rng.uniform(.6, 1.6)),
                        bass_gain=float(rng.uniform(.7, 1.5))))
    # ramps
    for i, (b0, b1, curve) in enumerate([(120, 128, 1.0), (126, 132, 2.0), (128, 120, 1.0), (122, 140, 1.0), (124, 127, .5), (90, 120, 1.0)]):
        nb_a, nb_r, nb_b = 64 + 16 * (i % 2), 32 + 16 * (i % 3), 128
        beats = map_beats([(nb_a, b0, b0, 1), (nb_r, b0, b1, curve), (nb_b, b1, b1, 1)], t0=0.2)
        nb = len(beats)
        sec = [(0, 32, {"kick", "hats"}), (32, nb - 32, {"kick", "hats", "ohat", "bass", "clap"}), (nb - 32, nb, {"kick", "hats"})]
        out.append(dict(name=f"ramp_{i}_{b0}-{b1}", kind="ramp", seed=200 + i, bpm=float(b1), beats=beats, sections=sec, variable=True))
    # abrupt cuts: at a bar start, and mid-bar (beat 3)
    for i, (b0, b1, mid) in enumerate([(124, 128, 0), (128, 122, 0), (125, 130, 2), (120, 126, 2), (132, 126, 1), (126, 126.5, 0)]):
        nb_a = 96 + mid
        beats = map_beats([(nb_a, b0, b0, 1), (128, b1, b1, 1)], t0=0.15)
        nb = len(beats)
        o = nb - 32 - nb % 4                                     # sections change on bar starts
        sec = [(0, 32, {"kick", "hats"}), (32, o, {"kick", "hats", "ohat", "bass", "clap"}), (o, nb, {"kick", "hats"})]
        out.append(dict(name=f"cut_{i}_{b0}-{b1}{'_midbar' if mid else ''}", kind="cut", seed=300 + i, bpm=float(b1), beats=beats,
                        sections=sec, variable=True))
    # same tempo, beats come back shifted after a beatless breakdown (an edit splice)
    for i, (bpm, frac) in enumerate([(124, .37), (128, .5), (126, .21), (122, .63)]):
        p = 60.0 / bpm
        a = steady_beats(bpm, 96, 0.3)
        brk = a[-1] + p + np.arange(32) * p                     # 32 beats (8 bars) of beatless breakdown at the old timing
        b = brk[-1] + p + frac * p + np.arange(128) * p         # then the beats come back shifted by `frac` of a beat (an edit)
        beats = np.concatenate([a, brk, b])
        nb = len(beats)
        sec = [(0, 16, {"kick", "hats"}), (16, 96, {"kick", "hats", "ohat", "bass", "clap"}), (96, 128, {"pad"}),
               (128, nb - 32, {"kick", "hats", "ohat", "bass", "clap", "stab"}), (nb - 32, nb, {"kick", "hats"})]
        out.append(dict(name=f"shift_{i}_{bpm}_{frac}", kind="shift", seed=400 + i, bpm=float(bpm), beats=beats, sections=sec, variable=True))
    # beatless breakdown that comes back on the same grid: the grid must hold (no cut, no wobble)
    for i, bpm in enumerate([124, 127, 130, 122]):
        nb = 4 * 88
        beats = steady_beats(bpm, nb, 0.1 + .05 * i)
        sec = [(0, 32, {"kick", "hats"}), (32, 160, {"kick", "hats", "ohat", "bass", "clap"}), (160, 224, {"pad"} if i % 2 else {"pad", "riser"}),
               (224, nb - 32, {"kick", "hats", "ohat", "bass", "clap", "stab"}), (nb - 32, nb, {"kick", "hats"})]
        out.append(dict(name=f"hold_{i}_{bpm}", kind="hold", seed=500 + i, bpm=float(bpm), beats=beats, sections=sec))
    # kick at the file start, cut by 0-15 ms (anchor at 0), and controls (30-45 ms cut, silence first)
    for i, (cut_ms, bpm) in enumerate([(0, 124), (4, 126), (8, 128), (12, 125), (15, 122), (30, 124), (45, 127), (-300, 126)]):
        nb = 4 * 80
        beats = steady_beats(bpm, nb, 0.0)
        sec = _house_sections(nb, rng)
        lead = -cut_ms / 1000.0                     # cut_ms < 0: that much silence before the first kick
        out.append(dict(name=f"start0_{i}_cut{cut_ms}ms", kind="start0", seed=600 + i, bpm=float(bpm), beats=beats, sections=sec,
                        lead=lead, start0=(0 <= cut_ms < 20)))
    # drum & bass
    for i, bpm in enumerate([170, 172, 174, 174, 175, 176]):
        nb = 4 * 96
        beats = steady_beats(bpm, nb, 0.12)
        main = {"dnbkick", "dnbsnare", "hats", "reese"} | ({"ghost"} if i % 2 else set())
        sec = [(0, 64, {"dnbkick", "dnbsnare", "hats"}), (64, 192, main), (192, 256, {"pad"}), (256, nb, main)]
        out.append(dict(name=f"dnb_{i}_{bpm}", kind="dnb", seed=700 + i, bpm=float(bpm), beats=beats, sections=sec, root=43.6))
    # off-beat traps: soft kicks in the intro under loud off-beat bass and open hats
    for i, bpm in enumerate([122, 124, 126, 128]):
        nb = 4 * 88
        beats = steady_beats(bpm, nb, 0.25)
        sec = [(0, 64, {"kick", "bass", "ohat"}), (64, 160, {"kick", "hats", "ohat", "bass", "clap"}), (160, 192, {"pad", "ohat"}),
               (192, nb, {"kick", "hats", "ohat", "bass", "clap", "stab"})]
        out.append(dict(name=f"offbeat_{i}_{bpm}", kind="offbeat", seed=800 + i, bpm=float(bpm), beats=beats, sections=sec,
                        kick_gain=.45, bass_gain=2.2, ohat_gain=2.0))
    return out


if __name__ == "__main__":
    import sys
    cs = cases()
    print(len(cs), "cases")
    for c in cs[: int(sys.argv[1]) if len(sys.argv) > 1 else 3]:
        x, tr = render(c)
        print(c["name"], f"{len(x) / SR:.1f}s", len(tr["beats"]), "beats", len(tr["down"]), "bars", "variable" if tr["variable"] else "")
