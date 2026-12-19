"""Synthetic benchmark for automatic cues: tracks with a known structure (intro / groove / breakdown / build / drop / outro),
random tempo, start offset and phrase offsets. Measures how far each cue lands from the true section start."""
import os, pathlib, struct, sys, tempfile, random
import numpy as np
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from cratedeck import analyze, autocue, anlz

SR = 22050

def wav(path, x):
    x = np.clip(x, -1, 1); d = (x * 32767).astype("<i2").tobytes()
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 36 + len(d)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, SR, SR * 2, 2, 16) + b"data" + struct.pack("<I", len(d)) + d)

def make(bpm, offset_s, struct_bars, seed):
    rng = np.random.default_rng(seed); beat = 60.0 / bpm; bar = beat * 4
    total_bars = sum(n for _, n in struct_bars)
    x = np.zeros(int((offset_s + total_bars * bar + 2) * SR), np.float32)
    def kick(t, g=1.0):
        i = int(t * SR); n = int(.18 * SR); tt = np.arange(n) / SR
        k = np.sin(2 * np.pi * (45 + 90 * np.exp(-tt * 30)) * tt) * np.exp(-tt * 14) * g
        x[i:i + n] += k[:max(0, len(x) - i)][:n]
    def hat(t, g=.12):
        i = int(t * SR); n = int(.05 * SR); h = rng.standard_normal(n) * np.exp(-np.arange(n) / SR * 90) * g
        x[i:i + n] += np.diff(np.concatenate([[0], h]))[:max(0, len(x) - i)][:n]
    def bassline(t0, t1, g=.35):
        i0, i1 = int(t0 * SR), int(t1 * SR); tt = np.arange(i1 - i0) / SR
        x[i0:i1] += g * np.sin(2 * np.pi * 55 * tt) * (.6 + .4 * np.sin(2 * np.pi * (bpm / 60 * 2) * tt) ** 2)
    def pad(t0, t1, g=.18):
        i0, i1 = int(t0 * SR), int(t1 * SR); tt = np.arange(i1 - i0) / SR
        for f in (220, 277, 330, 440):
            x[i0:i1] += g / 4 * np.sin(2 * np.pi * f * tt)
    def roll(t0, t1):
        i0, i1 = int(t0 * SR), int(t1 * SR); n = i1 - i0
        ramp = np.linspace(.02, .45, n); x[i0:i1] += rng.standard_normal(n).astype(np.float32) * ramp * .5
    truth = {}; t = offset_s
    for kind, n in struct_bars:
        truth.setdefault(kind, t)
        for b in range(n):
            for k in range(4):
                tb = t + (b * 4 + k) * beat
                if kind in ("groove", "drop"):
                    kick(tb, 1.0); hat(tb + beat / 2); 
                elif kind == "intro":
                    hat(tb, .10); hat(tb + beat / 2, .08)
                elif kind == "outro":
                    kick(tb, .7 if b < n // 2 else .35); hat(tb + beat / 2, .09)
        if kind in ("groove", "drop"): bassline(t, t + n * bar, .35 if kind == "groove" else .5)
        if kind == "breakdown": pad(t, t + n * bar)
        if kind == "build": roll(t, t + n * bar); pad(t, t + n * bar, .15)
        t += n * bar
    return x, truth

def run(n_tracks=12):
    rng = random.Random(7); errs = []; detail = []
    tmp = pathlib.Path(tempfile.mkdtemp())
    for k in range(n_tracks):
        bpm = rng.choice([120, 124, 126, 128, 130, 132]); off = rng.uniform(0.05, 0.9)
        st = [("intro", rng.choice([16, 32])), ("groove", rng.choice([16, 32])), ("breakdown", rng.choice([16, 32])),
              ("build", 8), ("drop", rng.choice([32, 48])), ("outro", rng.choice([16, 32]))]
        x, truth = make(bpm, off, st, k)
        p = tmp / f"s{k}.wav"; wav(p, x)
        res = analyze.analyze(str(p)); plan = autocue.plan_from_analysis(res)
        if not plan:
            detail.append((k, bpm, "NO PLAN")); continue
        found = {c["comment"].replace(autocue.PREFIX, ""): c["start_ms"] / 1000 for c in plan["cues"] if c["kind"] == "hot"}
        want = {"Groove": truth["groove"], "Breakdown": truth["breakdown"], "Build": truth["build"], "Drop": truth["drop"], "Outro": truth["outro"]}
        row = []
        for name, t in want.items():
            if name in found:
                e = (found[name] - t) * 1000; errs.append(abs(e)); row.append(f"{name} {e:+.0f}ms")
            else:
                row.append(f"{name} MISSING"); errs.append(float("inf"))
        beat_ms = 60000 / bpm
        detail.append((k, bpm, f"grid {res['bpm']}", " ".join(row)))
    return errs, detail

if __name__ == "__main__":
    errs, detail = run(int(sys.argv[1]) if len(sys.argv) > 1 else 12)
    for d in detail: print(*d)
    fin = [e for e in errs if e != float("inf")]
    print(f"cues expected {len(errs)}, found {len(fin)}; median error {np.median(fin):.0f} ms, mean {np.mean(fin):.0f} ms, max {max(fin):.0f} ms; within 25 ms: {sum(e <= 25 for e in fin)}/{len(errs)}; within one beat (~470 ms): {sum(e <= 470 for e in fin)}/{len(errs)}")
