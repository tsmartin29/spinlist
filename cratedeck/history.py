"""Undo / redo for library edits (Cmd+Z / Shift+Cmd+Z, Edit menu).

What is undoable: playlist and folder changes (new, rename, move, delete with everything inside, adding / removing / reordering
songs, smart-playlist rules), track metadata (title, artist, BPM, key, rating, colour... single or bulk), tags, cues and loops,
artwork, removed tracks (back in the same places of every playlist, files back from the Trash; removal.py), and Sync back from a
drive. Each step stores the rows it touched as they were before and after, so undo and redo are exact and only touch those rows.

The steps live while SpinList runs (up to MAX steps). A new edit clears the redo list, as everywhere on the Mac."""
import threading
import time

from . import msgs, removal
from .msgs import Msg

MAX = 200
_LOCK = threading.RLock()
UNDO, REDO = [], []
USER_FLAGS = {"key": "key_user", "bpm": "bpm_user", "energy": "energy_user"}   # typed value -> the flag that makes analysis keep it
TRACK_COLS_OK = {"title", "artist", "album", "genre", "label", "remixer", "composer", "comment", "mix_name", "year", "rating",
                 "color", "bpm", "bpm_user", "key", "key_user", "energy_user", "date_added", "date_added_source", "energy", "track_no", "album_artist", "isrc", "play_count", "artwork"}
PL_COLS = ("id", "parent_id", "name", "is_folder", "seq", "smart")
CUE_COLS = ("kind", "num", "start_ms", "end_ms", "color", "comment")


def empty_scope():
    return dict(track_cols={}, cues=set(), tags=set(), playlists=set(), entries=set())


def _norm(scope):
    s = empty_scope()
    for k, v in (scope or {}).items():
        if k == "track_cols":
            for tid, cols in v.items():
                s["track_cols"][int(tid)] = sorted({c for c in cols if c in TRACK_COLS_OK})
        else:
            s[k] = {int(x) for x in v}
    s["track_cols"] = {t: c for t, c in s["track_cols"].items() if c}
    return s


def capture(con, scope):
    st = dict(tracks={}, cues={}, tags={}, playlists={}, entries={})
    for tid, cols in scope["track_cols"].items():
        r = con.execute(f"select {','.join(cols)} from tracks where id=?", (tid,)).fetchone()
        st["tracks"][tid] = dict(zip(cols, r)) if r else None
    for tid in scope["cues"]:
        st["cues"][tid] = [dict(zip(CUE_COLS, r)) for r in con.execute(
            f"select {','.join(CUE_COLS)} from cues where track_id=? order by id", (tid,))]
    for tid in scope["tags"]:
        st["tags"][tid] = [r[0] for r in con.execute("select tag from tags where track_id=? order by rowid", (tid,))]
    for pid in scope["playlists"]:
        r = con.execute(f"select {','.join(PL_COLS)} from playlists where id=?", (pid,)).fetchone()
        st["playlists"][pid] = dict(zip(PL_COLS, r)) if r else None
    for pid in scope["entries"]:
        st["entries"][pid] = [r[0] for r in con.execute("select track_id from playlist_tracks where playlist_id=? order by pos", (pid,))]
    return st


def apply(con, scope, st):
    """Put the scope's rows back to state `st` (one transaction)."""
    exists = lambda tid: con.execute("select 1 from tracks where id=?", (tid,)).fetchone() is not None
    with con:
        for tid, vals in st["tracks"].items():
            if vals and exists(tid):
                con.execute(f"update tracks set {','.join(f'{c}=?' for c in vals)}, updated=? where id=?", (*vals.values(), time.time(), tid))
        for tid, rows in st["cues"].items():
            if exists(tid):
                con.execute("delete from cues where track_id=?", (tid,))
                con.executemany(f"insert into cues(track_id,{','.join(CUE_COLS)}) values(?,{','.join('?' * len(CUE_COLS))})",
                                [(tid, *(r[c] for c in CUE_COLS)) for r in rows])
        for tid, tags in st["tags"].items():
            if exists(tid):
                con.execute("delete from tags where track_id=?", (tid,))
                con.executemany("insert or ignore into tags(track_id,tag) values(?,?)", [(tid, t) for t in tags])
        # playlists: rows that should exist are written first (upsert keeps their songs), then rows that shouldn't are deleted
        for pid, row in sorted(st["playlists"].items(), key=lambda kv: (kv[1] or {}).get("parent_id") or 0):
            if row:
                con.execute(f"insert into playlists({','.join(PL_COLS)}) values({','.join('?' * len(PL_COLS))}) "
                            f"on conflict(id) do update set {','.join(f'{c}=excluded.{c}' for c in PL_COLS[1:])}", [row[c] for c in PL_COLS])
        for pid, row in st["playlists"].items():
            if row is None:
                con.execute("delete from playlists where id=?", (pid,))
        for pid, ids in st["entries"].items():
            if not con.execute("select 1 from playlists where id=?", (pid,)).fetchone():
                continue
            con.execute("delete from playlist_tracks where playlist_id=?", (pid,))
            have = [t for t in ids if exists(t)]
            con.executemany("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", [(pid, t, i) for i, t in enumerate(have)])


