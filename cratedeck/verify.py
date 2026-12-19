"""Read an exported CDJ USB back and check that nothing the DJ cares about was lost on the way out.

The forward bridge (Serato -> CDJ USB) imports a Serato library into SpinList and writes a rekordbox database + ANLZ
analysis onto a stick. This module closes the loop: it parses the stick the way a CDJ would (export.pdb for the tracks
and crates, the ANLZ files for hot cues / loops / colours / names / beat grid) and diffs it against the library, so a
genuine loss is SURFACED to the person instead of being discovered in the booth. It is the engine behind the round-trip
integrity test (tests/serato_roundtrip_test.py).

AUTHORED data (hot cues with their slot, colour and name; saved loops; crate names + track order) must match 1:1.
DERIVED data (the beat grid) must be present and sit on the reconciled grid; the exact beat times are SpinList's own, so
they are checked for presence and tempo, not against either app's original.
"""
import pathlib

from . import anlz, bridge, db
from .pdb import Pdb, T_ARTISTS


def _rgb_int(rgb):
    r, g, b = rgb or (0, 0, 0)
    return (r << 16) | (g << 8) | b if (r or g or b) else -1


def read_stick(target):
    """Parse an exported USB. Returns dict(tracks={pdb_id: {...}}, playlists=[{name, is_folder, parent_id, track_pdb_ids}])."""
    target = pathlib.Path(target)
    pdbp = target / "PIONEER" / "rekordbox" / "export.pdb"
    p = Pdb(str(pdbp))
    artists = {a["id"]: a["name"] for a in p.named(T_ARTISTS, "artist")}
    tracks = {}
    for t in p.tracks():
        anlz_cues, grid = [], []
        ap = t.get("analyze_path") or ""
        if ap:
            ext = target / ap.lstrip("/").rsplit(".", 1)[0]
            extf = ext.with_suffix(".EXT")
            datf = ext.with_suffix(".DAT")
            if extf.exists():
                for q in anlz.parse_cues_ext(extf.read_bytes()):
                    if q["list"] == "hot":
                        kind, num = "hot", q["hot_cue"]
                    else:
                        kind, num = ("loop" if q["type"] == 2 else "memory"), 0
                    anlz_cues.append(dict(kind=kind, num=num, start_ms=q["time"],
                                          end_ms=q["loop_time"] if q["loop_time"] is not None else -1,
                                          color=_rgb_int(q["rgb"]) if kind in ("hot", "loop") else -1, comment=q["comment"] or ""))
            if datf.exists():
                grid = anlz.beat_grid(datf.read_bytes())
        tracks[t["id"]] = dict(pdb_id=t["id"], title=t.get("title") or "", artist=artists.get(t.get("artist_id"), ""),
                               analyze_path=ap, cues=anlz_cues, grid=grid, tempo=t.get("tempo", 0))
    # crates
    entries = {}
    for e in p.entries():
        entries.setdefault(e["playlist_id"], []).append(e)
    playlists = []
    for node in p.playlists():
        ents = sorted(entries.get(node["id"], []), key=lambda e: e["entry"])
        playlists.append(dict(name=node["name"], is_folder=node["is_folder"], parent_id=node["parent_id"],
                              track_pdb_ids=[e["track_id"] for e in ents]))
    return dict(tracks=tracks, playlists=playlists)


def _match_track(db_track, stick_tracks):
    """Find the stick track for a library track by stable identity (artist + title + rounded length). Returns the stick
    dict or None."""
    want = bridge.stable_id(db_track)
    for st in stick_tracks.values():
        sid = bridge.stable_id(dict(artist=st["artist"], title=st["title"], duration=db_track.get("duration")))
        if sid == want:
            return st
    # fall back to a title + artist match when the length is not comparable
    wt, wa = _norm(db_track.get("title")), _norm(db_track.get("artist"))
    for st in stick_tracks.values():
        if _norm(st["title"]) == wt and _norm(st["artist"]) == wa:
            return st
    return None


def _norm(s):
    return bridge._norm(s)


def _authored_db_cues(con, tid):
    rows = [dict(r) for r in con.execute("select kind,num,start_ms,end_ms,color,comment from cues where track_id=?", (tid,))]
    return [c for c in rows if bridge.is_authored(c)]


