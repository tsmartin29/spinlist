"""Before/after grid measurement on the synthetic set (synth_grid.py). One track at a time, one process (memory rules).

    taskpolicy -b ../../.venv/bin/python -I grid_eval.py before|after [--only kind[,kind]] [--json out.json]

before = SpinList 1.0.9's constant-tempo grid (analyze_x(..., tempo_map=False)); after = with cratedeck/tempomap.py.
Per track:
  hit10 / hit25   share of the played true beats with a grid beat within 10 / 25 ms
  extra           share of grid beats inside the played part with no true beat within 25 ms (half-beat, double-time, wrong tempo)
  full            hit25 >= 98 % and extra <= 2 %   (the whole grid is right)
  down            share of matched true bar starts that the grid calls beat 1 (>= 90 % = right "1")
  start           start0 cases: a beat at 0 ms that is beat 1 when the kick was cut by < 20 ms, and no beat before the first real kick otherwise
"""
import argparse
import json
import pathlib
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import numpy as np

import synth_grid as S
from cratedeck import analyze as A


def score(res, tr):
    P = np.asarray(res["beats_ms"], float) / 1000.0
    T = tr["beats"]
    played = tr["played"]
    if len(P) == 0:
        return dict(hit10=0, hit25=0, extra=1, full=False, down=0, start=None)
    j = np.clip(np.searchsorted(P, T), 1, len(P) - 1)
    near = np.where(np.abs(P[j - 1] - T) < np.abs(P[j] - T), j - 1, j)
    err = np.abs(P[near] - T)
    judged = played
    hit10 = float((err[judged] <= .010).mean())
    hit25 = float((err[judged] <= .025).mean())
    lo, hi = T[judged].min() - .1, T[judged].max() + .1
    inP = P[(P >= lo) & (P <= hi)]
    if len(inP):
        k = np.clip(np.searchsorted(T, inP), 1, len(T) - 1)
        e2 = np.minimum(np.abs(T[k - 1] - inP), np.abs(T[k] - inP))
        extra = float((e2 > .025).mean())
    else:
        extra = 1.0
    bp = res["downbeat_phase"]
    downs = [i for i in tr["down"] if judged[i] and err[i] <= .025]
    down = float(np.mean([((near[i] - bp) % 4) == 0 for i in downs])) if downs else 0.0
    start = None
    if tr["kind"] == "start0":
        if tr["start0"]:
            start = bool(P[0] <= .001 and (0 - bp) % 4 == 0)
        else:
            start = bool(P[0] >= T[0] - .025)
    return dict(hit10=round(hit10, 4), hit25=round(hit25, 4), extra=round(extra, 4), full=bool(hit25 >= .98 and extra <= .02),
                down=round(down, 3), start=start, bpm=res["bpm"], nbeats=len(P), variable=res.get("beat_bpms") is not None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["before", "after"])
    ap.add_argument("--only", default="")
    ap.add_argument("--name", default="")
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    kinds = set(a.only.split(",")) if a.only else None
    rows = []
    for c in S.cases():
        if kinds and c["kind"] not in kinds or a.name and a.name not in c["name"]:
            continue
        x, tr = S.render(c)
        t = time.time()
        res = A.analyze_x(x, tempo_map=(a.mode == "after"), key=False, full=False)
        s = score(res, tr)
        s.update(name=c["name"], kind=c["kind"], true_bpm=c["bpm"], secs=round(time.time() - t, 2))
        rows.append(s)
        print(f"{s['name']:28s} bpm {s['bpm']:7.2f} (true {c['bpm']:6.1f})  hit10 {s['hit10']:.3f} hit25 {s['hit25']:.3f} extra {s['extra']:.3f} "
              f"full {'Y' if s['full'] else '-'} down {s['down']:.2f} {'' if s['start'] is None else 'start ' + ('Y' if s['start'] else '-')} "
              f"{'VAR' if s['variable'] else ''} {s['secs']}s", flush=True)
        del x
    print()
    print(f"{'kind':8s} {'n':>3s} {'hit10':>6s} {'hit25':>6s} {'full':>5s} {'down':>5s} {'start':>5s}")
    for k in sorted({r["kind"] for r in rows}) + ["ALL"]:
        R = [r for r in rows if k == "ALL" or r["kind"] == k]
        st = [r["start"] for r in R if r["start"] is not None]
        print(f"{k:8s} {len(R):3d} {np.mean([r['hit10'] for r in R]) * 100:6.1f} {np.mean([r['hit25'] for r in R]) * 100:6.1f} "
              f"{sum(r['full'] for r in R):2d}/{len(R):<2d} {sum(r['down'] >= .9 for r in R):2d}/{len(R):<2d} "
              f"{(str(sum(st)) + '/' + str(len(st))) if st else '':>5s}")
    if a.json:
        pathlib.Path(a.json).write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
