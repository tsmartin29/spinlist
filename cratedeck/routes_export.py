"""API for export + library safety (1.1.0): several sticks at once, Auto Eject, Max Compatibility, complete backup / restore,
undo / redo, artwork edits. Loaded by ext_routes.py."""
import pathlib

from . import artwork, backup, compat, db, history, msgs, multiexport, usb
from .msgs import Msg


def _server():
    from . import server
    return server


def _busy_jobs(kinds=("export", "verify", "import", "scan", "analyze")):
    return [j for j in list(_server().JOBS.values()) if j["state"] == "running" and j["kind"] in kinds]


def _cant_read(e):
    """The error answer for a backup archive that can't be opened: the archive's own plain message, else a generic one."""
    return msgs.fields("error", e if isinstance(e, ValueError) else Msg(f"Can't read that backup: {e}", "backup.err.cant_read", error=str(e)))


# ------------------------------------------------------------------ GET
def get(con, parts, q):
    if parts[:1] != ["api"] or len(parts) < 2:
        return None
    a = parts[1]
    if a == "export-options":
        return dict(max_compat=compat.enabled(con), compat_cache=compat.cache_usage(), backup_folder=str(backup.default_dir(con)))
    if a == "history":
        return history.state()
    if a == "full-backups":
        return backup.list_full_backups(con, q.get("folder"))
    if a == "full-backup-info":
        try:
            return backup.inspect(q["path"])
        except Exception as e:
            return _cant_read(e)
    if a == "artwork" and len(parts) == 3 and parts[2].isdigit():
        return artwork.preview(con, int(parts[2]))
    return None


# ------------------------------------------------------------------ POST / PATCH / PUT / DELETE
def mutate(con, method, parts, body):
    if parts[:1] != ["api"] or len(parts) < 2:
        return None
    a, rest = parts[1], parts[2:]
    srv = _server()
    if a == "export-options" and method == "POST":
        if "max_compat" in body:
            compat.set_enabled(con, body["max_compat"] is True)
        if body.get("backup_folder"):
            db.set_setting(con, backup.SETTINGS_KEY, str(pathlib.Path(body["backup_folder"]).expanduser()))
        return get(con, ["api", "export-options"], {})
    if a == "compat" and rest == ["clear-cache"]:
        return dict(removed=compat.clear_cache())
    if a == "usb" and rest == ["preflight-multi"]:
        out = {}
        for t in dict.fromkeys(body.get("targets") or []):
            out[t] = usb.preflight(con, t, playlist_ids=body.get("playlists"), track_ids=body.get("tracks"), mode=body.get("mode", "copy"),
                                   replaces_db=True, max_compat=body.get("max_compat"))
        return dict(results=out)
    if a == "usb" and rest == ["export-multi"]:
        targets = [t for t in dict.fromkeys(body.get("targets") or []) if isinstance(t, str)]
        if not targets:
            return msgs.fields("error", Msg("Pick at least one drive.", "multi.err.pick_drive"))
        for t in targets:
            why = usb.protected_volume(t)
            if why:
                return msgs.fields("error", Msg(pathlib.Path(t).name + ": " + str(why), "usb.protected_named", name=pathlib.Path(t).name,
                                                folder=(msgs.of(why).params.get("folder") if msgs.of(why) else "")))
        sticks = multiexport.plan_sticks(targets)
        opts = {k: body.get(k) for k in ("tracks", "playlists", "mode", "deep", "colorway", "drop_3band", "max_compat", "auto_eject", "name")}
        opts["clean_junk"] = body.get("clean_junk", True)
        opts["mode"] = opts["mode"] or "copy"
        jid = srv.start_job("export", lambda c, p: multiexport.run(c, sticks, opts, p))
        srv.JOBS[jid]["sticks"] = sticks            # the same list the job updates: GET /api/jobs/<id> shows each stick's progress
        return dict(job=jid, sticks=len(sticks))
    if a == "history" and rest in (["undo"], ["redo"]):
        if _busy_jobs(("export", "import", "scan")):
            return msgs.fields("error", Msg("Wait for the export or import to finish, then undo.", "history.err.busy"))
        try:
            r = history.undo(con) if rest == ["undo"] else history.redo(con)
        except Exception as e:
            return dict(msgs.fields("error", Msg(f"Couldn't undo: {e}", "history.err.cant_undo", error=str(e)) if rest[0] == "undo"
                                    else Msg(f"Couldn't redo: {e}", "history.err.cant_redo", error=str(e))), **history.state())
        srv.EMPTY_CACHE.clear()
        return r
    if a == "backup" and rest == ["full"]:
        prefs = body.get("ui_prefs") if isinstance(body.get("ui_prefs"), dict) else {}
        prefs = {k: v for k, v in prefs.items() if isinstance(k, str) and k.startswith("bp_") and isinstance(v, str) and len(v) < 20000}
        folder = body.get("folder") or None
        return dict(job=srv.start_job("verify", lambda c, p: backup.full_backup(c, folder, prefs, srv.VERSION, p)))
    if a == "backup" and rest == ["restore"]:
        if _busy_jobs():
            return msgs.fields("error", Msg("Wait for the export, import or analysis that is running to finish, then restore.", "backup.err.busy_restore"))
        path, parts_ = body.get("path"), body.get("parts")
        try:
            backup.inspect(path)
        except Exception as e:
            return _cant_read(e)

        def work(c, p):
            r = backup.full_restore(c, path, parts_, p)
            history.clear()                            # the steps before a restore no longer describe the library
            return r
        return dict(job=srv.start_job("export", work))
    if a == "backup" and rest == ["reveal"]:                 # show a backup in Finder (only a SpinList backup archive)
        import os
        import subprocess
        f = pathlib.Path(str(body.get("path") or "")).expanduser()
        if f.suffix.lower() != ".zip" or not f.is_file():
            return msgs.fields("error", Msg("That backup isn't there any more.", "backup.err.gone"))
        try:
            backup.inspect(f)
        except Exception:
            return msgs.fields("error", Msg("That file isn't a SpinList backup.", "backup.err.not_backup"))
        if not os.environ.get("BOOTHPROOF_NO_REVEAL"):
            subprocess.run(["open", "-R", str(f)])
        return dict(ok=True)
    if a == "artwork" and method == "POST":
        try:
            return artwork.set_for(con, body.get("ids") or [], artwork.from_request(body))
        except ValueError as e:
            return msgs.fields("error", e)
    return None


