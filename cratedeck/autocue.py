"""Automatic cue points.

Reads the music itself (bass / mid / high energy for every beat), finds where the bass enters and leaves and where the energy
builds, aligns those moments to the track's real phrase grid (8-bar phrases), and places labelled cues exactly on downbeats:

  A Start   B Groove   C Breakdown   D Build   E Drop   F Peak (or 2nd breakdown)   G Outro   H End

plus a memory cue at every section boundary. Cues only land where the track really has that section, so a track with no
breakdown simply gets no Breakdown or Build cue. Hot cues you set yourself are never touched.
"""
import numpy as np

from . import analyze, anlz
from .msgs import Msg

NAMES = {1: "Start", 2: "Groove", 3: "Breakdown", 4: "Build", 5: "Drop", 6: "Peak", 7: "Outro", 8: "End"}
COLORS = {1: 0x2ECC71, 2: 0x2F7BFF, 3: 0xA06BFF, 4: 0xFF9F43, 5: 0xFF3B3B, 6: 0xFF6FB5, 7: 0xFFD93D, 8: 0xB0B0B8}
PREFIX = "Auto · "
RATE = 150          # waveform entries per second
# Tuned on the development split of a real library against Rekordbox's analysis (work/autocue_next/eval.py):
FIRST_BEAT_VOTE = .7     # estimate_downbeat: weight of "the music starts on beat 1" against the section-change votes (which sum to 1)
PHRASE_SWITCH = 1.5      # another 8-bar phrase offset must explain the track's changes 1.5x better than counting from the first bar
GROOVE_AFTER_INTRO = 64  # bass from the first bar: the Groove cue goes on the next step up within this many bars
OUTRO_TAIL = 8           # bass never leaves: the Outro cue goes this many bars before the end (Rekordbox's outro phrase is 8 bars)...
OUTRO_SNAP = 4           # ...on the 4-bar grid...
OUTRO_LEVEL = 1.0        # ...when the tail is quieter than the loudest groove
LEAD_IN_TOLERANCE = .025 # a bar that starts up to 25 ms before 0:00 still gets its cue at 0:00 (the grid check's own tolerance)


def _per_beat(a, beats, rate=RATE):
    idx = np.clip((beats * rate).astype(int), 0, len(a))
    step = float(np.median(np.diff(beats))) if len(beats) > 1 else .47
    end = np.append(idx[1:], min(len(a), int((beats[-1] + step) * rate)))
    cs = np.concatenate([[0.0], np.cumsum(a)])
    lo, hi = np.clip(idx, 0, len(a)), np.clip(end, 0, len(a))
    return (cs[hi] - cs[lo]) / np.maximum(hi - lo, 1)


def _norm(a):
    pos = a[a > 0]
    ref = np.percentile(pos, 90) if len(pos) else 1.0
    return np.clip(a / max(ref, 1e-9), 0, 1.5)


def _two_means(v):
    lo, hi = float(v.min()), float(v.max())
    for _ in range(12):
        thr = (lo + hi) / 2
        a, b = v[v <= thr], v[v > thr]
        if not len(a) or not len(b):
            break
        lo, hi = float(a.mean()), float(b.mean())
    return (lo + hi) / 2, hi - lo


def _clean_runs(state, min_len=2):
    """Remove on/off flips shorter than min_len bars."""
    s = state.copy(); n = len(s); i = 0
    while i < n:
        j = i
        while j < n and s[j] == s[i]:
            j += 1
        if j - i < min_len and i > 0 and j < n:
            s[i:j] = s[i - 1]
        i = j
    return s


def _downbeat_votes(P, L, w=4):
    """Per beat position (mod 4): how much the music changes there (bass entering, energy stepping). None when too short."""
    F = .6 * L + .4 * P
    if len(F) < 2 * w + 8:
        return None
    cs = np.concatenate([[0.0], np.cumsum(F)])
    step = np.zeros(len(F))
    i = np.arange(w, len(F) - w)
    step[i] = np.abs((cs[i + w] - cs[i]) / w - (cs[i] - cs[i - w]) / w)
    votes = np.zeros(4)
    for k in range(w, len(F) - w):
        if step[k] > .25 and step[k] >= step[max(0, k - 3):k + 4].max():
            votes[k % 4] += step[k]
    return votes


def estimate_downbeat(P, L):
    """Beat 1 from the audio alone (per-beat peak and bass levels): club tracks start on a downbeat and change section on
    downbeats, so the first audible beat gets a strong vote and every big change adds its weight to its beat position."""
    first = next((i for i, v in enumerate(P) if v > .05), 0) % 4
    votes = _downbeat_votes(P, L)
    score = np.zeros(4) if votes is None or votes.sum() <= 0 else votes / votes.sum()
    score[first] += FIRST_BEAT_VOTE
    return int(np.argmax(score))


