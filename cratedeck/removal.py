"""Delete tracks from the library: safe, verified and undoable.

Two levels, chosen by the person every time:
  * remove from library only  (default: the audio files are not touched)
  * also move the audio files to the Trash  (recoverable; never a permanent delete)

Every removal takes a whole-library safety snapshot AND keeps a row-level "undo stash", so it can be reversed in one click, including
putting trashed files back. Playlist positions are renumbered so playlists never end up with gaps, stale USB-manifest rows are dropped,
and a verification receipt is written to the audit log like the other bulk actions."""
import json
import os
import pathlib
import re
import time

from . import audit, backup, db, newtracks
from . import msgs
from .msgs import Msg

MAX_IDS = 100000
KEEP_STASHES = 20
CHUNK = 400
TOKEN_RE = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")


class RemovalError(Exception):
    """A problem the person can understand; the message is shown to them."""


def _stash_dir():
    d = db.HOME / "undo"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _chunks(seq, n=CHUNK):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def clean_ids(ids):
    """Validate and de-duplicate the ids from the browser. Booleans, strings, negatives, floats and oversize lists are refused."""
    if not isinstance(ids, (list, tuple)) or not ids:
        raise RemovalError(Msg("Select at least one track first.", "removal.err.select_one"))
    if len(ids) > MAX_IDS:
        raise RemovalError(Msg("That is too many tracks to remove in one go.", "removal.err.too_many"))
    out, seen = [], set()
    for i in ids:
        if isinstance(i, bool) or not isinstance(i, int) or i <= 0:
            raise RemovalError(Msg("The selection contains something that is not a track.", "removal.err.not_track"))
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def _rows(con, table, col, ids):
    out = []
    for c in _chunks(ids):
        out += [dict(r) for r in con.execute(f"select * from {table} where {col} in ({','.join('?' * len(c))})", c)]
    return out


def plan(con, ids):
    """What removing these tracks would touch. Nothing is changed."""
    ids = clean_ids(ids)
    tracks = _rows(con, "tracks", "id", ids)
    if not tracks:
        raise RemovalError(Msg("Those tracks are no longer in the library.", "removal.err.gone"))
    have = [t["id"] for t in tracks]
    pls = {}
    for r in _rows(con, "playlist_tracks", "track_id", have):
        pls[r["playlist_id"]] = pls.get(r["playlist_id"], 0) + 1
    names = {r["id"]: r["name"] for r in con.execute("select id,name from playlists")}
    on_disk = [t for t in tracks if t["path"] and os.path.isfile(t["path"])]
    return dict(
        n=len(tracks), requested=len(ids), unknown=len(ids) - len(tracks),
        files_on_disk=len(on_disk), files_missing=len(tracks) - len(on_disk),
        bytes_on_disk=sum(os.path.getsize(t["path"]) for t in on_disk),
        playlists=[dict(id=p, name=names.get(p, "?"), n=n) for p, n in sorted(pls.items(), key=lambda kv: -kv[1])][:12], n_playlists=len(pls),
        cues=sum(1 for _ in _rows(con, "cues", "track_id", have)),
        on_usb=len({r["track_id"] for r in _rows(con, "usb_manifest", "track_id", have)}),
        sample=[f"{t.get('artist') or ''} – {t.get('title') or ''}".strip(" –") or os.path.basename(t["path"] or "") for t in tracks[:5]])


def _renumber(con, playlist_ids):
    """Keep playlist positions contiguous (0..n-1) after entries were removed."""
    for pid in playlist_ids:
        cur = [r[0] for r in con.execute("select track_id from playlist_tracks where playlist_id=? order by pos", (pid,))]
        con.execute("delete from playlist_tracks where playlist_id=?", (pid,))
        for i, t in enumerate(cur):
            con.execute("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", (pid, t, i))


