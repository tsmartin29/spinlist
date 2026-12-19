"""Beat grid refinements for SpinList 1.1.0 (18 Oct 2026, written for SpinList; no third-party analysis code).

analyze.analyze_x() first builds SpinList's constant-tempo grid (tempo, phase, half-beat check). refine() then:

  1. TEMPO CHANGES. The kick attacks (1 ms kick-band attack strength, analyze._kick_attack) are compared with that grid. If, for at
     least 8 beats in a row, the kicks sit consistently more than 12 ms off it, the grid is rebuilt by following the kicks beat by beat:
       - steady stretches become straight lines (one tempo; snapped to 0.5 BPM only when the snapped line still fits within 6 ms);
       - ramps keep every measured beat interval (each beat gets its own tempo);
       - an abrupt change starts a new straight line at the first kick of the new tempo, even in the middle of a bar;
       - a stretch without kicks (breakdown) holds the tempo before it; when the kicks come back on that grid it simply continues,
         when they come back at the same tempo but shifted (an edit), the grid is cut there.
     Beat numbering (1-4) carries on across every join. The rebuilt grid is kept only if it explains the kicks clearly better than the
     straight one, so steady tracks keep exactly the 1.0.9 grid.
  2. BEAT 1 FROM THE ARRANGEMENT. Section changes (bass in or out, breakdown, drop) happen on bar starts. The change in each band's
     energy is measured at every beat and every half beat, over 1, 2, 4 and 8 bars, and folded onto the 8 positions of a bar. A clear
     winner on a beat (3x the runner-up, at least 3 separate section changes) overrides the 1.0.9 answer ("the music starts on beat 1").
     A clear winner half-way between two beats moves the whole grid by half a beat, but only on grids that kicks hardly hold (kicked
     grids get SpinList's trained half-beat check instead, also where kicks come back after a breakdown). Unclear evidence keeps 1.0.9.
  3. A KICK AT 0:00. If the file starts on a kick that was cut by less than 20 ms, the first beat is put at exactly 0 ms (and is beat 1,
     when beat 1 agrees). Later beats do not move. Silence first, or a cut of 20 ms or more, does not count.
  4. DRUM & BASS. A tempo between 80 and 120 that may be 1/2 or 2/3 of a 160-180 BPM track is re-checked with a fine tempo search.

Measured on 50 synthetic tracks with exact beat times (work/parity_1.1/grid_eval.py; 1.0.9 -> 1.1.0): whole grid within 25 ms 31 -> 50,
right beat 1 33 -> 49, kick at 0:00 3/8 -> 8/8; steady tracks keep 1.0.9's beat times exactly. On 72 real GiantSteps previews: 2 grids
became tempo maps (kick support 0.53 -> 0.64, 0.49 -> 0.73), no tempo changed family, beat 1 moved on 10 (not checked against hand labels).
refine() returns None when nothing changes, else dict(beats_ms, bpms (tempo per beat, or None if one tempo), bpm, downbeat_phase,
variable, notes). Measured on the synthetic set in work/parity_1.1 (grid_eval.py).
"""
import numpy as np

ENABLED = True                 # the whole module (False = SpinList 1.0.9's grid exactly, ANALYSIS_VERSION stays 7)
# each part on its own, for a fallback build if a CDJ test finds a problem with one of them
TEMPO_CHANGES = True
DOWNBEAT_FROM_ARRANGEMENT = True   # changes beat 1 on 10 of 72 real GiantSteps previews vs 1.0.9: not checked against hand labels yet
KICK_AT_ZERO = True
DNB_CHECK = True
SR = 22050