def _find_downbeat(P, L, first_downbeat):
    """Which beat of the grid is really beat 1? Sections change on downbeats, so the beat position (mod 4) where the music
    changes most (bass enters, energy steps) is the downbeat. Falls back to the grid's own answer when the vote is unclear."""
    given = int(first_downbeat) % 4
    votes = _downbeat_votes(P, L)
    if votes is None:
        return given
    order = np.argsort(votes)[::-1]
    if votes[order[0]] > 1.0 and votes[order[0]] >= 1.4 * votes[order[1]]:
        return int(order[0])
    return given


def plan_core(beats_ms, first_downbeat, bands, rate=RATE):
    """beats_ms: beat times; first_downbeat: index of the first beat-1 in that list; bands: (peak, low, mid, high) arrays at `rate` per second.
    Returns dict(cues=[...], info=...) or None when the track has no usable structure."""
    beats = np.asarray(beats_ms, float) / 1000.0
    if len(beats) < 40 or beats[-1] > 14 * 60:             # too short, or a long mix/recording (many tracks, not one structure)
        return None
    peak, low, mid, high = [np.asarray(b, float) for b in bands]
    P, L, M, H = [_norm(_per_beat(a, beats, rate)) for a in (peak, low, mid, high)]
    d0 = int(first_downbeat) % 4             # the grid's own beat 1: what the CDJ's beat counter shows (see estimate_downbeat for new grids)
    if d0 > 0:
        # The grid starts part-way through a bar (Rekordbox often starts its grid one beat after the music does). Count that
        # partial bar as bar 0 so the Start cue and the 8-bar phrase grid line up with the music, not one bar late.
        step = float(np.median(np.diff(beats)))
        beats = np.concatenate([beats[0] - step * np.arange(4 - d0, 0, -1), beats])
        P, L, M, H = [_norm(_per_beat(a, beats, rate)) for a in (peak, low, mid, high)]
        d0 = 0
    return plan_beats(beats, d0, P, L, M, H)