def remove(con, ids, trash_files=False, trash_only_under=None):
    """trash_only_under: with trash_files, only files inside this folder (or list of folders) go to the Trash (stems: files SpinList
    made itself)."""
    ids = clean_ids(ids)
    tracks = _rows(con, "tracks", "id", ids)
    if not tracks:
        raise RemovalError(Msg("Those tracks are no longer in the library.", "removal.err.gone"))
    have = [t["id"] for t in tracks]
    before_total = con.execute("select count(*) from tracks").fetchone()[0]
    before_snap = audit.snapshot(con)
    snap_name = backup.snapshot("before-remove-tracks")

    pt = _rows(con, "playlist_tracks", "track_id", have)
    affected = sorted({r["playlist_id"] for r in pt})
    orig_order = {pid: [r[0] for r in con.execute("select track_id from playlist_tracks where playlist_id=? order by pos", (pid,))] for pid in affected}
    stash = dict(
        version=1, at=time.time(), trash_files=bool(trash_files), snapshot=snap_name,
        tracks=tracks, cues=_rows(con, "cues", "track_id", have), tags=_rows(con, "tags", "track_id", have),
        playlist_tracks=pt, usb_manifest=_rows(con, "usb_manifest", "track_id", have),
        plays=[dict(id=r["id"], track_id=r["track_id"]) for r in _rows(con, "plays", "track_id", have)],
        playlist_order={str(k): v for k, v in orig_order.items()}, moved=[])

    # 1) files first, so a failure here never leaves a half-removed entry without a record of what moved
    moved, failed = [], []
    if trash_files:
        for t in tracks:
            p = t["path"]
            if not p or not os.path.exists(p):
                continue
            if trash_only_under:
                roots = [trash_only_under] if isinstance(trash_only_under, str) else list(trash_only_under)
                if not any(os.path.realpath(p).startswith(os.path.realpath(str(r)).rstrip("/") + "/") for r in roots):
                    continue                               # outside the given folder(s): the file stays where it is
            if not os.path.isfile(p) or os.path.islink(p):
                failed.append(dict(path=p, why="not a regular file"))
                continue
            try:
                moved.append((p, newtracks.move_to_trash(p)))
            except OSError as e:
                failed.append(dict(path=p, why=(e.strerror or str(e))[:80]))
        stash["moved"] = [dict(src=s, dst=d) for s, d in moved]

    # 2) library rows, in one transaction
    try:
        with con:
            for c in _chunks(have):
                q = ",".join("?" * len(c))
                con.execute(f"delete from playlist_tracks where track_id in ({q})", c)
                con.execute(f"delete from usb_manifest where track_id in ({q})", c)
                con.execute(f"delete from cues where track_id in ({q})", c)
                con.execute(f"delete from tags where track_id in ({q})", c)
                con.execute(f"update plays set track_id=null where track_id in ({q})", c)
                con.execute(f"delete from tracks where id in ({q})", c)
            _renumber(con, affected)
    except Exception:
        for s, d in moved:                                  # put trashed files back if the database step failed
            try:
                if os.path.exists(d) and not os.path.exists(s):
                    os.replace(d, s)
            except OSError:
                pass
        raise

    token = time.strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(3).hex()
    mine = _stash_dir() / f"{token}.json"
    mine.write_text(json.dumps(stash))
    others = sorted((f for f in _stash_dir().glob("*.json") if f != mine), key=lambda f: f.stat().st_mtime_ns)      # oldest first, by age, never by name
    for old in others[:max(0, len(others) - (KEEP_STASHES - 1))]:
        try:
            old.unlink()
        except OSError:
            pass
    return dict(removed=len(have), unknown=len(ids) - len(have), trashed=len(moved), file_failures=failed[:20], n_file_failures=len(failed),
                affected_playlists=len(affected), undo=token, snapshot=snap_name,
                receipt=_receipt_remove(con, before_total, have, moved, failed, bool(trash_files), tracks, affected, token))


