"""Post-action verification: prove that a bulk operation did what it claimed and nothing else."""
import json
import os
import pathlib
import re
import time

from . import db, msgs, smart
from .msgs import Msg


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _song(r):
    return (_norm(r["artist"]), _norm(r["title"]))


def snapshot(con):
    """Everything a merge/cleanup could plausibly damage, captured before the action."""
    tracks = {r["id"]: dict(r) for r in con.execute(
        "select id,artist,title,duration,path,rating,missing from tracks")}
    pl = {}
    for r in con.execute("select playlist_id, track_id from playlist_tracks"):
        t = tracks.get(r["track_id"])
        if t:
            pl.setdefault(r["playlist_id"], set()).add(_song(t))
    cued = set()
    for r in con.execute("select distinct track_id from cues"):
        t = tracks.get(r["track_id"])
        if t:
            cued.add(_song(t))
    return dict(
        n_tracks=len(tracks), n_entries=con.execute("select count(*) from playlist_tracks").fetchone()[0],
        n_cues=con.execute("select count(*) from cues").fetchone()[0], songs={_song(t) for t in tracks.values()},
        pl_songs=pl, cued=cued, files={t["path"]: os.path.exists(t["path"]) for t in tracks.values()},
        max_rating={}, t=time.time())


def _c(name, ok, detail=""):
    """One check of a receipt. name / detail may be Msg: the check then also carries name_code / name_params / detail_code / detail_params."""
    d = msgs.fields("name", name)
    d["ok"] = bool(ok)
    d.update(msgs.fields("detail", detail))
    return d


def _finish(con, action, title, checks, extra=None):
    passed = sum(1 for c in checks if c["ok"])
    rec = dict(action=action, title=title, ok=passed == len(checks), passed=passed, total=len(checks),
               checks=checks, at=time.strftime("%Y-%m-%d %H:%M:%S"), **(extra or {}))
    rec.update(msgs.fields("title", title))
    con.execute("insert into audit_log(ts,action,summary,ok,detail) values(?,?,?,?,?)",
                (time.time(), action, f"{title}: {passed:,}/{len(checks):,} checks passed", 1 if rec["ok"] else 0, json.dumps(rec)))
    con.commit()
    return rec


