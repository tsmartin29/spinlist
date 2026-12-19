"""1.0.3, once: move the hot cues people set by hand in SpinList's own player on MP3 / AAC tracks onto the CDJ's timeline.

Before 1.0.3 the player played MP3 / AAC on Apple's timeline, which starts later than Rekordbox's and the CDJ's by the file's encoder
priming (analyze.lead_in: about 25 ms on MP3, 48 ms on AAC). A cue set at what you heard therefore sits that much early on a CDJ. This
moves each such cue later by exactly that file's lead, once, keeps every original position, and can be undone in one go.

The library has no "where did this cue come from" column, so a cue is moved only when nothing else can explain it:
  * it is a hot cue with the exact shape the player creates (no name, no colour, not a loop: kind 'hot', comment '', color -1, end -1);
    Rekordbox's cues normally carry a default colour or a name, automatic cues are named "Auto · ...", memory cues and loops can't be
    set in the player;
  * the file is MP3 / AAC with a lead (WAV, AIFF and FLAC have none);
  * it is not in the cue lists stored in the track's analysis files (cues adopted from a USB stick or a Rekordbox export);
  * on a track imported from Rekordbox: Rekordbox's own database is readable, has no cue in that slot, and none of the track's Rekordbox
    cues has its own colour (only those come in without one). Otherwise it may be Rekordbox's and is left alone;
  * "Pull back from a drive" was never used on this library (it brings CDJ cues in with the same shape).
Cues that fit the shape but fail a check are left alone and counted, by reason. It runs before the app serves its first page, so cues
set in the 1.0.3 player (already on the right timeline) are never moved; tracks whose file is missing are frozen by exact cue values
and moved when the file is back.
"""
import json
import os
import pathlib
import time

from . import analyze, anlz, autocue, db, msgs
from .msgs import Msg

KEY = "cue_shift_1.0.3"
NO_COLOUR = (None, -1, 255)            # Rekordbox colour values the importer turns into the pad's default colour


def _sig(c):
    return [c["track_id"], c["kind"], c["num"], int(c["start_ms"]), int(c["end_ms"] if c["end_ms"] is not None else -1),
            c["color"] if c["color"] is not None else -1, c["comment"] or ""]


def _player_shape(c):
    return c["kind"] == "hot" and (c["comment"] or "") == "" and (c["color"] if c["color"] is not None else -1) == -1 and (c["end_ms"] if c["end_ms"] is not None else -1) == -1


def _stored_cues(anlz_dir):
    """Cues inside the track's analysis files (present when the files came from a stick or a Rekordbox export)."""
    out = []
    d = pathlib.Path(anlz_dir or "/nonexistent")
    for name, parse in (("ANLZ0000.EXT", anlz.parse_cues_ext), ("ANLZ0000.DAT", anlz.parse_cues_dat)):
        f = d / name
        if f.exists():
            try:
                out += parse(f.read_bytes())
            except Exception:
                pass
    return out


def rekordbox_cues(master_db=None):
    """{rb_id: [(slot, ms, color)]} for every track Rekordbox has, from a temp copy of Rekordbox's database (read only, like the importer), or None if unreadable."""
    import shutil
    import tempfile
    from . import importer
    master_db = pathlib.Path(master_db or importer.RB_MASTER)
    if not master_db.is_file():
        return None
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="spinlist_rbcues_"))
    try:
        import logging
        logging.getLogger("pyrekordbox").setLevel(logging.ERROR)          # its "no masterPlaylists6.xml" note is expected on a copy
        from pyrekordbox import Rekordbox6Database
        shutil.copy2(master_db, tmp / "master.db")
        rb = Rekordbox6Database(path=str(tmp / "master.db"))
        out = {str(c.ID): [] for c in rb.get_content().all()}          # every track Rekordbox has, with or without cues
        for q in rb.get_cue().all():
            k = q.Kind or 0
            if k == 4:
                continue
            out.setdefault(str(q.ContentID), []).append((0 if k == 0 else (k if k <= 3 else k - 1), max(q.InMsec or 0, 0), q.Color))
        rb.close()
        return out
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _pull_back_used():
    try:
        return any((db.HOME / "backups").glob("*before-pull-back*.db"))
    except OSError:
        return False