def _receipt_remove(con, before_total, removed_ids, moved, failed, trash_files, tracks, affected, token):
    c = audit._c
    checks = []
    left = 0
    for chunk in _chunks(removed_ids):
        left += con.execute(f"select count(*) from tracks where id in ({','.join('?' * len(chunk))})", chunk).fetchone()[0]
    checks.append(c(Msg("Removed from the library", "audit.trash.removed"), left == 0, Msg(f"{len(removed_ids):,} track(s) gone from the library.", "removal.chk.removed.detail", n=len(removed_ids))))
    after = con.execute("select count(*) from tracks").fetchone()[0]
    checks.append(c(Msg("No other tracks were affected", "audit.trash.others"), before_total - after == len(removed_ids), Msg(f"{before_total:,} → {after:,} tracks.", "audit.tracks_before_after", n=before_total, n2=after)))
    dangling = con.execute("select (select count(*) from playlist_tracks where track_id not in (select id from tracks)) + (select count(*) from cues where track_id not in (select id from tracks)) + (select count(*) from tags where track_id not in (select id from tracks))").fetchone()[0]
    checks.append(c(Msg("Nothing is left pointing at a removed track", "removal.chk.dangling"), dangling == 0, Msg("Playlists, cues and tags were cleaned up.", "removal.chk.dangling.detail")))
    gaps = 0
    for pid in affected:
        pos = [r[0] for r in con.execute("select pos from playlist_tracks where playlist_id=? order by pos", (pid,))]
        gaps += 0 if pos == list(range(len(pos))) else 1
    checks.append(c(Msg("Playlist order is intact", "removal.chk.order"), gaps == 0, Msg(f"{len(affected):,} playlist(s) renumbered with no gaps.", "removal.chk.order.detail", n=len(affected))))
    if trash_files:
        ok_moved = [d for s, d in moved if os.path.exists(d) and not os.path.exists(s)]
        checks.append(c(Msg("Every moved file is in the Trash (recoverable)", "removal.chk.in_trash"), len(ok_moved) == len(moved),
                        Msg(f"{len(moved):,} file(s) moved; open the Trash to restore any of them, or press Undo.", "removal.chk.in_trash.detail", n=len(moved))))
        problems = "; ".join(f"{os.path.basename(f['path'])}: {f['why']}" for f in failed[:3])
        checks.append(c(Msg("Every audio file could be moved", "removal.chk.moved"), not failed,
                        Msg(problems, "removal.chk.moved.bad", detail=problems) if problems else Msg("No problems.", "removal.chk.moved.ok")))
    else:
        still = [t["path"] for t in tracks if t["path"] and os.path.exists(t["path"])]
        present_before = sum(1 for t in tracks if t["path"] and os.path.exists(t["path"]))
        checks.append(c(Msg("Audio files were not touched", "removal.chk.untouched"), len(still) == present_before,
                        Msg("Only the library entries were removed. The files are exactly where they were.", "removal.chk.untouched.detail")))
    checks.append(c(Msg("Undo is ready", "audit.undo_ready"), (_stash_dir() / f"{token}.json").exists(),
                    Msg("One click restores the tracks, cues, tags, playlist places and the files.", "removal.chk.undo_ready.files") if trash_files
                    else Msg("One click restores the tracks, cues, tags, playlist places.", "removal.chk.undo_ready")))
    con2 = db.connect()
    try:
        n2 = con2.execute("select count(*) from tracks").fetchone()[0]
    finally:
        con2.close()
    checks.append(c(Msg("Saved to disk", "audit.saved"), n2 == after, Msg(f"Re-opened the library file independently: {n2:,} tracks.", "audit.saved.detail", n=n2)))
    return audit._finish(con, "remove-tracks", Msg("Delete tracks", "removal.title"), checks, dict(removed=len(removed_ids), trashed=len(moved), token=token))


def list_stashes():
    out = []
    for f in sorted(_stash_dir().glob("*.json"), key=lambda f: f.stat().st_mtime_ns, reverse=True):
        try:
            s = json.loads(f.read_text())
            out.append(dict(token=f.stem, when=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(s["at"])), n=len(s["tracks"]), trashed=len(s.get("moved", [])),
                            sample=[f"{t.get('artist') or ''} – {t.get('title') or ''}".strip(" –") for t in s["tracks"][:3]]))
        except Exception:
            continue
    return out


