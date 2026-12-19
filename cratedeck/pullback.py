"""Pull back from a drive: bring changes made on the drive (on the CDJs, or in Rekordbox) back into the library.

  * cues: hot cues, memory cues and loops saved on the player are read from the drive's analysis files; tracks whose cues differ from your
    library are listed with a before / after, and you choose which to take.
  * play counts: if the drive's count is higher than the library's, the library catches up.
  * ratings: a rating set on the drive replaces the library's.

Nothing is written until the person applies it, and a library snapshot is taken first so it can be undone.
"""
import pathlib

from . import anlz, backup, msgs, newtracks
from .msgs import Msg
from .pdb import Pdb


def _rgb_int(rgb):
    r, g, b = rgb or (0, 0, 0)
    return (r << 16) | (g << 8) | b if (r or g or b) else -1


def _stick_cues(target, anlz_path):
    """Cues stored in the drive's analysis file for one track, as library-style dicts."""
    ext = pathlib.Path(str(target) + anlz_path.rsplit(".", 1)[0] + ".EXT")
    if not ext.exists():
        return None
    out = []
    for q in anlz.parse_cues_ext(ext.read_bytes()):
        if q["list"] == "hot":
            kind, num = "hot", q["hot_cue"]
        else:
            kind, num = ("loop" if q["type"] == 2 else "memory"), 0
        out.append(dict(kind=kind, num=num, start_ms=q["time"], end_ms=q["loop_time"] if q["loop_time"] is not None else -1,
                        color=_rgb_int(q["rgb"]) if kind in ("hot", "loop") else -1, comment=q["comment"] or ""))
    return out


def _sig(cues):
    return sorted((c["kind"], c["num"], int(c["start_ms"])) for c in cues)


def scan(con, target):
    target = str(target)
    st = newtracks.stick_state(con, target)
    if not st["matched"]:
        return msgs.fields("error", Msg("Nothing on this drive matches your library yet.", "pullback.err.no_match"))
    pdb = Pdb(target + "/PIONEER/rekordbox/export.pdb")
    stick = {t["id"]: t for t in pdb.tracks()}
    lib2stick = {v: k for k, v in st["id2lib"].items()}
    plays, ratings, cues = [], [], []
    for tid, v in st["matched"].items():
        row = con.execute("select title, artist, play_count, rating from tracks where id=?", (tid,)).fetchone()
        if not row:
            continue
        name = f'{row["artist"] + " - " if row["artist"] else ""}{row["title"]}'
        s = stick.get(lib2stick.get(tid))
        if s:
            lp, sp = row["play_count"] or 0, s["play_count"] or 0
            if sp > lp:
                plays.append(dict(id=tid, title=name, library=lp, drive=sp))
            lr, sr = row["rating"] or 0, s["rating"] or 0
            if sr and sr != lr:
                ratings.append(dict(id=tid, title=name, library=lr, drive=sr))
        sc = _stick_cues(target, v["anlz"]) if v.get("anlz") else None
        if sc is None:
            continue
        lib = [dict(r) for r in con.execute("select kind,num,start_ms,end_ms,color,comment from cues where track_id=?", (tid,))]
        if _sig(sc) != _sig(lib):
            ls, ss = set(_sig(lib)), set(_sig(sc))
            cues.append(dict(id=tid, title=name, library=len(lib), drive=len(sc), added=len(ss - ls), removed=len(ls - ss),
                             detail=[f'{k} {n or ""} @ {ms / 1000:.2f}s'.replace("  ", " ") for k, n, ms in sorted(ss - ls)[:4]]))
    return dict(volume=pathlib.Path(target).name, matched=len(st["matched"]), stick_tracks=st["stick_tracks"], plays=plays, ratings=ratings, cues=cues)


def apply(con, target, play_ids=None, rating_ids=None, cue_ids=None):
    """Apply the chosen changes. None = nothing for that kind. Returns counts."""
    target = str(target)
    backup.snapshot("before-pull-back")
    st = newtracks.stick_state(con, target)
    pdb = Pdb(target + "/PIONEER/rekordbox/export.pdb")
    stick = {t["id"]: t for t in pdb.tracks()}
    lib2stick = {v: k for k, v in st["id2lib"].items()}
    n = dict(plays=0, ratings=0, cues=0)
    for tid in play_ids or []:
        s = stick.get(lib2stick.get(tid))
        if s:
            con.execute("update tracks set play_count=max(coalesce(play_count,0), ?) where id=?", (s["play_count"] or 0, tid)); n["plays"] += 1
    for tid in rating_ids or []:
        s = stick.get(lib2stick.get(tid))
        if s and s["rating"]:
            con.execute("update tracks set rating=? where id=?", (s["rating"], tid)); n["ratings"] += 1
    for tid in cue_ids or []:
        v = st["matched"].get(tid)
        sc = _stick_cues(target, v["anlz"]) if v and v.get("anlz") else None
        if sc is None:
            continue
        con.execute("delete from cues where track_id=?", (tid,))
        for c in sc:
            con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)",
                        (tid, c["kind"], c["num"], c["start_ms"], c["end_ms"], c["color"], c["comment"]))
        n["cues"] += 1
    con.commit()
    return n