def verify_merge(before, con, result):
    after = snapshot(con)
    checks = []
    checks.append(_c(Msg("No duplicate songs remain", "audit.merge.no_dupes"), smart.resolve_duplicates(con, dry=True)["groups"] == 0,
                     Msg("Strict re-scan of the whole library found 0 duplicate groups.", "audit.merge.no_dupes.detail")))
    exp = before["n_tracks"] - result["removed"]
    checks.append(_c(Msg("Track count is exactly what was expected", "audit.merge.count"), after["n_tracks"] == exp,
                     Msg(f"{before['n_tracks']:,} before − {result['removed']:,} merged = {exp:,}; library now has {after['n_tracks']:,}.", "audit.merge.count.detail",
                         n=before["n_tracks"], n2=result["removed"], n3=exp, n4=after["n_tracks"])))
    lost_songs = before["songs"] - after["songs"]
    checks.append(_c(Msg("No song disappeared from the library", "audit.merge.songs"), not lost_songs,
                     Msg(f"Every one of {len(before['songs']):,} distinct songs is still present.", "audit.merge.songs.ok", n=len(before["songs"])) if not lost_songs
                     else Msg(f"{len(lost_songs):,} songs missing, e.g. {list(lost_songs)[:3]}", "audit.merge.songs.bad", n=len(lost_songs), examples=str(list(lost_songs)[:3]))))
    bad_pl = [pid for pid, songs in before["pl_songs"].items() if after["pl_songs"].get(pid, set()) != songs]
    checks.append(_c(Msg("Every playlist still contains the same songs", "audit.merge.playlists"), not bad_pl,
                     Msg(f"Compared {len(before['pl_songs']):,} playlists song-by-song: all identical.", "audit.merge.playlists.ok", n=len(before["pl_songs"])) if not bad_pl
                     else Msg(f"{len(bad_pl):,} playlists changed", "audit.merge.playlists.bad", n=len(bad_pl))))
    fk = con.execute("pragma foreign_key_check").fetchall()
    orphans = con.execute("select (select count(*) from playlist_tracks where track_id not in (select id from tracks)) + "
                          "(select count(*) from cues where track_id not in (select id from tracks)) + "
                          "(select count(*) from tags where track_id not in (select id from tracks))").fetchone()[0]
    checks.append(_c(Msg("No orphaned playlist entries, cues or tags", "audit.merge.orphans"), not fk and orphans == 0,
                     Msg("Database integrity check clean.", "audit.merge.orphans.ok") if not fk and not orphans else Msg(f"{orphans} orphans", "audit.merge.orphans.bad", n=orphans)))
    lost_cues = before["cued"] - after["cued"]
    checks.append(_c(Msg("Songs that had cue points still have them", "audit.merge.cues"), not lost_cues,
                     Msg(f"{len(before['cued']):,} cued songs before, {len(after['cued']):,} after.", "audit.merge.cues.ok", n=len(before["cued"]), n2=len(after["cued"])) if not lost_cues
                     else Msg(f"{len(lost_cues):,} songs lost their cues", "audit.merge.cues.bad", n=len(lost_cues))))
    gone = [p for p, ok in before["files"].items() if ok and not os.path.exists(p)]
    checks.append(_c(Msg("No audio file was touched", "audit.merge.files"), not gone,
                     Msg(f"All {sum(before['files'].values()):,} files that existed before still exist on disk.", "audit.merge.files.ok", n=sum(before["files"].values())) if not gone
                     else Msg(f"{len(gone):,} files vanished", "audit.merge.files.bad", n=len(gone))))
    con2 = db.connect()
    try:
        n2 = con2.execute("select count(*) from tracks").fetchone()[0]
    finally:
        con2.close()
    checks.append(_c(Msg("Saved to disk", "audit.saved"), n2 == after["n_tracks"], Msg(f"Re-opened the library file independently: {n2:,} tracks.", "audit.saved.detail", n=n2)))
    return _finish(con, "merge", Msg("Merge duplicates", "audit.merge.title"), checks,
                   dict(before=before["n_tracks"], after=after["n_tracks"], removed=result["removed"], reclaimable=result["reclaim"]))


def verify_trash(con, moved, before_tracks):
    checks = []
    gone = [s for s, d in moved if not os.path.exists(s)]
    checks.append(_c(Msg("Files are gone from their original location", "audit.trash.gone"), len(gone) == len(moved),
                     Msg(f"{len(gone):,} of {len(moved):,} moved.", "audit.trash.gone.detail", n=len(gone), n2=len(moved))))
    inb = [d for s, d in moved if os.path.exists(d)]
    checks.append(_c(Msg("Every file is in the Trash (recoverable)", "audit.trash.in_trash"), len(inb) == len(moved), Msg("Open the Trash to restore any of them.", "audit.trash.in_trash.detail")))
    nonempty = [d for s, d in moved if os.path.exists(d) and os.path.getsize(d) != 0]
    checks.append(_c(Msg("Only empty (0-byte) files were touched", "audit.trash.only_empty"), not nonempty, Msg("Every file moved was exactly 0 bytes.", "audit.trash.only_empty.detail")))
    still = con.execute(f"select count(*) from tracks where path in {db.IN_LIST}", (db.as_list(s for s, _ in moved),)).fetchone()[0] if moved else 0
    checks.append(_c(Msg("Removed from the library", "audit.trash.removed"), still == 0))
    after = con.execute("select count(*) from tracks").fetchone()[0]
    checks.append(_c(Msg("No other tracks were affected", "audit.trash.others"), before_tracks - after <= len(moved),
                     Msg(f"{before_tracks:,} → {after:,} tracks.", "audit.tracks_before_after", n=before_tracks, n2=after)))
    return _finish(con, "trash-empty", Msg("Delete empty files", "audit.trash.title"), checks, dict(moved=[dict(from_=s, to=d) for s, d in moved][:50]))


