"""Send to several USB sticks at once.

The same playlists/songs go to every chosen stick. Songs that need converting for older players (Max Compatibility) are
converted once, before any stick is written, and every stick copies the same cached WAV. The sticks are then written side by
side (up to MAX_PARALLEL at a time: each stick is its own USB device, so they don't wait on each other), each with its own
progress, its own database backup and Undo, and its own verification. A problem on one stick never stops the others.

Auto Eject: a stick is ejected as soon as it is written AND verified with no problems; a stick with problems stays mounted so
the person can look at it."""
import os
import pathlib
import threading
import time
import traceback

from . import audit, compat, db, exporter, msgs, usb
from .msgs import Msg

MAX_PARALLEL = 4


def _rows(con, track_ids, playlist_ids):
    ids = list(track_ids or [])
    if playlist_ids:
        ids = list(dict.fromkeys(ids + exporter.playlist_track_ids_all(con, playlist_ids)))
    if not ids:
        return []
    return [dict(r) for r in con.execute(f"select * from tracks where id in {db.IN_LIST} and missing=0", (db.as_list(ids),))]


def plan_sticks(targets):
    vols = {v["path"]: v for v in usb.volumes()}
    out = []
    for t in dict.fromkeys(targets or []):
        v = vols.get(t, {})
        out.append(msgs.put(dict(target=t, name=v.get("name") or pathlib.Path(t).name, state="waiting", done=0, total=0,
                                 message="", result=None, verify=None, ejected=None, error=None), "message", Msg("Waiting", "multi.waiting")))
    return out


def export_one(stick, opts):
    """Write, verify and (optionally) eject one stick. Updates `stick` in place as it goes."""
    con = db.connect()

    def prog(i, n, msg=""):
        stick.update(done=i, total=n)
        if msg:                                           # no new text: the previous message (and its code) stays
            msgs.put(stick, "message", msg)

    target = stick["target"]
    try:
        stick.update(state="running")
        msgs.put(stick, "message", Msg("Starting", "multi.starting"))
        why = usb.protected_volume(target)
        if why:
            raise PermissionError(why)
        if not os.path.isdir(target):
            raise FileNotFoundError(Msg(f"{stick['name']} isn't plugged in any more.", "multi.err.unplugged", name=stick["name"]))
        if opts.get("clean_junk", True):
            usb.clean_junk(target)
        res = exporter.export(con, target, track_ids=opts.get("tracks"), playlist_ids=opts.get("playlists"), mode=opts.get("mode", "copy"),
                              progress=prog, device_name=opts.get("name"), colorway=opts.get("colorway") or None,
                              drop_3band=bool(opts.get("drop_3band")), max_compat=opts.get("max_compat"))
        if opts.get("clean_junk", True):
            usb.clean_junk(target)
        stick.update(state="verifying")
        msgs.put(stick, "message", Msg("Verifying", "export.verifying"))
        v = usb.verify_export(con, target, deep=bool(opts.get("deep")), progress=lambda i, n, m="": prog(i, n, Msg("Verifying", "export.verifying")))
        stick.update(result=res, verify=v)
        if opts.get("auto_eject"):
            if v["ok"]:
                stick.update(state="ejecting")
                msgs.put(stick, "message", Msg("Ejecting", "multi.ejecting"))
                r = usb.eject(target)
                stick["ejected"] = msgs.copy(dict(ok=r["ok"], receipt=audit.verify_eject(target, True) if r["ok"] else None,
                                                  blockers=r.get("blockers", [])), r, "message")
            else:
                stick["ejected"] = msgs.put(dict(ok=False), "message", Msg("Not ejected: verification found problems. Check the USB before you unplug it.", "multi.not_ejected"))
        stick.update(state="done", done=1, total=1)
        msgs.put(stick, "message", Msg("Ready", "multi.ready") if v["ok"] else Msg(f"{len(v['problems']):,} problems", "multi.problems", n=len(v["problems"])))
    except exporter.DatabaseMissing as e:
        stick.update(state="error", restore_backup=e.backup)
        msgs.put(stick, "error", e)
        msgs.put(stick, "message", e)
    except (PermissionError, FileNotFoundError, ValueError) as e:
        stick.update(state="error")
        msgs.put(stick, "error", e)
        msgs.put(stick, "message", e)
    except Exception as e:
        traceback.print_exc()
        stick.update(state="error")
        msgs.put(stick, "error", e, f"{type(e).__name__}: ")
        msgs.put(stick, "message", e, f"{type(e).__name__}: ")
    finally:
        con.close()
    return stick


def run(con, sticks, opts, progress=None):
    """Export `opts` (tracks, playlists, mode, colorway, drop_3band, deep, clean_junk, max_compat, auto_eject) to every stick."""
    progress = progress or (lambda *a: None)
    if not sticks:
        raise ValueError(Msg("Pick at least one drive.", "multi.err.pick_drive"))
    exporter.master_db_id(con)                          # one id for this library, made once before the sticks are written side by side
    on = compat.enabled(con) if opts.get("max_compat") is None else bool(opts["max_compat"])
    opts = dict(opts, max_compat=on)
    if on:                                              # convert once; every stick then copies the cached WAV
        rows = _rows(con, opts.get("tracks"), opts.get("playlists"))
        compat.prepare(rows, True, {}, None, lambda i, n, m="": progress(i, n, m))
    sem = threading.Semaphore(MAX_PARALLEL)
    threads = []

    def one(s):
        with sem:
            export_one(s, opts)

    for s in sticks:
        th = threading.Thread(target=one, args=(s,), daemon=True)
        th.start()
        threads.append(th)
    while any(t.is_alive() for t in threads):
        fin = sum(1 for s in sticks if s["state"] in ("done", "error"))
        progress(fin, len(sticks), Msg(f"Writing {len(sticks):,} drives", "multi.writing", n=len(sticks)))
        time.sleep(0.3)
    ok = [s for s in sticks if s["state"] == "done" and s["verify"] and s["verify"]["ok"]]
    progress(len(sticks), len(sticks), Msg("Done", "multi.done"))
    return dict(sticks=sticks, ok=len(ok) == len(sticks), ready=len(ok), total=len(sticks))
