"""Reverse sync: bring a gig's CDJ-side cue / loop edits back without clobbering the DJ's library.

After a night the exported USB holds whatever the DJ changed on the CDJs: a hot cue nudged, a new memory cue dropped, a
loop saved. The blunt path (pullback.apply with cues) REPLACES the library's cues with the stick's, which loses anything
the stick doesn't have and silently overwrites the rest. The bridge does the opposite and is what DJs need:
it MERGES the two sides by stable track identity (bridge.merge_cues) -- every cue that agrees is kept once, the ones the
gig introduced are added, and a genuine conflict (same pad moved / renamed / recoloured) is SURFACED for the person to
decide, never overwritten. The merged AUTHORED result is also turned into a Serato Markers2 payload (serato_write) so the
DJ's Serato library can be brought back in step in one move.

Read-only: this builds a plan and the payloads; nothing is written to the library or to any Serato file until the person
applies it (and pullback already takes a snapshot before any write). The reverse direction is gated by features.BRIDGE_WRITEBACK; the forward export by features.BRIDGE_EXPORT.
"""
import pathlib

from . import bridge, db, msgs, newtracks, pullback, serato_write
from .msgs import Msg
from .pdb import Pdb


def _authored(cues):
    return [c for c in cues if bridge.is_authored(c)]


def plan(con, target, track_ids=None):
    """Build a non-destructive merge plan for a USB a DJ played at a gig.

    Returns dict(volume, matched, tracks=[{id, title, added, conflicts, merged, markers2_hex}], summary). Only tracks
    whose stick cues differ from the library appear in `tracks`. `merged` is the safe auto-merge (library + the gig's new
    cues); `conflicts` lists the slots that need a human decision; `markers2_hex` is the Serato Markers2 payload for the
    merged authored cues (hex so it is JSON-safe), ready to write back to Serato once conflicts are resolved."""
    target = str(target)
    st = newtracks.stick_state(con, target)
    if not st["matched"]:
        return msgs.fields("error", Msg("Nothing on this drive matches your library yet.", "pullback.err.no_match"))
    want = set(track_ids) if track_ids is not None else None
    tracks, n_added, n_conf = [], 0, 0
    for tid, v in st["matched"].items():
        if want is not None and tid not in want:
            continue
        if not v.get("anlz"):
            continue
        stick = pullback._stick_cues(target, v["anlz"])
        if stick is None:
            continue
        row = con.execute("select title, artist from tracks where id=?", (tid,)).fetchone()
        name = f'{(row["artist"] + " - ") if row and row["artist"] else ""}{row["title"] if row else tid}'
        lib = [dict(r) for r in con.execute("select kind,num,start_ms,end_ms,color,comment from cues where track_id=?", (tid,))]
        lib_a, stick_a = _authored(lib), _authored(stick)
        if bridge.cue_sig(lib_a) == bridge.cue_sig(stick_a):
            continue                                              # no authored change on this track
        merged = bridge.merge_cues(lib_a, stick_a)
        n_added += merged["stats"]["added"]
        n_conf += merged["stats"]["conflicts"]
        tracks.append(dict(id=tid, title=name, added=merged["stats"]["added"], conflicts=merged["conflicts"],
                           merged=merged["merged"],
                           markers2_hex=serato_write.markers2_for_track(merged["merged"]).hex()))
    return dict(volume=pathlib.Path(target).name, matched=len(st["matched"]), tracks=tracks,
                summary=dict(tracks=len(tracks), added=n_added, conflicts=n_conf))


def snap_authored_to_grid(con, tid, beats_ms, tol_ms=bridge.CUE_TOL_MS):
    """Reconcile the DERIVED layer against SpinList's own analysis for one track: snap its AUTHORED cues onto the given
    (reconciled) grid when they sit within tol_ms of a beat, and never move a cue farther than that -- the DJ's chosen
    musical spot stays put. `beats_ms` is SpinList's own grid (the arbiter between Serato's and rekordbox's). Writes the
    snapped positions and returns dict(moved=[{num, kind, by_ms}], snapped). Derived auto cues are left for the grid to
    rebuild and are not touched here."""
    rows = [dict(r) for r in con.execute("select id,kind,num,start_ms,end_ms,color,comment from cues where track_id=?", (tid,))]
    snapped, moved = bridge.quantize(rows, beats_ms, tol_ms)
    for before, after in zip(rows, snapped):
        if after["start_ms"] != before["start_ms"] or after.get("end_ms", -1) != before.get("end_ms", -1):
            con.execute("update cues set start_ms=?, end_ms=? where id=?",
                        (after["start_ms"], after.get("end_ms", -1), before["id"]))
    con.commit()
    return dict(moved=moved, snapped=sum(1 for b, a in zip(rows, snapped) if a["start_ms"] != b["start_ms"]))


def apply_merge(con, target, track_ids):
    """Write the SAFE merge into the library for the given tracks: the library's cues plus the gig's new cues. Cues that
    are in conflict are left exactly as they are in the library (the person resolves those in the plan first). A snapshot
    is taken before any write so it can be undone. Returns dict(tracks, added)."""
    from . import backup
    backup.snapshot("before-serato-syncback")
    st = newtracks.stick_state(con, target)
    done, added = 0, 0
    for tid in track_ids:
        v = st["matched"].get(tid)
        if not v or not v.get("anlz"):
            continue
        stick = pullback._stick_cues(str(target), v["anlz"])
        if stick is None:
            continue
        lib = [dict(r) for r in con.execute("select kind,num,start_ms,end_ms,color,comment from cues where track_id=?", (tid,))]
        lib_a, stick_a = _authored(lib), _authored(stick)
        merged = bridge.merge_cues(lib_a, stick_a)
        for c in merged["added_from_incoming"]:
            con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)",
                        (tid, c["kind"], c["num"], c["start_ms"], c.get("end_ms", -1), c.get("color", -1), c.get("comment", "")))
            added += 1
        done += 1
    con.commit()
    return dict(tracks=done, added=added)