# ------------------------------------------------------------------ undo history: record what each edit changed
def before(con, method, parts, body):
    if parts[:1] != ["api"] or len(parts) < 2 or not isinstance(body, dict):
        return None
    a = parts[1]
    if a == "tracks" and parts[2:] == ["remove"] and method == "POST":
        ids = body.get("ids")

        def removed(res):
            if res.get("undo"):
                n = res.get("removed", 0)
                history.record_removal(Msg(f"Delete {n:,} track{'s' if n != 1 else ''}", "history.delete_tracks", n=n), [i for i in ids if isinstance(i, int)], body.get("trash_files") is True, res["undo"])
        return removed
    if a == "tracks" and parts[2:] == ["undo"] and method == "POST":
        token = body.get("token")
        return lambda res: history.removal_undone_elsewhere(token)
    if a == "artwork" and method == "POST":
        s = history.empty_scope()
        for t in body.get("ids") or []:
            if isinstance(t, int) and not isinstance(t, bool):
                s["track_cols"][t] = ["artwork"]
        plan = (Msg("Edit artwork", "history.edit_artwork"), s, None)
    else:
        plan = history.plan_request(con, method, parts, body)
    if not plan:
        return None
    label, scope, on_result = plan
    scope = history._norm(scope)
    before_state = history.capture(con, scope)

    def done(res):
        nonlocal label
        if isinstance(res, dict) and res.get("error"):
            return
        if on_result:
            label = on_result(res, scope) or label
            for pid in scope["playlists"]:
                before_state["playlists"].setdefault(pid, None)     # created by this request: undo deletes it
            for pid in scope["entries"]:
                before_state["entries"].setdefault(pid, [])
        history.record(con, label, scope, before_state)
    return done