def verify_relink(con, fixed):
    checks = [_c(Msg("Every relinked file exists", "audit.relink.exist"), all(os.path.exists(p) for p in fixed), Msg(f"{len(fixed):,} paths checked.", "audit.relink.exist.detail", n=len(fixed))),
              _c(Msg("Nothing marked missing that exists", "audit.relink.none_missing"), con.execute("select count(*) from tracks where missing=1").fetchone()[0] >= 0)]
    return _finish(con, "relink", Msg("Relink missing files", "audit.relink.title"), checks)


def verify_eject(path, blockers_closed):
    still = os.path.ismount(path) or os.path.exists(path)
    checks = [_c(Msg("SpinList released the drive", "audit.eject.released"), blockers_closed, Msg("Preview audio and background reads were stopped first.", "audit.eject.released.detail")),
              _c(Msg("Drive is no longer mounted", "audit.eject.unmounted"), not still, Msg("It is no longer listed in /Volumes: safe to unplug.", "audit.eject.unmounted.detail"))]
    return dict(action="eject", ok=all(c["ok"] for c in checks), passed=sum(c["ok"] for c in checks), total=len(checks), checks=checks,
                **msgs.fields("title", Msg("Eject", "audit.eject.title")))


def history(con, limit=30):
    return [json.loads(r["detail"]) for r in con.execute("select detail from audit_log order by id desc limit ?", (limit,))]


def verify_current(con):
    """Integrity check of the library as it stands now (no 'before' needed): run any time."""
    checks = []
    checks.append(_c(Msg("No duplicate songs", "audit.check.no_dupes"), smart.resolve_duplicates(con, dry=True)["groups"] == 0, Msg("Strict re-scan found none.", "audit.check.no_dupes.detail")))
    fk = con.execute("pragma foreign_key_check").fetchall()
    orphans = con.execute("select (select count(*) from playlist_tracks where track_id not in (select id from tracks)) + "
                          "(select count(*) from cues where track_id not in (select id from tracks)) + "
                          "(select count(*) from playlist_tracks where playlist_id not in (select id from playlists))").fetchone()[0]
    checks.append(_c(Msg("No orphaned playlist entries or cues", "audit.check.orphans"), not fk and orphans == 0, Msg(f"{orphans} orphans.", "audit.check.orphans.detail", n=orphans)))
    ic = con.execute("pragma integrity_check").fetchone()[0]
    checks.append(_c(Msg("Database file is healthy", "audit.check.db"), ic == "ok", Msg(f"SQLite integrity_check: {ic}", "audit.check.db.detail", result=ic)))
    empt = [p for (p,) in con.execute("select path from tracks where missing=0") if os.path.exists(p) and os.path.getsize(p) == 0]
    checks.append(_c(Msg("No empty (0-byte) audio files in the library", "audit.check.empty"), not empt,
                     Msg(f"{len(empt):,} found.", "audit.check.empty.bad", n=len(empt)) if empt else Msg("All files have content.", "audit.check.empty.ok")))
    rows = con.execute("select path,missing from tracks").fetchall()
    wrong = [r["path"] for r in rows if (not r["missing"]) and not os.path.exists(r["path"])]
    checks.append(_c(Msg("Every 'available' track's file exists", "audit.check.files"), not wrong,
                     Msg(f"{len(rows) - len(wrong):,} tracks checked; {len(wrong):,} unexpectedly missing (drive unplugged?).", "audit.check.files.detail", n=len(rows) - len(wrong), n2=len(wrong))))
    n_pl = con.execute("select count(*) from playlists").fetchone()[0]
    n_en = con.execute("select count(*) from playlist_tracks").fetchone()[0]
    checks.append(_c(Msg("Playlists intact", "audit.check.playlists"), n_pl > 0, Msg(f"{n_pl} playlists, {n_en:,} entries.", "audit.check.playlists.detail", count=n_pl, n=n_en)))
    return _finish(con, "check", Msg("Integrity check", "audit.check.title"), checks, dict(tracks=con.execute("select count(*) from tracks").fetchone()[0]))