OFF_MS = 12.0            # kicks this far off the straight grid...
OFF_RUN = 8              # ...for this many beats in a row: the tempo changes inside the track
MATCH_MS = 15.0          # a kick within this of a grid beat supports it
LINE_MS = 6.0            # a stretch is one tempo when a straight line fits all its kicks within this
MIN_LINE = 16           # a straight stretch is at least 4 bars; shorter pieces between them are ramp
GAP_BEATS = 8            # two bars without kicks: a breakdown (hold the tempo, check how the kicks come back)
START_CUT_MS = 20.0      # a kick cut by less than this at the file start anchors the first beat at 0 ms
DOWN_MARGIN = 3.0        # the arrangement's beat 1 must beat the runner-up by this factor to override the 1.0.9 answer...
DOWN_EVENTS = 3          # ...with at least this many separate section changes on it
HALF_MARGIN = 4.0        # a half-beat position must win by this factor (it moves the whole grid)...
HALF_KICKS = 0.2         # ...and only on grids that kicks hardly hold (share of kick-supported beats below this)
DNB_MARGIN = 1.05        # drum & bass check: the fast tempo must fit this much better


# ------------------------------------------------------------------ tempo family (drum & bass at full tempo)
def tempo_family(env, kick, fps, bpm):
    """analyze.other_tempo (unchanged), then one more check for drum & bass: a result between 80 and 120 BPM may be 2/3 or 1/2 of a
    160-180 BPM track. The first estimate is already on a 0.5 BPM step, so x1.5 / x2 can land a little off the real tempo (114.5 x 1.5 =
    171.75 for a 172 track) and lose; here each side is scored at its best within +-0.7 %, and the fast tempo must fit clearly better
    (DNB_MARGIN). Measured: synthetic drum & bass 3/6 -> 6/6 at full tempo; GiantSteps (house / techno) clips unchanged (gs_eval.py)."""
    from . import analyze
    bpm = analyze.other_tempo(env, kick, fps, bpm)
    if not DNB_CHECK or not 80.0 <= bpm <= 120.0:
        return bpm
    mix = env * 0.35 + kick * 1.0

    def score(c):
        return max(analyze._best_comb(mix, fps, q) + analyze._best_comb(kick, fps, q) for q in c * np.linspace(0.993, 1.007, 8))
    base = score(bpm)
    best, best_bpm = base * DNB_MARGIN, bpm
    for r in (1.5, 2.0):
        c = bpm * r
        if 160.0 <= c <= 180.0:
            sc = score(c)
            if sc > best:
                best, best_bpm = sc, c
    return best_bpm


# ------------------------------------------------------------------ kick events
def kick_events(d, period_ms):
    """Kick attacks: local maxima of the 1 ms attack strength d, at least 0.3 beat apart, above a level set by the track's own kicks.
    Returns (times in ms with sub-ms interpolation, strengths)."""
    d = np.asarray(d, np.float64)
    n = len(d)
    if n < 100:
        return np.zeros(0), np.zeros(0)
    w = max(10, int(period_ms * 0.3))
    pad = np.concatenate([np.zeros(w), d, np.zeros(w)])
    mx = np.lib.stride_tricks.sliding_window_view(pad, 2 * w + 1).max(axis=1)
    pk = np.flatnonzero((d >= mx) & (d > 0))
    if not len(pk):
        return np.zeros(0), np.zeros(0)
    h = d[pk]
    thr = 0.22 * np.percentile(h, 90)
    keep = h > thr
    pk, h = pk[keep], h[keep]
    # sub-millisecond: parabola through the peak and its neighbours
    a = d[np.maximum(pk - 1, 0)]
    c = d[np.minimum(pk + 1, n - 1)]
    den = a - 2 * h + c
    frac = np.where(np.abs(den) > 1e-12, 0.5 * (a - c) / np.where(den == 0, 1, den), 0.0)
    return pk + np.clip(frac, -.5, .5), h


def _nearest(sorted_t, t):
    i = np.clip(np.searchsorted(sorted_t, t), 1, max(len(sorted_t) - 1, 1))
    if len(sorted_t) == 1:
        return np.zeros(len(np.atleast_1d(t)), int)
    return np.where(np.abs(sorted_t[i - 1] - t) <= np.abs(sorted_t[i] - t), i - 1, i)