def _push(entry):
    with _LOCK:
        UNDO.append(entry)
        del UNDO[:-MAX]
        REDO.clear()


def record(con, label, scope, before, after=None):
    """Store a finished edit. `after` defaults to the scope's state now."""
    after = after if after is not None else capture(con, scope)
    if before == after:
        return None
    e = dict(kind="rows", label=label, scope=scope, before=before, after=after, at=time.time())
    _push(e)
    return e


def record_removal(label, ids, trash, token, only_under=None):
    e = dict(kind="remove", label=label, ids=list(ids), trash=bool(trash), token=token, only_under=only_under, at=time.time())
    _push(e)
    return e


def removal_undone_elsewhere(token):
    """The toast's own Undo button reversed a removal: its step moves to the redo list."""
    with _LOCK:
        for i in range(len(UNDO) - 1, -1, -1):
            if UNDO[i].get("kind") == "remove" and UNDO[i].get("token") == token:
                REDO.append(UNDO.pop(i))
                return True
    return False


def state():
    with _LOCK:
        out = dict(can_undo=bool(UNDO), can_redo=bool(REDO), steps=len(UNDO))
        msgs.put(out, "undo", UNDO[-1]["label"] if UNDO else "")
        msgs.put(out, "redo", REDO[-1]["label"] if REDO else "")
        return out


def undo(con):
    with _LOCK:
        if not UNDO:
            return dict(state(), done=None)
        e = UNDO[-1]
        if e["kind"] == "remove":
            r = removal.undo(con, e["token"])
            e["result"] = dict(restored=r["restored"], files_restored=r["files_restored"])
        else:
            apply(con, e["scope"], e["before"])
        REDO.append(UNDO.pop())
        return msgs.put(dict(state()), "done", e["label"])


def redo(con):
    with _LOCK:
        if not REDO:
            return dict(state(), done=None)
        e = REDO[-1]
        if e["kind"] == "remove":
            r = removal.remove(con, e["ids"], e["trash"], e.get("only_under"))
            e["token"] = r["undo"]
        else:
            apply(con, e["scope"], e["after"])
        UNDO.append(REDO.pop())
        return msgs.put(dict(state()), "done", e["label"])


def clear():
    with _LOCK:
        UNDO.clear()
        REDO.clear()


# ------------------------------------------------------------------ which rows a request touches
def playlist_subtree(con, pid):
    out, todo = [], [pid]
    while todo:
        p = todo.pop()
        if p in out:
            continue
        out.append(p)
        todo += [r[0] for r in con.execute("select id from playlists where parent_id=?", (p,))]
    return out


def _fields_label(fields, n=1):
    names = dict(title="title", artist="artist", album="album", genre="genre", label="label", comment="comment", bpm="BPM",
                 key="key", rating="rating", color="colour", energy="energy", year="year", remixer="remixer")
    f = [names.get(k, k.replace("_", " ")) for k in fields]
    what = ", ".join(f[:2]) + ("…" if len(f) > 2 else "")
    shown = list(fields)[:2]                     # the column names, so the window can name them itself
    if n > 1:
        return Msg(f"Edit {what} of {n:,} tracks", "history.edit_many", what=what, n=n, fields=shown, more=len(f) > 2)
    return Msg(f"Edit {what}", "history.edit", what=what, fields=shown, more=len(f) > 2)