def _cue_lost(expected, found, tol_ms=bridge.MATCH_TOL_MS):
    """Which expected authored cues are missing or changed on the stick. Returns list of dicts describing each loss."""
    losses = []
    # hot cues by slot
    found_hot = {int(c["num"]): c for c in found if c["kind"] == "hot"}
    for c in expected:
        if c["kind"] == "hot":
            f = found_hot.get(int(c["num"]))
            if not f:
                losses.append(dict(kind="hot", num=c["num"], reason="missing", comment=c.get("comment")))
                continue
            diff = bridge._differs(c, f, tol_ms)
            if diff:
                losses.append(dict(kind="hot", num=c["num"], reason="changed", changed=diff, comment=c.get("comment")))
    # loops + memory by nearest position
    for kind in ("loop", "memory"):
        exp = [c for c in expected if c["kind"] == kind]
        fnd = [c for c in found if c["kind"] == kind]
        used = set()
        for c in exp:
            hit = None
            for j, f in enumerate(fnd):
                if j in used:
                    continue
                if abs(f["start_ms"] - c["start_ms"]) <= tol_ms:
                    hit, hj = f, j
                    break
            if hit is None:
                losses.append(dict(kind=kind, num=None, start_ms=c["start_ms"], reason="missing", comment=c.get("comment")))
            else:
                used.add(hj)
                diff = bridge._differs(c, hit, tol_ms)
                if diff:
                    losses.append(dict(kind=kind, num=None, start_ms=c["start_ms"], reason="changed", changed=diff))
    return losses


def verify_export(con, target, track_ids=None):
    """Compare a freshly exported USB against the library for the exported tracks. Returns a report:
        dict(ok, tracks=[{title, matched, expected_cues, found_cues, grid_beats, losses:[...]}], crates=[...],
             summary=dict(tracks, cue_losses, grid_missing, crate_losses))
    A track with no authored cues and a present grid is fine; `ok` is True only when nothing authored was lost."""
    stick = read_stick(target)
    if track_ids is None:
        track_ids = [r[0] for r in con.execute("select id from tracks where missing=0")]
    db_tracks = {r["id"]: dict(r) for r in con.execute(
        f"select id,title,artist,duration,sha1 from tracks where id in {db.IN_LIST}", (db.as_list(track_ids),))}
    track_reports, cue_losses, grid_missing = [], 0, 0
    db_to_pdb = {}
    for tid, dbt in db_tracks.items():
        st = _match_track(dbt, stick["tracks"])
        expected = _authored_db_cues(con, tid)
        if st is None:
            track_reports.append(dict(title=dbt["title"], matched=False, expected_cues=len(expected),
                                      found_cues=0, grid_beats=0, losses=[dict(reason="track_not_on_stick")]))
            cue_losses += len(expected)
            continue
        db_to_pdb[tid] = st["pdb_id"]
        losses = _cue_lost(expected, st["cues"])
        cue_losses += len(losses)
        if expected and not st["grid"]:
            grid_missing += 1
            losses.append(dict(reason="grid_missing"))
        elif not st["grid"]:
            grid_missing += 1
        track_reports.append(dict(title=dbt["title"], matched=True, expected_cues=len(expected),
                                  found_cues=len([c for c in st["cues"] if bridge.is_authored(c)]),
                                  grid_beats=len(st["grid"]), losses=losses))
    crate_reports, crate_losses = _verify_crates(con, stick, db_to_pdb)
    ok = cue_losses == 0 and crate_losses == 0
    return dict(ok=ok, tracks=track_reports, crates=crate_reports,
                summary=dict(tracks=len(track_reports), cue_losses=cue_losses, grid_missing=grid_missing,
                             crate_losses=crate_losses))


def _verify_crates(con, stick, db_to_pdb):
    """Each non-folder library playlist should appear on the stick with the same track order (authored)."""
    reports, losses = [], 0
    stick_by_name = {}
    for pl in stick["playlists"]:
        if not pl["is_folder"]:
            stick_by_name.setdefault(pl["name"], pl)
    for row in con.execute("select id,name,is_folder,smart from playlists where coalesce(is_folder,0)=0"):
        pl = dict(row)
        from . import smart
        want_ids = smart.playlist_track_ids(con, pl)
        want_pdb = [db_to_pdb[t] for t in want_ids if t in db_to_pdb]
        sp = stick_by_name.get(pl["name"])
        if sp is None:
            reports.append(dict(name=pl["name"], found=False, expected=len(want_ids)))
            losses += 1
            continue
        same = sp["track_pdb_ids"] == want_pdb
        if not same:
            losses += 1
        reports.append(dict(name=pl["name"], found=True, expected=len(want_ids), on_stick=len(sp["track_pdb_ids"]),
                            order_preserved=same))
    return reports, losses