def support(beats, ev_t, ev_h, win):
    """For each beat: offset (ms) of the strongest kick within +-win, or nan."""
    beats = np.asarray(beats, float)
    out = np.full(len(beats), np.nan)
    if not len(ev_t):
        return out
    lo = np.searchsorted(ev_t, beats - win)
    hi = np.searchsorted(ev_t, beats + win)
    for k in np.flatnonzero(hi > lo):
        j = lo[k] + int(np.argmax(ev_h[lo[k]:hi[k]]))
        out[k] = ev_t[j] - beats[k]
    return out


def coverage(beats, ev_t, ev_h, tol=MATCH_MS):
    """Share of the kick strength that sits within tol of a grid beat."""
    if not len(ev_t) or not len(beats):
        return 0.0
    b = np.asarray(beats, float)
    j = _nearest(b, ev_t)
    ok = np.abs(b[j] - ev_t) <= tol
    return float(ev_h[ok].sum() / ev_h.sum())


def support_rate(beats, ev_t, ev_h, period):
    """Of the grid beats that have a kick near them (within 0.3 beat), the share whose kick is within MATCH_MS."""
    off = support(beats, ev_t, ev_h, 0.3 * period)
    has = ~np.isnan(off)
    return float((np.abs(off[has]) <= MATCH_MS).mean()) if has.any() else 0.0


def needs_tempo_map(off):
    """True when, for OFF_RUN beats in a row (kick-less beats skipped), the kicks sit consistently more than OFF_MS off the grid."""
    run = 0
    for o in off:
        if np.isnan(o):
            continue
        run = run + 1 if abs(o) > OFF_MS else 0
        if run >= OFF_RUN:
            return True
    return False