def classify(con, rb_cues=None, rb_loader=rekordbox_cues):
    """Every cue in the library, sorted: dict(move=[cue dicts], leave={reason: count}, wait=[cue dicts on missing files]).
    rb_cues: Rekordbox's cues (rekordbox_cues()); loaded through rb_loader only if a track imported from Rekordbox needs it."""
    leave = {}
    move, wait = [], []
    pulled = None
    rb_tried = rb_cues is not None
    tracks = {r["id"]: dict(r) for r in con.execute("select id, path, rb_id, anlz from tracks")}
    for c in [dict(r) for r in con.execute("select * from cues order by track_id, id")]:
        t = tracks.get(c["track_id"])
        why = None
        if t is None:
            why = "track gone"
        elif pathlib.Path(t["path"]).suffix.lower() not in analyze.LEAD_EXT:
            why = "not MP3/AAC (no timing difference)"
        elif (c["comment"] or "").startswith(autocue.PREFIX):
            why = "automatic cue (redone by the re-analysis)"
        elif not _player_shape(c):
            why = "not a cue the player makes (named, coloured, memory cue or loop): Rekordbox, a USB or a CDJ"
        elif any(q["list"] == "hot" and q["hot_cue"] == c["num"] and abs(q["time"] - c["start_ms"]) <= 1 for q in _stored_cues(t["anlz"])):
            why = "in the cue list of the track's analysis files (from a USB or Rekordbox)"
        else:
            if pulled is None:
                pulled = _pull_back_used()
            if pulled:
                why = "unclear: Pull back from a drive was used, so it may be a CDJ cue"
            elif t["rb_id"]:
                if not rb_tried:
                    rb_cues, rb_tried = (rb_loader() if rb_loader else None), True
                mine = rb_cues.get(str(t["rb_id"])) if rb_cues is not None else None
                if rb_cues is None:
                    why = "unclear: imported from Rekordbox and Rekordbox's database can't be read to check"
                elif mine is None:
                    why = "unclear: imported from Rekordbox, but the track is no longer in Rekordbox to check against"
                elif mine is not None and any(s == c["num"] and abs(ms - c["start_ms"]) <= 1 for s, ms, _ in mine):
                    why = "Rekordbox's cue (it is in Rekordbox's database)"
                elif mine is not None and any(s == c["num"] for s, _, _ in mine):
                    why = "unclear: Rekordbox has a different cue on this pad (changed in Rekordbox, or replaced here)"
                elif mine is not None and any(s and col not in NO_COLOUR for s, _, col in mine):
                    why = "unclear: this track's Rekordbox cues have their own colours, so a cue without one may be Rekordbox's"
        if why:
            leave[why] = leave.get(why, 0) + 1
        elif not os.path.exists(t["path"]):
            wait.append(c)
        else:
            move.append(c)
    return dict(move=move, leave=leave, wait=wait)


def _shift(con, rec, cues):
    n = 0
    for c in cues:
        t = con.execute("select path from tracks where id=?", (c["track_id"],)).fetchone()
        lead_ms = analyze.lead_in(t["path"]) * 1000 if t else 0.0
        if lead_ms <= 0:
            continue
        new = int(round(c["start_ms"] + lead_ms))
        cur = con.execute("update cues set start_ms=? where id=? and start_ms=?", (new, c["id"], c["start_ms"]))
        if cur.rowcount:
            rec["items"].append(dict(sig=_sig(c), old_ms=int(c["start_ms"]), new_ms=new, lead_ms=round(lead_ms, 3)))
            n += 1
    return n