def plan_request(con, method, parts, body):
    """(label, scope, on_result) for a mutating API request that changes library rows, else None.
    on_result(result, scope) may add rows the request created (new playlist id) and return the label to use."""
    if len(parts) < 2 or parts[0] != "api" or not isinstance(body, dict):
        return None
    a = parts[1]
    s = empty_scope()
    if a == "track" and method == "PATCH" and len(parts) == 3:
        tid = int(parts[2])
        cols = [k for k in body if k in TRACK_COLS_OK and k not in USER_FLAGS.values() and k != "date_added_source"]
        for k, flag in USER_FLAGS.items():
            if k in cols:
                cols.append(flag)
        if "date_added" in cols:
            cols.append("date_added_source")
        if cols:
            s["track_cols"][tid] = cols
        if "cue_list" in body:
            s["cues"].add(tid)
        if "tags" in body:
            s["tags"].add(tid)
        label = Msg("Edit cues", "history.edit_cues") if "cue_list" in body and not cols else Msg("Edit tags", "history.edit_tags") if "tags" in body and not cols else _fields_label([c for c in cols if c not in USER_FLAGS.values()])
        return label, s, None
    if a == "tracks" and parts[2:] == ["bulk"]:
        ids = [int(i) for i in body.get("ids") or []]
        cols = [k for k in (body.get("set") or {}) if k in TRACK_COLS_OK and k not in USER_FLAGS.values()]
        for k, flag in USER_FLAGS.items():
            if k in cols:
                cols.append(flag)
        for t in ids:
            if cols:
                s["track_cols"][t] = cols
            if body.get("add_tag"):
                s["tags"].add(t)
        label = _fields_label([c for c in cols if c not in USER_FLAGS.values()], len(ids)) if cols else Msg(f"Tag {len(ids):,} track{'s' if len(ids) != 1 else ''}", "history.tag_n", n=len(ids))
        return label, s, None
    if a == "playlists":
        if method == "POST" and len(parts) == 2:
            def created(res, scope):
                pid = int(res["id"])
                scope["playlists"].add(pid)
                scope["entries"].add(pid)
                return Msg("New folder", "history.new_folder") if body.get("folder") else Msg("New playlist", "history.new_playlist")
            return Msg("New playlist", "history.new_playlist"), s, created
        if len(parts) < 3 or not parts[2].isdigit():
            return None
        pid = int(parts[2])
        if method == "PATCH" and len(parts) == 3:
            s["playlists"].add(pid)
            row = con.execute("select is_folder from playlists where id=?", (pid,)).fetchone()
            fol = bool(row and row[0])
            label = (Msg("Rename folder", "history.rename_folder") if fol else Msg("Rename playlist", "history.rename_playlist")) if "name" in body else \
                (Msg("Move folder", "history.move_folder") if fol else Msg("Move playlist", "history.move_playlist")) if "parent_id" in body else Msg("Edit smart playlist", "history.edit_smart")
            return label, s, None
        if method == "DELETE" and len(parts) == 3:
            sub = playlist_subtree(con, pid)
            s["playlists"].update(sub)
            s["entries"].update(sub)
            row = con.execute("select is_folder from playlists where id=?", (pid,)).fetchone()
            return (Msg("Delete folder", "history.delete_folder") if row and row[0] else Msg("Delete playlist", "history.delete_playlist")), s, None
        if parts[3:] == ["tracks"] and method in ("POST", "PUT", "DELETE"):
            s["entries"].add(pid)
            return {"POST": Msg("Add to playlist", "history.add_to_playlist"), "PUT": Msg("Reorder playlist", "history.reorder_playlist"),
                    "DELETE": Msg("Remove from playlist", "history.remove_from_playlist")}[method], s, None
        return None
    if a == "usb" and parts[2:] == ["pull-apply"]:
        for t in body.get("plays") or []:
            s["track_cols"].setdefault(int(t), []).append("play_count")
        for t in body.get("ratings") or []:
            s["track_cols"].setdefault(int(t), []).append("rating")
        for t in body.get("cues") or []:
            s["cues"].add(int(t))
        return Msg("Sync back from drive", "history.sync_back"), s, None
    if a == "setbuilder" and body.get("save"):
        def saved(res, scope):
            if res.get("playlist"):
                scope["playlists"].add(int(res["playlist"]))
                scope["entries"].add(int(res["playlist"]))
            return Msg("Save set as playlist", "history.save_set")
        return Msg("Save set as playlist", "history.save_set"), s, saved
    return None