def plan_beats(beats, d0, P, L, M, H):
    """The planning step on per-beat band levels (each scaled 0..1.5). beats: seconds; d0: index of the first downbeat."""
    nb = (len(beats) - d0) // 4
    if nb < 16:
        return None
    bar = lambda a: a[d0:d0 + 4 * nb].reshape(nb, 4).mean(1)
    Pb, Lb, Mb, Hb = bar(P), bar(L), bar(M), bar(H)
    E = .5 * Pb + .3 * Hb + .2 * Mb
    audible = Pb > .012
    starts = [i for i in range(nb - 2) if audible[i] and audible[i + 1] and audible[i + 2]]
    if not starts:
        return None
    start_bar = starts[0]
    end_bar = max(i for i in range(nb) if audible[i])
    if end_bar - start_bar < 24:
        return None
    seg = slice(start_bar, end_bar + 1)
    thr, sep = _two_means(Lb[seg])
    bass = (Lb > thr) & audible if sep >= .28 else audible.copy()      # no real bass contrast: treat the track as one groove
    bass = _clean_runs(bass.astype(int), 2).astype(bool)
    F = Lb + .5 * E
    # --- phrase grid: the offset (in bars, mod 8) where 8-bar phrases change the most
    scores = []
    for g in range(8):
        sc = 0.0
        for b in range(start_bar + ((g - start_bar) % 8), end_bar - 7, 8):
            if b - 8 < start_bar or b + 8 > end_bar + 1:
                continue
            sc += abs(F[b:b + 8].mean() - F[b - 8:b].mean()) + 2.0 * abs(int(bass[b]) - int(bass[b - 1]))
        scores.append(sc)
    # Club tracks are built in 8-bar phrases counted from the first bar, so that offset wins unless another one explains the
    # track's changes clearly better.
    anchor = start_bar % 8
    other = max((g for g in range(8) if g != anchor), key=lambda g: scores[g])
    grid = other if scores[other] > PHRASE_SWITCH * max(scores[anchor], 1e-9) else anchor

    def snap(b):
        near8 = min(range(max(0, b - 3), min(nb, b + 4)), key=lambda x: (abs(x - b), x) if (x - grid) % 8 == 0 else (99, x), default=b)
        if (near8 - grid) % 8 == 0 and abs(near8 - b) <= 2:
            return near8
        near4 = min(range(max(0, b - 2), min(nb, b + 3)), key=lambda x: abs(x - b) if (x - grid) % 4 == 0 else 99, default=b)
        return near4 if (near4 - grid) % 4 == 0 and abs(near4 - b) <= 1 else b

    # --- section boundaries: bass entering / leaving, and big energy steps
    cand = {}
    for b in range(start_bar + 2, end_bar - 1):
        if bass[b] != bass[b - 1] and len(set(bass[max(start_bar, b - 2):b])) == 1 and len(set(bass[b:b + 2])) == 1:
            cand[b] = 1.0 + abs(Lb[b:b + 4].mean() - Lb[max(start_bar, b - 4):b].mean())
        elif b - 4 >= start_bar and b + 4 <= end_bar + 1:
            step = abs(E[b:b + 4].mean() - E[b - 4:b].mean())
            if step > .3:
                cand[b] = step
    snapped = {}
    for b, s in cand.items():
        t = snap(b)
        if t <= start_bar + 3 or t >= end_bar - 3:
            continue
        snapped[t] = max(snapped.get(t, 0), s)
    bounds = []
    for b in sorted(snapped):                                         # merge boundaries closer than 8 bars, keep the stronger
        if bounds and b - bounds[-1] < 8:
            if snapped[b] > snapped[bounds[-1]]:
                bounds[-1] = b
        else:
            bounds.append(b)
    edges = [start_bar] + bounds + [end_bar + 1]
    secs = []
    for a, b in zip(edges[:-1], edges[1:]):
        frac = float(bass[a:b].mean())
        e = E[a:b]
        slope = float(np.polyfit(np.arange(len(e)), e, 1)[0]) * len(e) if len(e) > 3 else 0.0
        secs.append(dict(a=a, b=b, bass=frac, e=float(e.mean()), slope=slope, n=b - a))
    # --- label
    seen_bass = broke = False
    last_bass = max((i for i, s in enumerate(secs) if s["bass"] >= .6), default=-1)
    for i, s in enumerate(secs):
        if s["bass"] >= .6:
            s["kind"] = "drop" if broke else "groove"; seen_bass = True
        elif not seen_bass:
            s["kind"] = "intro"
        elif i > last_bass:
            s["kind"] = "outro"
        elif s["slope"] > .05 and s["n"] <= 16 and i + 1 < len(secs) and secs[i + 1]["bass"] >= .6:
            s["kind"] = "build"                                          # rising energy straight into a bass entry
        else:
            s["kind"] = "breakdown"; broke = True
    # builds: the rise into a bass entry
    builds = [s["a"] for s in secs if s["kind"] == "build"]
    for i, s in enumerate(secs[:-1]):
        nxt = secs[i + 1]
        if s["kind"] in ("breakdown", "intro") and nxt["kind"] in ("drop", "groove") and s["n"] >= 8 and not (i > 0 and secs[i - 1]["kind"] == "build"):
            blen = 8 if s["n"] >= 16 else 4
            a = s["b"] - blen
            if E[s["b"] - 2:s["b"]].mean() > E[a:a + 2].mean() * 1.08 or s["slope"] > 0:
                builds.append(a)
    # outro when the music thins out but the bass never leaves
    outro_bar = next((s["a"] for s in secs if s["kind"] == "outro"), None)
    if outro_bar is None and secs:
        peak_e = max(s["e"] for s in secs if s["bass"] >= .6) if any(s["bass"] >= .6 for s in secs) else float(E[seg].max())
        tail = end_bar + 1 - OUTRO_TAIL
        tail = tail - ((tail - grid) % OUTRO_SNAP)
        if tail > start_bar + 16 and E[tail:end_bar + 1].mean() < OUTRO_LEVEL * peak_e:
            outro_bar = tail
    first = {k: next((s for s in secs if s["kind"] == k), None) for k in ("groove", "breakdown", "drop")}
    breakdowns = [s for s in secs if s["kind"] == "breakdown"]
    hot = {1: start_bar}
    if first["groove"] and first["groove"]["a"] > start_bar + 1:
        hot[2] = first["groove"]["a"]
    elif GROOVE_AFTER_INTRO and secs and secs[0]["kind"] == "groove":
        # the bass is there from the first bar (a DJ intro with kick and bass): the groove proper is where the track next steps up
        step_up = next((s for s in secs[1:] if s["a"] - start_bar <= GROOVE_AFTER_INTRO and s["bass"] >= .6 and s["e"] > secs[0]["e"]), None)
        if step_up:
            hot[2] = step_up["a"]
    drop = first["drop"]
    if first["breakdown"]:
        hot[3] = first["breakdown"]["a"]
    anchor = drop["a"] if drop else (first["groove"]["a"] if first["groove"] else None)
    lead = [bd for bd in builds if anchor is not None and bd < anchor and anchor - bd <= 16]     # the build that leads into the first drop
    if lead:
        hot[4] = max(lead)
    elif builds and not drop:
        hot[4] = builds[0]
    if drop:
        hot[5] = drop["a"]
    elif len([s for s in secs if s["bass"] >= .6]) > 1:
        hot[5] = max((s for s in secs if s["bass"] >= .6 and (not first["groove"] or s["a"] > first["groove"]["a"])), key=lambda s: s["e"], default=None)["a"] if any(s["bass"] >= .6 and (not first["groove"] or s["a"] > first["groove"]["a"]) for s in secs) else None
        if hot[5] is None:
            del hot[5]
    used = set(hot.values())
    names = dict(NAMES)
    if len(breakdowns) > 1 and breakdowns[1]["a"] not in used:
        hot[6] = breakdowns[1]["a"]; names[6] = "Break 2"
    else:
        peaks = [s for s in secs if s["bass"] >= .6 and s["a"] not in used]
        if peaks:
            hot[6] = max(peaks, key=lambda s: (s["e"], s["a"]))["a"]
    if outro_bar is not None and outro_bar not in hot.values():
        hot[7] = outro_bar
    hot[8] = end_bar if end_bar not in hot.values() else end_bar - 1
    def bar_ms(b):
        t = beats[d0 + 4 * b]
        if t < -LEAD_IN_TOLERANCE and d0 + 4 * (b + 1) < len(beats):   # bar 0 starts before the file does: use the first full bar
            t = beats[d0 + 4 * (b + 1)]
        return max(0, int(round(t * 1000)))
    cues = [dict(kind="hot", num=n, start_ms=bar_ms(b), end_ms=-1, color=COLORS[n], comment=PREFIX + names[n]) for n, b in sorted(hot.items())]
    memo = {start_bar: "Start"}
    for s in secs:
        if s["a"] != start_bar:
            memo[s["a"]] = s["kind"].capitalize()
    for bd in builds:
        if bd in hot.values():                                        # only the build that leads into the Drop (the others were mostly wrong)
            memo[bd] = "Build"
    if outro_bar is not None:
        memo[outro_bar] = "Outro"
    for b, label in sorted(memo.items())[:10]:
        cues.append(dict(kind="memory", num=0, start_ms=bar_ms(b), end_ms=-1, color=-1, comment=PREFIX + label))
    info = dict(bars=nb, phrase_grid=grid, clarity=round(float(sep), 2), sections=[dict(kind=s["kind"], start_ms=bar_ms(s["a"]), bars=s["n"]) for s in secs])
    return dict(cues=cues, info=info)