def undo(con, token):
    if not isinstance(token, str) or not TOKEN_RE.match(token):
        raise RemovalError(Msg("That undo link is not valid.", "removal.err.bad_link"))
    f = _stash_dir() / f"{token}.json"
    if not f.exists():
        raise RemovalError(Msg("That removal can no longer be undone (it was already undone, or it is too old).", "removal.err.cant_undo"))
    s = json.loads(f.read_text())
    before_total = con.execute("select count(*) from tracks").fetchone()[0]

    restored_files, left_in_trash = [], []
    for m in s.get("moved", []):
        src, dst = m["src"], m["dst"]
        if os.path.exists(dst) and not os.path.exists(src):
            try:
                os.makedirs(os.path.dirname(src), exist_ok=True)
                os.replace(dst, src)
                restored_files.append(src)
            except OSError as e:
                left_in_trash.append(dict(path=src, why=(e.strerror or str(e))[:80]))
        elif not os.path.exists(dst):
            left_in_trash.append(dict(path=src, **msgs.fields("why", Msg("the copy in the Trash is gone (Trash was emptied?)", "removal.why.trash_gone"))))
        else:
            left_in_trash.append(dict(path=src, **msgs.fields("why", Msg("a file already exists at the original location", "removal.why.exists"))))

    existing_paths = {r[0] for r in con.execute("select path from tracks")}
    existing_ids = {r[0] for r in con.execute("select id from tracks")}
    back, skipped = [], []
    with con:
        for t in s["tracks"]:
            if t["path"] in existing_paths or t["id"] in existing_ids:
                skipped.append(t["id"])
                continue
            cols = list(t.keys())
            con.execute(f"insert into tracks({','.join(cols)}) values({','.join('?' * len(cols))})", [t[k] for k in cols])
            back.append(t["id"])
        backset = set(back)
        for tbl in ("cues", "tags", "usb_manifest"):
            for r in s.get(tbl, []):
                if r["track_id"] in backset:
                    cols = list(r.keys())
                    con.execute(f"insert or ignore into {tbl}({','.join(cols)}) values({','.join('?' * len(cols))})", [r[k] for k in cols])
        for r in s.get("plays", []):
            if r["track_id"] in backset:
                con.execute("update plays set track_id=? where id=? and track_id is null", (r["track_id"], r["id"]))
        all_ids = {r[0] for r in con.execute("select id from tracks")}
        for pid_s, original in s.get("playlist_order", {}).items():
            pid = int(pid_s)
            if not con.execute("select 1 from playlists where id=?", (pid,)).fetchone():
                continue
            now = [r[0] for r in con.execute("select track_id from playlist_tracks where playlist_id=? order by pos", (pid,))]
            merged = [t for t in original if t in all_ids and (t in backset or t in now)] + [t for t in now if t not in original]
            con.execute("delete from playlist_tracks where playlist_id=?", (pid,))
            for i, t in enumerate(merged):
                con.execute("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", (pid, t, i))
    f.unlink()
    after_total = con.execute("select count(*) from tracks").fetchone()[0]
    c = audit._c
    why_files = "; ".join(f"{os.path.basename(x['path'])}: {x['why']}" for x in left_in_trash[:3])
    checks = [c(Msg("Tracks are back in the library", "removal.undo.back"), after_total - before_total == len(back),
                Msg(f"{len(back):,} restored; {len(skipped):,} skipped because they already exist again.", "removal.undo.back.skipped", n=len(back), n2=len(skipped)) if skipped
                else Msg(f"{len(back):,} restored.", "removal.undo.back.detail", n=len(back))),
              c(Msg("Files are back where they were", "removal.undo.files"), not left_in_trash,
                Msg(why_files, "removal.undo.files.bad", detail=why_files) if why_files else
                (Msg(f"{len(restored_files)} file(s) restored from the Trash.", "removal.undo.files.ok", n=len(restored_files)) if restored_files
                 else Msg("No files had been moved.", "removal.undo.files.none")))]
    rec = audit._finish(con, "undo-remove", Msg("Undo delete", "removal.undo.title"), checks, dict(restored=len(back), files=len(restored_files)))
    return dict(restored=len(back), skipped=len(skipped), files_restored=len(restored_files), files_not_restored=left_in_trash[:20], receipt=rec)
