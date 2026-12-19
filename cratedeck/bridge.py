"""The Serato <-> rekordbox/CDJ sync/merge engine.

The bridge treats a track's data as two layers and handles them differently:

  DERIVED  (beat grid, tempo map, key, phrase / section boundaries): neither app's version is trusted. SpinList's own
           analysis is the arbiter (its key detector already beats rekordbox on GiantSteps), so grid / key mismatch
           between Serato and rekordbox stops being a problem. Authored cues are snapped onto that reconciled grid
           where it is musical (quantize within a small tolerance) and never moved off the spot the DJ chose.
  AUTHORED (manual hot cues, named / saved loops, custom colours, crate names + order): these cannot be derived, so
           they are carried 1:1. On a round trip (Serato -> USB -> a gig edit on the CDJs -> back to Serato, or the
           reverse) the two sides are merged by stable track identity: matching cues that agree are kept once, a cue
           that exists on only one side is added, and a genuine conflict (same slot, different place / name / colour)
           is surfaced for the person to decide. Nothing is ever silently overwritten or duplicated.

This module is pure logic: no file or database I/O, so it is cheap to test and to reason about. The I/O that reads an
exported USB back and diffs it against the library lives in verify.py; the Serato tag writer (reverse direction) lives
in serato_write.py. The reverse direction is gated by features.BRIDGE_WRITEBACK; the forward export by features.BRIDGE_EXPORT.
"""
import re
import unicodedata

# A cue is the library dict used everywhere else: dict(kind, num, start_ms, end_ms, color, comment).
#   kind:  'hot' (a pad cue, slot 1..16), 'memory' (a memory cue, no slot) or 'loop' (a saved loop).
#   color: an RGB int, or -1 for "no colour" (memory cues on a CDJ have no colour).
#   end_ms: -1 for a point cue; the loop end (ms) for a loop.

CUE_TOL_MS = 15           # a cue within this of a grid beat is snapped onto it; a cue farther than this is left where the DJ put it
MATCH_TOL_MS = 60         # two cues this close, same kind/slot, are "the same cue" when merging two sides
AUTO_PREFIX = "Auto · "   # autocue.PREFIX: cues SpinList placed itself (derived), not the DJ's own


# ------------------------------------------------------------------ stable track identity
_WS = re.compile(r"[^a-z0-9]+")


def _norm(s):
    s = unicodedata.normalize("NFKC", str(s or "")).casefold()
    return _WS.sub("", s)


def stable_id(track):
    """A key that matches the same track across Serato, SpinList and rekordbox even when the file moved or a tag changed.

    Prefers a content hash (tracks.sha1) when there is one; otherwise artist + title + rounded length, which survives a
    move and small metadata edits. `track` is a dict / Row with any of: sha1, artist, title, duration."""
    sha = (track.get("sha1") if isinstance(track, dict) else track["sha1"]) if _has(track, "sha1") else None
    if sha:
        return "h:" + str(sha)
    artist = _get(track, "artist")
    title = _get(track, "title")
    dur = _get(track, "duration") or 0
    return f"m:{_norm(artist)}|{_norm(title)}|{int(round(float(dur)))}"


def _has(t, k):
    try:
        return (k in t) if isinstance(t, dict) else (t[k] is not None)
    except (KeyError, IndexError, TypeError):
        return False


def _get(t, k, default=None):
    try:
        v = t.get(k, default) if isinstance(t, dict) else t[k]
    except (KeyError, IndexError, TypeError):
        return default
    return default if v is None else v


# ------------------------------------------------------------------ authored vs derived
def is_authored(cue):
    """True when a DJ made this cue by hand (so it must be carried 1:1). A hot cue or a saved loop is always authored; a
    memory cue is authored only when it carries a name the DJ typed (SpinList's own auto cues start with AUTO_PREFIX)."""
    if cue["kind"] in ("hot", "loop"):
        return True
    name = (cue.get("comment") or "").strip()
    return bool(name) and not name.startswith(AUTO_PREFIX)


def classify(cues):
    """Split a cue list into (authored, derived)."""
    authored, derived = [], []
    for c in cues:
        (authored if is_authored(c) else derived).append(c)
    return authored, derived


def cue_sig(cues):
    """A comparable signature of a cue set (kind, slot, position): two sets with the same signature carry the same cues."""
    return sorted((c["kind"], int(c.get("num") or 0), int(c["start_ms"])) for c in cues)


# ------------------------------------------------------------------ DERIVED layer: SpinList's analysis is the arbiter
def reconcile_grid(our_beats_ms, serato_beats_ms=None, rb_beats_ms=None):
    """SpinList's own grid wins; report how far each app's grid sits from it so a mismatch can be shown, never silently
    taken from one app. Returns dict(beats_ms, serato_offset_ms, rb_offset_ms) (offsets are the median beat delta, or None
    when that app has no grid)."""
    out = dict(beats_ms=list(our_beats_ms), serato_offset_ms=None, rb_offset_ms=None)
    out["serato_offset_ms"] = _median_offset(our_beats_ms, serato_beats_ms)
    out["rb_offset_ms"] = _median_offset(our_beats_ms, rb_beats_ms)
    return out