# ------------------------------------------------------------------ plan for a stored track
def beats_from_dat(dat_bytes):
    g = anlz.beat_grid(dat_bytes)
    if not g:
        return None, 0
    ms = [t for (_, _, t) in g]
    first = next((i for i, (b, _, _) in enumerate(g) if b == 1), 0)
    return ms, first


def plan_from_file(path, anlz_dir):
    """Decode the audio, read the stored beat grid, and plan the cues."""
    import pathlib
    dat = pathlib.Path(anlz_dir) / "ANLZ0000.DAT"
    if not dat.exists():
        raise RuntimeError(Msg("analyze this track first (no beat grid)", "autocue.err.analyze_first"))
    ms, first = beats_from_dat(dat.read_bytes())
    if not ms:
        raise RuntimeError(Msg("no beat grid", "autocue.err.no_grid"))
    x = analyze.decode(path)
    return plan_core(ms, first, analyze.waveform(x), RATE)


def plan_from_analysis(res):
    """Plan from a fresh analyze() result (no second decode)."""
    return plan_core(res["beats_ms"], res["downbeat_phase"], (res["wf_peak"], res["wf_low"], res["wf_mid"], res["wf_high"]), RATE)


def worker(args):
    tid, path, anlz_dir = args
    try:
        return tid, plan_from_file(path, anlz_dir), None
    except Exception as e:
        return tid, None, f"{type(e).__name__}: {str(e)[:140]}"


# ------------------------------------------------------------------ writing
def is_auto(c):
    return (c.get("comment") or "").startswith(PREFIX)


def apply(con, tid, plan, mode="missing"):
    """Write a plan. 'missing': fill empty hot-cue slots and add memory cues that are not already there.
    'redo': first remove cues this feature made earlier, then fill. Cues you made yourself are never changed."""
    if mode == "redo":
        con.execute("delete from cues where track_id=? and comment like ?", (tid, PREFIX + "%"))
    cur = [dict(r) for r in con.execute("select * from cues where track_id=?", (tid,))]
    taken = {c["num"] for c in cur if c["kind"] == "hot"}
    added = 0
    for c in plan["cues"]:
        if c["kind"] == "hot":
            if c["num"] in taken:
                continue
        elif any(abs(o["start_ms"] - c["start_ms"]) < 300 for o in cur if o["kind"] == "memory"):
            continue
        con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)",
                    (tid, c["kind"], c["num"], c["start_ms"], c["end_ms"], c["color"], c["comment"]))
        added += 1
    con.commit()
    return added
