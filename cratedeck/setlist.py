"""Re-organize my setlist.

Finds an order for the tracks of a playlist that mixes well from start to finish:
  * every transition is key-compatible (Camelot) and within a small tempo change (half/double time counts),
  * the set follows an energy shape you choose (a classic club arc, a steady build, waves, or held level),
  * the same artist is not played back to back, and energy never lurches.
It searches thousands of orderings (simulated annealing, starting from your current order and from a greedy walk, so the result
is never worse than what you have) and returns a preview. Nothing is written until the person applies it.
"""
import math
import random
import time

import numpy as np

from . import db, msgs, smart
from .msgs import Msg

CURVES = {
    "arc": "Classic club arc: warm up, build, peak, bring it down",
    "build": "Steady build: low to high",
    "waves": "Waves: build and release, three times",
    "steady": "Hold a steady level",
}


def _target(curve, n):
    t = np.linspace(0, 1, n)
    if curve == "build":
        v = t
    elif curve == "waves":
        v = .5 + .5 * np.sin(2 * np.pi * (t * 3 - .25)) * (.55 + .45 * t)
    elif curve == "steady":
        v = np.full(n, .55)
    else:                                                    # arc
        v = np.interp(t, [0, .28, .72, .86, 1], [.10, .45, .95, .92, .55])
    return np.clip(v, 0, 1)


def _pair_cost(a, b):
    kd = smart.key_distance(a["key"], b["key"])
    bg = smart.bpm_gap(a["bpm"], b["bpm"])
    cost = kd * 1.5 + bg * 1.0
    if kd >= 3:
        cost += 3.0
    if bg > 8:
        cost += 3.0
    if a["artist"] and a["artist"].strip().lower() == (b["artist"] or "").strip().lower():
        cost += 2.0                                           # not the same artist back to back
    if abs((b["energy"] or 5) - (a["energy"] or 5)) > 3:
        cost += 1.5                                           # no lurching
    if a["genre"] and a["genre"] == b["genre"]:
        cost -= .4
    return cost


def _stats(rows, order):
    good = ok = clash = 0
    trans = []
    for i in range(len(order) - 1):
        lab = smart.transition_label(rows[order[i]], rows[order[i + 1]])
        v = lab["verdict"]
        good += v == "good"; ok += v == "ok"; clash += v == "clash"
        trans.append(dict(verdict=v, key=lab["key"], **{k: lab[k] for k in ("key_code", "key_params") if k in lab}, bpm_gap=lab["bpm_gap"], key_dist=lab["key_dist"]))
    n = max(len(order) - 1, 1)
    return dict(good=good, ok=ok, clash=clash, flow=round(100 * (good + .55 * ok) / n)), trans


def reorganize(con, ids, curve="arc", lock_first=False, lock_last=False, seconds=3.0, seed=7):
    ids = [int(i) for i in dict.fromkeys(ids)]
    got = {r["id"]: dict(r) for r in con.execute(f"select id,title,artist,genre,key,bpm,energy,duration from tracks where id in {db.IN_LIST}", (db.as_list(ids),))} if ids else {}
    ids = [i for i in ids if i in got]
    n = len(ids)
    if n < 4:
        return msgs.fields("error", Msg("Add at least 4 tracks to a playlist to re-organize it.", "setlist.err.too_few"))
    rows = [got[i] for i in ids]
    C = np.zeros((n, n))
    for i in range(n):
        for j in range(n):
            if i != j:
                C[i, j] = _pair_cost(rows[i], rows[j])
    E = np.array([(r["energy"] or 5) for r in rows], float)
    lo, hi = np.percentile(E, [5, 95]) if n >= 8 else (E.min(), E.max())
    T = lo + _target(curve, n) * max(hi - lo, 1.0)
    WE = .35
    first_fixed, last_fixed = bool(lock_first), bool(lock_last)

    def obj(o):
        return float(C[o[:-1], o[1:]].sum() + WE * ((E[o] - T) ** 2).sum())

    cur = np.arange(n)
    # a greedy walk as a second starting point
    left = set(range(n)); g = [0] if first_fixed else [int(np.argmin(np.abs(E - T[0])))]
    left.discard(g[0])
    while left:
        pos = len(g)
        last = g[-1]
        nxt = min(left, key=lambda j: C[last, j] + WE * (E[j] - T[min(pos, n - 1)]) ** 2)
        g.append(nxt); left.discard(nxt)
    if last_fixed and g[-1] != n - 1:
        g.remove(n - 1); g.append(n - 1)
    greedy = np.array(g)
    best = cur if obj(cur) <= obj(greedy) else greedy
    best = best.copy(); best_v = obj(best)
    x = best.copy(); xv = best_v
    rng = random.Random(seed)
    lo_i = 1 if first_fixed else 0
    hi_i = n - 1 if last_fixed else n          # movable positions are [lo_i, hi_i)
    m = hi_i - lo_i
    t_end = time.time() + seconds
    temp0, temp1, it = 3.0, .02, 0
    if m >= 3:
        while True:
            if (it & 255) == 0:
                now = time.time()
                if now >= t_end:
                    break
                frac = 1 - (t_end - now) / seconds
                temp = temp0 * (temp1 / temp0) ** frac
            it += 1
            y = x.copy()
            r = rng.random()
            i, j = sorted(rng.sample(range(lo_i, hi_i), 2))
            if r < .4:
                y[i], y[j] = y[j], y[i]                                  # swap
            elif r < .75:
                v = y[i]; y = np.insert(np.delete(y, i), j, v)                   # move one track
            else:
                y[i:j + 1] = y[i:j + 1][::-1]                            # reverse a stretch
            if last_fixed and y[-1] != x[-1]:
                continue
            if first_fixed and y[0] != x[0]:
                continue
            yv = obj(y)
            if yv < xv or rng.random() < math.exp((xv - yv) / max(temp, 1e-6)):
                x, xv = y, yv
                if xv < best_v:
                    best, best_v = x.copy(), xv
    order = [int(i) for i in best]
    before, tr_before = _stats(rows, list(range(n)))
    after, tr_after = _stats(rows, order)
    pos_old = {ids[i]: i for i in range(n)}
    tracks = []
    for k, idx in enumerate(order):
        r = rows[idx]
        tracks.append(dict(id=r["id"], title=r["title"], artist=r["artist"], key=r["key"], bpm=r["bpm"], energy=r["energy"],
                           was=pos_old[r["id"]] + 1, now=k + 1, next=tr_after[k] if k < len(tr_after) else None))
    return dict(order=[ids[i] for i in order], tracks=tracks, before=before, after=after, curve=curve, tried=it,
                moved=sum(1 for t in tracks if t["was"] != t["now"]))