def run(con, rb_cues=None, rb_loader=rekordbox_cues):
    """First launch of 1.0.3: move the player's cues, once. Later launches only finish cues whose file was missing (if still unchanged).
    Returns the record. Never raises: on any error the record says so and nothing is retried (cues set later must never move)."""
    rec = db.get_setting(con, KEY, None)
    try:
        if rec is None:
            rec = dict(state="scanning", at=time.time(), items=[], wait=[], left={}, notice=None)
            db.set_setting(con, KEY, rec)
            cl = classify(con, rb_cues, rb_loader)
            rec["left"] = cl["leave"]
            rec["wait"] = [_sig(c) for c in cl["wait"]]
            if cl["move"]:
                from . import backup
                try:
                    backup.snapshot("before-cue-shift")
                except Exception:
                    pass
            _shift(con, rec, cl["move"])
            rec["state"] = "applied"
        elif rec.get("state") == "applied" and rec.get("wait"):
            still = []
            for s in rec["wait"]:
                tid, kind, num, ms, end, color, comment = s
                row = con.execute("select c.*, t.path from cues c join tracks t on t.id=c.track_id where c.track_id=? and c.kind=? and c.num=? and c.start_ms=? "
                                  "and c.end_ms=? and c.color=? and coalesce(c.comment,'')=?", (tid, kind, num, ms, end, color, comment)).fetchone()
                if row is None:
                    continue                                     # changed or deleted since 1.0.3: it's the person's new cue now
                if os.path.exists(row["path"]):
                    if not _shift(con, rec, [dict(row)]):
                        still.append(s)
                else:
                    still.append(s)
            rec["wait"] = still
        else:
            return rec
        if rec["items"] and rec.get("notice") is None:
            rec["notice"] = "pending"
        con.commit()
        db.set_setting(con, KEY, rec)
    except Exception as e:
        con.rollback()
        rec = dict(rec or {}, state="error", error=f"{type(e).__name__}: {e}"[:200], wait=[])
        db.set_setting(con, KEY, rec)
    return rec


def undo(con):
    """Put every moved cue back exactly where it was. A cue changed since it was moved is left as it is now (and counted)."""
    rec = db.get_setting(con, KEY, None)
    if not rec or rec.get("state") != "applied":
        return dict(restored=0, changed_since=0)
    restored = changed = 0
    for it in rec["items"]:
        tid, kind, num, _ms, end, color, comment = it["sig"]
        cur = con.execute("update cues set start_ms=? where id=(select id from cues where track_id=? and kind=? and num=? and start_ms=? and end_ms=? "
                          "and color=? and coalesce(comment,'')=? limit 1)", (it["old_ms"], tid, kind, num, it["new_ms"], end, color, comment))
        if cur.rowcount:
            restored += 1
        else:
            changed += 1
    rec.update(state="undone", undone_at=time.time(), wait=[], notice="seen")
    con.commit()
    db.set_setting(con, KEY, rec)
    return dict(restored=restored, changed_since=changed)


def notice_text(con):
    """The cue part of the 1.0.3 notice, or None (nothing moved, already seen, or undone)."""
    rec = db.get_setting(con, KEY, None)
    if not rec or rec.get("state") != "applied" or rec.get("notice") != "pending" or not rec.get("items"):
        return None
    n = len(rec["items"])
    leads = sorted(round(it["lead_ms"]) for it in rec["items"])
    span = f"{leads[0]} ms" if leads[0] == leads[-1] else f"{leads[0]}–{leads[-1]} ms"
    m = Msg(f"{n:,} cue{'s' if n != 1 else ''} you set on MP3/AAC tracks moved {span} later, to land on the beat on CDJs.", "cueshift.moved", n=n, span=span)
    out = dict(count=n)
    out.update(msgs.fields("text", m))
    out["text"] = m                                    # the Msg itself, so reanalysis.notice() can keep its code
    return out


def undo_available(con):
    """How many moved cues the permanent Undo (Help) can put back: 0 once undone, or when nothing moved."""
    rec = db.get_setting(con, KEY, None)
    return len(rec["items"]) if rec and rec.get("state") == "applied" and rec.get("items") else 0


def mark_seen(con):
    rec = db.get_setting(con, KEY, None)
    if rec and rec.get("notice") == "pending":
        rec["notice"] = "seen"
        db.set_setting(con, KEY, rec)