# ------------------------------------------------------------------ following the kicks
def track(ev_t, ev_h, start_t, period, dur_ms, direction=1, check=None):
    """Follow the kicks from a beat known to be right (start_t) in one direction. Returns list of (time, matched)."""
    out = []
    t, P = start_t, period
    last_hits = [(0, start_t)]          # (beat index, time) of recent matched beats, for the local period
    k = 0
    misses = 0
    while True:
        k += 1
        pred = t + direction * P
        if pred < -P or pred > dur_ms + P:
            break
        win = min(0.1 * P, 45.0) if misses < GAP_BEATS else 0.0
        lo, hi = np.searchsorted(ev_t, pred - win), np.searchsorted(ev_t, pred + win)
        if hi > lo:
            cand = np.arange(lo, hi)
            score = ev_h[cand] * np.exp(-0.5 * ((ev_t[cand] - pred) / max(win / 2, 1)) ** 2)
            j = cand[int(np.argmax(score))]
            t = float(ev_t[j])
            out.append((t, True))
            misses = 0
            last_hits.append((k, t))
            last_hits = last_hits[-6:]
            if len(last_hits) >= 3:
                iv = [abs(b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(last_hits[:-1], last_hits[1:]) if b[0] - a[0] > 0]
                P = float(np.median(iv[-4:]))
            continue
        misses += 1
        if misses >= GAP_BEATS:
            # breakdown: where do the kicks come back? On the held grid -> carry on; else re-acquire at the first returning kick
            ahead = ev_t[ev_t > pred - 0.5 * P] if direction > 0 else ev_t[ev_t < pred + 0.5 * P][::-1]
            if not len(ahead):
                t = pred
                out.append((t, False))
                continue
            # where do the beats come back (the first of the next few kicks that starts the strongest run of kicks one beat apart;
            # off-beat bass notes are weaker and lose), and at what tempo?
            first, newP = reacquire(ahead, ev_t, ev_h, P, direction)
            if check is not None:
                first = check(first, newP, direction)
            n_held = (first - t) / (direction * P)
            off = (n_held - round(n_held)) * P
            if abs(off) <= MATCH_MS and abs(newP - P) <= 0.004 * P:
                t = pred
                out.append((t, False))           # held; the kick will be matched when the prediction reaches it
                if abs(first - pred) <= MATCH_MS:
                    out[-1] = (first, True)
                    t = first
                    misses = 0
                continue
            # not on the held grid: hold the old grid up to the returning beat and start a new line there
            while (first - (t + direction * P)) * direction > 0.5 * min(P, newP):
                t = t + direction * P
                out.append((t, False))
            out.append((first, True))
            t, P, misses = first, newP, 0
            last_hits = [(k, first)]
            continue
        t = pred
        out.append((t, False))
    return out


def reacquire(ahead, ev_t, ev_h, P, direction):
    best = (-1.0, float(ahead[0]), P)
    for c in ahead[:6]:
        for scale in np.linspace(0.94, 1.06, 25):                # a tempo change may come with the cut
            q = P * scale
            pts = c + direction * q * np.arange(16)
            lo, hi = np.searchsorted(ev_t, pts - MATCH_MS), np.searchsorted(ev_t, pts + MATCH_MS)
            sc = sum(float(ev_h[a:b].max()) for a, b in zip(lo, hi) if b > a)
            if sc > best[0] * 1.0001:
                best = (sc, float(c), q)
    _, first, q = best
    # least-squares tempo over the matched kicks of that run
    pts = first + direction * q * np.arange(16)
    k, tt = [], []
    for i, p in enumerate(pts):
        lo, hi = np.searchsorted(ev_t, p - MATCH_MS), np.searchsorted(ev_t, p + MATCH_MS)
        if hi > lo:
            k.append(i); tt.append(ev_t[lo + int(np.argmax(ev_h[lo:hi]))])
    if len(k) >= 4:
        coef, _ = _line(np.array(k, float), np.array(tt))
        q = abs(coef[1])
    return first, q


def build_map(ev_t, ev_h, anchor_t, period, dur_ms, check=None):
    fw = track(ev_t, ev_h, anchor_t, period, dur_ms, 1, check)
    bw = track(ev_t, ev_h, anchor_t, period, dur_ms, -1, check)
    seq = [b for b in bw[::-1]] + [(anchor_t, True)] + fw
    t = np.array([s[0] for s in seq])
    m = np.array([s[1] for s in seq])
    keep = (t >= -0.5 * period) & (t < dur_ms)
    return t[keep], m[keep]


def _line(k, t):
    A = np.vstack([np.ones(len(k)), k]).T
    coef, *_ = np.linalg.lstsq(A, t, rcond=None)
    return coef, t - A @ coef


def segment(t, matched):
    """Straight stretches (one tempo) and ramps. Returns list of dicts (start, end index (exclusive), kind, coef)."""
    n = len(t)
    idx = np.arange(n)
    segs = []
    s = 0
    while s < n:
        e = s + 1
        best = None
        while e <= n:
            sel = matched[s:e]
            if sel.sum() >= 4:
                coef, res = _line(idx[s:e][sel], t[s:e][sel])
                if np.abs(res).max() > LINE_MS:
                    break
                best = (e, coef)
            e += 1
        if best and best[0] - s >= MIN_LINE:
            segs.append(dict(start=s, end=best[0], kind="line", coef=best[1]))
            s = best[0]
        else:
            if segs and segs[-1]["kind"] == "ramp":
                segs[-1]["end"] = s + 1
            else:
                segs.append(dict(start=s, end=s + 1, kind="ramp"))
            s += 1
    return segs


def _snap(coef, k, t):
    """A straight stretch on the nearest 0.5 BPM step if that line still fits within LINE_MS."""
    P = coef[1]
    bpm = 60000.0 / P
    sb = round(bpm * 2) / 2
    if abs(sb - bpm) > 0.2:
        return coef
    sP = 60000.0 / sb
    a = float(np.median(t - k * sP))
    if np.abs(t - (a + k * sP)).max() <= LINE_MS:
        return np.array([a, sP])
    return coef


def render_map(t, matched, segs):
    """Beat times from the segments: straight stretches exactly on their line, ramps on lightly smoothed kick times."""
    out = t.astype(float).copy()
    idx = np.arange(len(t))
    for g in segs:
        a, b = g["start"], g["end"]
        if g["kind"] == "line":
            sel = matched[a:b]
            coef = _snap(g["coef"], idx[a:b][sel], t[a:b][sel])
            out[a:b] = coef[0] + idx[a:b] * coef[1]
        else:
            # a ramp: one smooth curve (cubic in beat number) through its kicks and 4 beats either side, so the tempo moves steadily
            # beat by beat (the CDJ shows it); if no smooth curve fits within 1.5 x LINE_MS, a 9-beat local quadratic per beat
            lo, hi = max(0, a - 4), min(len(t), b + 4)
            sel = matched[lo:hi]
            done = False
            if sel.sum() >= 8:
                k, tt = idx[lo:hi][sel].astype(float), t[lo:hi][sel]
                c = np.polyfit(k - a, tt, 3)
                if np.abs(np.polyval(c, k - a) - tt).max() <= 1.5 * LINE_MS:
                    out[a:b] = np.polyval(c, idx[a:b] - a)
                    done = True
            if not done:                       # a 9-beat local quadratic per beat
                for i in range(a, b):
                    lo, hi = max(0, i - 4), min(len(t), i + 5)
                    sel = matched[lo:hi]
                    if sel.sum() >= 5:
                        c = np.polyfit(idx[lo:hi][sel] - i, t[lo:hi][sel], 2)
                        out[i] = c[-1]
    return out


# ------------------------------------------------------------------ beat 1 from the arrangement
def _per_slot(a, slots_s, rate=150):
    idx = np.clip((slots_s * rate).astype(int), 0, len(a))
    end = np.append(idx[1:], min(len(a), idx[-1] + (idx[-1] - idx[-2] if len(idx) > 1 else 1)))
    cs = np.concatenate([[0.0], np.cumsum(np.asarray(a, np.float64))])
    return (cs[end] - cs[idx]) / np.maximum(end - idx, 1)


def arrangement_votes(beats_ms, bands, rate=150):
    """Votes for each of the 8 half-beat positions of a bar (0 = this grid's beat 0, 1 = half a beat after it, 2 = beat 1, ...):
    how strongly the music changes there, over 1, 2, 4 and 8 bars. Positions are counted from beats_ms[0]."""
    b = np.asarray(beats_ms, float) / 1000.0
    if len(b) < 64:
        return None
    mids = (b[:-1] + b[1:]) / 2
    slots = np.empty(2 * len(b) - 1)
    slots[0::2], slots[1::2] = b, mids
    F = []
    for a in bands:                                        # peak, low, mid, high: log energy per half beat, each band on its own scale
        v = np.log1p(_per_slot(a, slots, rate) / (np.percentile(np.asarray(a, float), 95) + 1e-9) * 20)
        F.append(v / (v.std() + 1e-9))
    F = np.array(F)                                        # (4, slots)
    n = F.shape[1]
    cs = np.concatenate([np.zeros((4, 1)), np.cumsum(F, axis=1)], axis=1)
    votes = np.zeros(8)
    events = [set() for _ in range(8)]
    for w in (8, 16, 32, 64):                              # 1, 2, 4, 8 bars (8 half-beat slots a bar)
        if n < 2 * w + 2:
            continue
        i = np.arange(w, n - w)
        after = (cs[:, i + w] - cs[:, i]) / w
        before = (cs[:, i] - cs[:, i - w]) / w
        nov = np.sqrt(((after - before) ** 2).sum(axis=0))
        full = np.zeros(n)
        full[i] = nov
        thr = np.percentile(nov, 90)
        for j in i:
            if full[j] >= thr and full[j] >= full[max(0, j - 3):j + 4].max():
                votes[j % 8] += full[j] * (w / 8) ** 0.5
                events[j % 8].add(j // 8)                   # one section change counts once, whatever the scale
    return votes, np.array([len(e) for e in events])


def choose_downbeat(beats_ms, bands, given, allow_half=False):
    """(downbeat phase 0-3, half-beat shift?, note). Keeps `given` unless the arrangement clearly says otherwise.
    A change heard half a beat after a beat (house bass comes in on the off-beat) counts half for that beat. The grid only moves by half
    a beat when allow_half (its beats are not held by kicks) and a half-beat position wins by HALF_MARGIN over every beat position.
    Either override also needs DOWN_EVENTS separate section changes at that position."""
    r = arrangement_votes(beats_ms, bands)
    if r is None or r[0].sum() <= 0:
        return given, False, None
    v, ev = r
    on = v[0::2] + 0.5 * v[1::2]
    on_ev = ev[0::2] + ev[1::2]
    if allow_half:
        h = int(np.argmax(v[1::2]))
        if v[2 * h + 1] >= HALF_MARGIN * max(v[0::2].max(), 1e-9) and ev[2 * h + 1] >= DOWN_EVENTS:
            return h, True, "half-beat"
    order = np.argsort(on)[::-1]
    top = int(order[0])
    if top != given and on[top] >= DOWN_MARGIN * max(on[order[1]], 1e-9) and on_ev[top] >= DOWN_EVENTS:
        return top, False, "arrangement"
    return given, False, None


# ------------------------------------------------------------------ the whole refinement
def refine(x, bpm, beats_ms, downbeat_phase, bands, d=None):
    from . import analyze
    beats = np.asarray(beats_ms, float)
    if len(beats) < 32:
        return None
    dur_ms = len(x) / SR * 1000.0
    P = 60000.0 / bpm
    if d is None:
        d = analyze._kick_attack(x)
    ev_t, ev_h = kick_events(d, P)
    notes = []
    bpms = None
    out = beats
    bp = int(downbeat_phase) % 4
    conv = 0.0

    # 1. tempo changes
    if TEMPO_CHANGES and len(ev_t) >= 32:
        off = support(beats, ev_t, ev_h, 0.3 * P)
        good = ~np.isnan(off) & (np.abs(off) <= MATCH_MS)
        conv = float(np.median(off[good])) if good.sum() >= 8 else 0.0         # where on the attack this grid puts its beat
        if needs_tempo_map(off - conv):
            # anchor: the middle of the longest run of well-supported beats
            run, best, cur = 0, (0, 0), 0
            for k, g in enumerate(good):
                cur = cur + 1 if g else 0
                if cur > run:
                    run, best = cur, (k - cur + 1, k + 1)
            if run >= 8:
                a = (best[0] + best[1]) // 2
                anchor = beats[a] + off[a]
                def check(first, q, direction):          # SpinList's half-beat check on the 16 beats where the kicks come back
                    t0 = max(0.0, min(first, first + direction * 48 * q) - 250.0)
                    t1 = min(dur_ms, max(first, first + direction * 48 * q) + 250.0)
                    if t1 - t0 < 8 * q:
                        return first
                    xs = x[int(t0 / 1000 * SR):int(t1 / 1000 * SR)]
                    ph = (first - t0) % q
                    new = analyze.on_the_beat(xs, SR / 256, 60000.0 / q, ph, np.asarray(d[int(t0):int(t1)]))
                    if abs(((new - ph) % q) - q / 2) < 0.1 * q:
                        cand = first + q / 2 * (1 if direction > 0 else -1)
                        j = int(_nearest(ev_t, np.array([cand]))[0])
                        return float(ev_t[j]) if abs(ev_t[j] - cand) <= MATCH_MS else cand
                    return first
                t, m = build_map(ev_t, ev_h, anchor, P, dur_ms, check)
                if m.sum() >= 16:
                    segs = segment(t, m)
                    nb = render_map(t, m, segs) - conv
                    nb = nb[(nb >= 0) & (nb < dur_ms)]
                    old_c, new_c = coverage(beats + conv, ev_t, ev_h), coverage(nb + conv, ev_t, ev_h)
                    if new_c >= old_c + 0.05 and support_rate(nb + conv, ev_t, ev_h, P) >= 0.9:
                        # beat 1 carries over: keep the label of the beat nearest the anchor
                        ia = int(_nearest(nb, np.array([anchor - conv]))[0])
                        lab = (a - bp) % 4
                        bp = (ia - lab) % 4
                        out = nb
                        iv = np.diff(out)
                        bpms = np.append(60000.0 / iv, 60000.0 / iv[-1])
                        # the one odd interval at a cut (an edit, a tempo jump) keeps its beat positions but shows the tempo that
                        # follows it, so a CDJ never flashes e.g. 90 BPM for a single beat
                        for i in range(1, len(bpms) - 1):
                            if abs(iv[i] / iv[i - 1] - 1) > .08 and (i + 1 >= len(iv) or abs(iv[i] / iv[i + 1] - 1) > .08):
                                bpms[i] = bpms[i + 1]
                        # the shown tempo: median of 3 beats, so a single uneven interval where a ramp meets a steady part does not
                        # make the display jump (beat positions are unchanged)
                        sm = bpms.copy()
                        sm[1:-1] = np.median(np.stack([bpms[:-2], bpms[1:-1], bpms[2:]]), axis=0)
                        bpms = sm
                        lines = [g for g in segs if g["kind"] == "line"]
                        main = max(lines, key=lambda g: g["end"] - g["start"]) if lines else None
                        if main is not None:
                            k = np.arange(main["start"], main["end"])
                            sel = m[main["start"]:main["end"]]
                            coef = _snap(main["coef"], k[sel], t[main["start"]:main["end"]][sel])
                            bpm = 60000.0 / coef[1]
                        notes.append(f"tempo map: {sum(g['kind'] == 'line' for g in segs)} steady parts, "
                                     f"{sum(g['kind'] == 'ramp' for g in segs)} ramps")
    # 2. beat 1 (and a half-beat shift) from the arrangement
    kicked = len(ev_t) >= 32 and support_rate(out + conv, ev_t, ev_h, P) >= HALF_KICKS
    nbp, half, why = choose_downbeat(out, bands, bp, allow_half=not kicked) if DOWNBEAT_FROM_ARRANGEMENT else (bp, False, None)
    if half:
        per = np.diff(out)
        shifted = out[:-1] + per / 2
        out = shifted
        if bpms is not None:
            bpms = bpms[:-1]
        notes.append("half-beat shift from the arrangement")
    if why:
        notes.append(f"beat 1 from the {why}")
    bp = nbp

    # 3. a kick right at the file start
    first_p = (out[1] - out[0]) if len(out) > 1 else P
    before = out[0] - first_p
    low = np.asarray(bands[1], float)
    head = np.abs(x[:int(SR * .02)])
    audible = len(head) and head.max() > 0.05 * (np.abs(x).max() + 1e-9)
    kick0 = len(low) > 10 and low[:3].max() > 0.3 * np.percentile(low, 95)     # kick-band energy in the first 20 ms
    if KICK_AT_ZERO and audible and kick0:
        if -START_CUT_MS < before < 0 and bp == 3:        # the beat before the first one falls just before 0:00 (the cut kick) and is beat 1
            out = np.concatenate([[0.0], out])
            bp = 0
            if bpms is not None:
                bpms = np.concatenate([[bpms[0]], bpms])
            notes.append("kick at 0:00")
        elif 0 < out[0] < START_CUT_MS and bp == 0:
            out = out.copy()
            out[0] = 0.0
            notes.append("kick at 0:00")
    if not notes:
        return None
    if bpms is not None and np.ptp(bpms[1:-1] if len(bpms) > 3 else bpms) < 0.02:
        bpms = None
    return dict(beats_ms=[float(v) for v in out], bpms=None if bpms is None else [float(v) for v in bpms], bpm=float(bpm),
                downbeat_phase=int(bp), variable=bpms is not None, notes=notes)