def _median_offset(a, b):
    if not a or not b:
        return None
    n = min(len(a), len(b))
    if n == 0:
        return None
    deltas = sorted(float(b[i]) - float(a[i]) for i in range(n))
    m = len(deltas) // 2
    return round(deltas[m] if len(deltas) % 2 else (deltas[m - 1] + deltas[m]) / 2, 2)


# ------------------------------------------------------------------ snap authored cues onto the reconciled grid
def nearest_beat(ms, beats_ms):
    """The grid beat (ms) nearest to `ms`, or None when there is no grid."""
    if not beats_ms:
        return None
    best, bd = None, None
    for b in beats_ms:
        d = abs(b - ms)
        if bd is None or d < bd:
            best, bd = b, d
    return best


def quantize_cue(ms, beats_ms, tol_ms=CUE_TOL_MS):
    """Snap a cue time onto the nearest grid beat when it is within tol_ms; otherwise leave it exactly where it is (the DJ's
    chosen musical spot is never moved by more than the tolerance). Returns (new_ms, moved_by_ms)."""
    nb = nearest_beat(ms, beats_ms)
    if nb is None:
        return ms, 0
    if abs(nb - ms) <= tol_ms:
        return int(round(nb)), int(round(nb - ms))
    return ms, 0


def quantize(cues, beats_ms, tol_ms=CUE_TOL_MS):
    """Snap every authored cue (and a loop's end) onto the reconciled grid within tol_ms. Derived cues are left untouched
    (they will be rebuilt from the grid). Returns (new_cues, moved) where moved lists the cues that shifted and by how much."""
    out, moved = [], []
    for c in cues:
        c = dict(c)
        if is_authored(c):
            ns, d = quantize_cue(c["start_ms"], beats_ms, tol_ms)
            if d:
                moved.append(dict(num=c.get("num"), kind=c["kind"], comment=c.get("comment"), by_ms=d))
            c["start_ms"] = ns
            if c["kind"] == "loop" and c.get("end_ms", -1) and c["end_ms"] >= 0:
                ne, _ = quantize_cue(c["end_ms"], beats_ms, tol_ms)
                c["end_ms"] = ne
        out.append(c)
    return out, moved


# ------------------------------------------------------------------ AUTHORED layer: merge two sides by identity
def cue_slot(cue):
    """The identity of a cue within a track, for matching two sides:
       * a hot cue is its pad slot (('hot', num));
       * a loop or memory cue has no slot on a CDJ, so it is matched by kind alone and then by position (MATCH_TOL_MS)."""
    if cue["kind"] == "hot":
        return ("hot", int(cue.get("num") or 0))
    return (cue["kind"], None)


def _same_cue(a, b, tol_ms=MATCH_TOL_MS):
    """Do two cues of the same slot refer to the same musical point (within tol)?"""
    return abs(a["start_ms"] - b["start_ms"]) <= tol_ms


def _differs(a, b, tol_ms=MATCH_TOL_MS):
    """What really changed between two cues that are meant to be the same (position / name / colour / loop length)."""
    d = []
    if abs(a["start_ms"] - b["start_ms"]) > tol_ms:
        d.append("position")
    if (a.get("comment") or "") != (b.get("comment") or ""):
        d.append("name")
    ca, cb = a.get("color", -1), b.get("color", -1)
    if ca != cb and not (ca in (-1, None) and cb in (-1, None)):
        d.append("color")
    if a["kind"] == "loop" and b["kind"] == "loop":
        la = (a.get("end_ms", -1) or -1) - a["start_ms"]
        lb = (b.get("end_ms", -1) or -1) - b["start_ms"]
        if abs(la - lb) > tol_ms:
            d.append("length")
    return d


