"""Add songs and playlists to a USB drive by dragging them onto it.

Everything already on the drive stays. Only what you dropped is added (audio copied, analysis written, the database updated), after a
check that there is room and the drive is readable by CDJs. The previous database is backed up first, exactly like a normal export.
"""
import os
import pathlib
import shutil

from . import analyze, db, exporter, msgs, newtracks, usb
from .msgs import Msg


def _expand_playlists(con, playlist_ids):
    """Folders bring their playlists with them. Returns (ids to export incl. folders, leaf playlist ids)."""
    out, leaves, seen = [], [], set()

    def walk(pid):
        if pid in seen:
            return
        seen.add(pid)
        row = con.execute("select id,is_folder from playlists where id=?", (pid,)).fetchone()
        if not row:
            return
        out.append(pid)
        if row["is_folder"]:
            for c in con.execute("select id from playlists where parent_id=? order by seq", (pid,)):
                walk(c["id"])
        else:
            leaves.append(pid)
    for p in playlist_ids or []:
        walk(int(p))
    return out, leaves


def _wanted(con, track_ids, playlist_ids):
    all_pl, leaves = _expand_playlists(con, playlist_ids)
    from_pl = exporter.playlist_track_ids_all(con, leaves) if leaves else []
    ids = list(dict.fromkeys([int(i) for i in (track_ids or [])] + [int(i) for i in from_pl]))
    return ids, all_pl, leaves


def plan(con, target, track_ids=None, playlist_ids=None):
    """What dropping these on the drive would do, without touching it."""
    target = str(target)
    ids, all_pl, leaves = _wanted(con, track_ids, playlist_ids)
    if not ids:
        return msgs.fields("error", Msg("Nothing to add: those playlists are empty.", "usbadd.nothing_to_add"))
    st = newtracks.stick_state(con, target)
    on = set(st["matched"])
    already = [i for i in ids if i in on]
    todo = [i for i in ids if i not in on]
    rows = {r["id"]: dict(r) for r in con.execute(f"select id,title,artist,path,size,missing from tracks where id in {db.IN_LIST}", (db.as_list(ids),))}
    need = 0
    bad = 0
    for i in todo:
        r = rows.get(i)
        if not r or r["missing"] or not os.path.exists(r["path"]):
            bad += 1
            continue
        if not str(r["path"]).startswith(target.rstrip("/") + "/"):        # a song already on this drive is only added to the database, not copied
            need += os.path.getsize(r["path"])
    vol = next((v for v in usb.volumes() if v["path"] == target), {})
    free = vol.get("free") or shutil.disk_usage(target).free
    pre = usb.preflight(con, target, track_ids=[i for i in todo if rows.get(i) and not rows[i]["missing"]], mode="inplace") if todo else dict(blockers=[], warnings=[])
    blockers = list(pre.get("blockers", []))
    if need * 1.02 > free:
        blockers.append(Msg(f"Not enough room: these songs need {need / 1e9:,.1f} GB and the drive has {free / 1e9:,.1f} GB free.", "usbadd.block.no_room",
                            need=f"{need / 1e9:,.1f}", free=f"{free / 1e9:,.1f}", need_bytes=need, free_bytes=free))
    names = [f'{rows[i]["artist"] + " - " if rows[i]["artist"] else ""}{rows[i]["title"]}' for i in todo[:4] if i in rows]
    pls = [r["name"] for r in con.execute(f"select name from playlists where id in {db.IN_LIST}", (db.as_list(leaves),))] if leaves else []
    out = dict(total=len(ids), to_add=len(todo) - bad, already=len(already), missing=bad, need_bytes=need, free=free,
               blockers=blockers, warnings=list(pre.get("warnings", [])), names=names, playlists=pls,
               on_stick=len(on), volume=vol.get("name") or pathlib.Path(target).name)
    msgs.put_list(out, "blockers", out["blockers"])
    msgs.put_list(out, "warnings", out["warnings"])
    return out


def add(con, target, track_ids=None, playlist_ids=None, progress=None, colorway=None, drop_3band=False):
    """Add the dropped songs/playlists to the drive, keeping everything already on it."""
    from .usb import protected_volume                       # never write to a drive that holds a sample library
    why = protected_volume(target)
    if why:
        raise PermissionError(why)
    prog = progress or (lambda *a: None)
    target = str(target)
    ids, all_pl, leaves = _wanted(con, track_ids, playlist_ids)
    adopted = newtracks.adopt_unmatched(con, target)
    st = newtracks.stick_state(con, target)
    on = set(st["matched"])
    chosen, absent = [], 0
    for i in ids:
        if i in on:
            continue
        r = con.execute("select path from tracks where id=? and missing=0", (i,)).fetchone()   # (files already on this drive stay where they are; others are copied)
        if r and os.path.exists(r["path"]) and os.path.getsize(r["path"]) > 0:       # checked against the disk right now
            chosen.append(i)
        else:
            absent += 1
    need = [r[0] for r in con.execute(f"select id from tracks where id in {db.IN_LIST} and (anlz is null or anlz='')", (db.as_list(chosen),))] if chosen else []
    for k, tid in enumerate(need):
        prog(k, len(need), Msg("Analyzing new tracks", "export.analyzing_new"))
        try:
            analyze.analyze_and_store(con, tid, db.HOME)
        except Exception:
            pass
    keep_pls = []
    for sp in st["playlists"]:                                    # the drive's own playlists stay
        row = con.execute("select id from playlists where name=? and is_folder=0 order by id limit 1", (sp["name"],)).fetchone()
        if row:
            keep_pls.append(row["id"])
    playlist_ids_all = list(dict.fromkeys(keep_pls + all_pl))
    track_all = list(dict.fromkeys(list(st["matched"]) + chosen))
    keep_paths = {i: v["dev_path"] for i, v in st["matched"].items()}
    keep_anlz = {i: v["anlz"] for i, v in st["matched"].items() if v.get("anlz")}
    res = exporter.export(con, target, track_ids=track_all, playlist_ids=playlist_ids_all, mode="inplace", progress=prog,
                          keep_paths=keep_paths, keep_anlz=keep_anlz, copy_audio=True, colorway=colorway, drop_3band=drop_3band)
    usb.clean_junk(target)          # as Send to USB does: on FAT/exFAT macOS leaves a "._" file next to each file just written (2026-10-13 QA)
    prog(res["tracks"], res["tracks"], Msg("Verifying", "export.verifying"))
    res["verify"] = usb.verify_export(con, target, deep=False)
    res.update(adopted=adopted, new_tracks=len(chosen), skipped_missing=absent, kept=len(on), unmatched_on_stick=len(st["unmatched"]), playlists_created=len(leaves))
    return res
