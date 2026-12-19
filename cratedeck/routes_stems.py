"""API for stem splitting and "Stems from Your Library" (stems.py, stem_queue.py, splitter.py). Loaded by ext_routes.py.
Everything answers {enabled: false} / an error unless features.STEMS is on (dev flag until ClubSplit is ready)."""
from . import features, history, msgs, removal, stem_queue, stems, splitter
from .msgs import Msg

OFF = dict(enabled=False, **msgs.fields("error", Msg("Stem splitting isn't switched on in this build.", "stems.err.off")))


def _expand(con, ids, playlist_ids):
    out = list(ids or [])
    if playlist_ids:
        from . import exporter
        out += exporter.playlist_track_ids_all(con, playlist_ids)
    return [i for i in dict.fromkeys(out) if isinstance(i, int) and not isinstance(i, bool)]


def get(con, parts, q):
    if parts[:2] != ["api", "stems"]:
        return None
    if not features.STEMS:
        return dict(enabled=False)
    rest = parts[2:]
    if not rest:
        return dict(enabled=True, dir=str(stems.stems_dir(con)), stems=stems.listing(con), queue=stem_queue.status(),
                    backend=splitter.current().info(), kinds=[dict(id=k, label=splitter.LABELS[k]) for k in splitter.KINDS])
    if rest == ["queue"]:
        return stem_queue.status()
    return None


def mutate(con, method, parts, body):
    if parts[:2] != ["api", "stems"]:
        return None
    if not features.STEMS:
        return OFF
    rest = parts[2:]
    try:
        if rest == ["split"]:
            ids = _expand(con, body.get("ids"), body.get("playlists"))
            if not ids:
                return msgs.fields("error", Msg("Select songs or a playlist first.", "stems.err.select_songs"))
            if body.get("dir"):
                stems.set_stems_dir(con, body["dir"])
            return stem_queue.submit(con, ids, body.get("kinds") or [], body.get("format", "wav"), body.get("dir") or None)
        if rest == ["cancel"]:
            return stem_queue.cancel(body.get("id"))
        if rest == ["clear"]:
            return stem_queue.clear_finished()
        if rest == ["options"]:
            return dict(dir=stems.set_stems_dir(con, body.get("dir") or stems.DEFAULT_DIR))
        if rest == ["delete"]:
            # stems only; their files go to the Trash only if they are inside the stems folder (and the person said so)
            mine = stems.stem_ids(con)
            ids = [i for i in (body.get("ids") or []) if i in mine]
            if not ids:
                return msgs.fields("error", Msg("Select stems to delete.", "stems.err.select_stems"))
            trash = body.get("trash_files") is True
            root = stems.known_dirs(con)
            r = removal.remove(con, ids, trash, trash_only_under=root)
            n = r["removed"]
            history.record_removal(Msg(f"Delete {n:,} stem{'s' if n != 1 else ''}", "history.delete_stems", n=n), ids, trash, r["undo"], only_under=root)
            return r
    except (ValueError, removal.RemovalError) as e:
        return msgs.fields("error", e)
    return None