def merge_cues(base, incoming, tol_ms=MATCH_TOL_MS):
    """Merge two AUTHORED cue sets for one track by stable identity (the track is already matched; these are its cues).

    `base` is the library's current cues (the side we keep unless the person decides otherwise); `incoming` is the other
    side (e.g. edits a DJ made on the CDJs at the gig, read back off the USB). The result never duplicates a cue and never
    silently overwrites one:
      * a cue on both sides that agrees      -> kept once (unchanged);
      * a cue on only one side              -> added;
      * the same slot, but a different place / name / colour / loop length -> a CONFLICT, both versions reported, nothing
        chosen for the person.
    Returns dict(merged, conflicts, added_from_incoming, kept, stats). `merged` is the safe auto-merge (unchanged + both
    sides' unique cues); conflicting slots are left as they are in `base` and listed in `conflicts`."""
    base = [dict(c) for c in base if is_authored(c)]
    incoming = [dict(c) for c in incoming if is_authored(c)]
    merged, conflicts, added = [], [], []

    # hot cues: match by pad slot
    base_hot = {int(c.get("num") or 0): c for c in base if c["kind"] == "hot"}
    inc_hot = {int(c.get("num") or 0): c for c in incoming if c["kind"] == "hot"}
    for slot in sorted(set(base_hot) | set(inc_hot)):
        a, b = base_hot.get(slot), inc_hot.get(slot)
        if a and b:
            diff = _differs(a, b, tol_ms)
            if diff:
                conflicts.append(dict(kind="hot", num=slot, changed=diff, base=a, incoming=b))
                merged.append(a)                                   # keep base until the person resolves it
            else:
                merged.append(a)
        elif a:
            merged.append(a)
        else:
            merged.append(b)
            added.append(b)

    # loops + memory cues: no slot, match the closest unused partner by position
    for kind in ("loop", "memory"):
        a_list = [c for c in base if c["kind"] == kind]
        b_list = [c for c in incoming if c["kind"] == kind]
        used = set()
        for a in a_list:
            partner = None
            for j, b in enumerate(b_list):
                if j in used:
                    continue
                if _same_cue(a, b, tol_ms):
                    partner, pj = b, j
                    break
            if partner is not None:
                used.add(pj)
                diff = _differs(a, partner, tol_ms)
                if diff:
                    conflicts.append(dict(kind=kind, num=None, changed=diff, base=a, incoming=partner))
                merged.append(a)
            else:
                merged.append(a)
        for j, b in enumerate(b_list):
            if j not in used:
                merged.append(b)
                added.append(b)

    stats = dict(base=len(base), incoming=len(incoming), merged=len(merged),
                 added=len(added), conflicts=len(conflicts))
    return dict(merged=merged, conflicts=conflicts, added_from_incoming=added, stats=stats)


# ------------------------------------------------------------------ crate / playlist order (authored)
def export_preview(con, track_ids):
    """Predict, BEFORE a stick is written, what will and won't transfer to the CDJs for these tracks -- so the person sees
    "these cues/loops/crates will transfer; these won't" up front instead of finding out in the booth.

    A track's authored cues and beat grid only reach the stick if it has analysis files (the export writes cues into the
    ANLZ; a track with no ANLZ yet carries none). A missing file is not exported at all. This reads the library only; it
    writes nothing. Returns dict(summary, at_risk=[{id,title,reason,cues}]). `reason` is 'unanalyzed' or 'missing'."""
    import pathlib

    from . import db
    rows = [dict(r) for r in con.execute(
        f"select id,title,artist,anlz,missing,path from tracks where id in {db.IN_LIST}", (db.as_list(track_ids),))]
    cue_counts = {}
    for r in con.execute(f"select track_id, count(*) n from cues where track_id in {db.IN_LIST} group by track_id",
                         (db.as_list(track_ids),)):
        cue_counts[r["track_id"]] = r["n"]
    ready = unanalyzed = missing = cues_transfer = cues_at_risk = 0
    at_risk = []
    for r in rows:
        authored = cue_counts.get(r["id"], 0)
        if r["missing"]:
            missing += 1
            at_risk.append(dict(id=r["id"], title=r["title"], reason="missing", cues=authored))
            cues_at_risk += authored
            continue
        has_anlz = bool(r["anlz"]) and (pathlib.Path(r["anlz"]) / "ANLZ0000.DAT").is_file()
        if has_anlz:
            ready += 1
            cues_transfer += authored
        else:
            unanalyzed += 1
            cues_at_risk += authored
            if authored:                                 # a track with no cues loses nothing authored; only its grid waits on analysis
                at_risk.append(dict(id=r["id"], title=r["title"], reason="unanalyzed", cues=authored))
    summary = dict(tracks=len(rows), ready=ready, unanalyzed=unanalyzed, missing=missing,
                   cues_transfer=cues_transfer, cues_at_risk=cues_at_risk, ok=(unanalyzed == 0 and missing == 0))
    return dict(summary=summary, at_risk=at_risk)


def diff_order(base_ids, incoming_ids):
    """Compare two track orders of the same crate (authored). Returns dict(added, removed, reordered) by stable id already
    resolved to whatever the caller keys on (track ids, stable ids, ...)."""
    bset, iset = list(dict.fromkeys(base_ids)), list(dict.fromkeys(incoming_ids))
    bs, is_ = set(bset), set(iset)
    added = [x for x in iset if x not in bs]
    removed = [x for x in bset if x not in is_]
    common_b = [x for x in bset if x in is_]
    common_i = [x for x in iset if x in bs]
    reordered = common_b != common_i
    return dict(added=added, removed=removed, reordered=reordered)
