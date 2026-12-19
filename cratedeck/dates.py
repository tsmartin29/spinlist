"""Date Added: one rule, stored once (18 Oct 2026: "make sure tracks show date added as the date added, and this isn't
updated on each export").

The date, in this order:
  (a) rekordbox's date (StockDate, else DateCreated) when the track came from, or is matched in, the rekordbox library;
  (b) otherwise the audio file's creation date (st_birthtime; its modification date when there is none);
  (c) only when neither is known, the day it entered SpinList.
Never the export date. `tracks.date_added_source` says where a date came from: "user" (typed in SpinList: never overwritten),
"rekordbox", "file", "added". Once stored, export, several-stick export, re-analysis, relink / move, re-import and undo never change
it; a duplicate merge keeps the EARLIEST date of the copies; a later rekordbox match may replace only a "file" or "added" date
(rekordbox's own date ranks higher), never a "user" or "rekordbox" one.

migrate(): once, on the first launch of 1.1 (setting "date_added_v1"), with a library snapshot first: tracks whose date is empty
or is just the day a folder scan added them get rekordbox's date (matched by path or rekordbox id) or the file's date."""
import datetime
import os
import time

from . import db

SETTING = "date_added_v1"
RANK = {"user": 4, "rekordbox": 3, "serato": 3, "file": 2, "added": 1, None: 0, "": 0}   # serato added 19 Oct (Serato import)


def ensure_column(con):
    cols = {r[1] for r in con.execute("pragma table_info(tracks)")}
    if "date_added_source" not in cols:
        con.execute("alter table tracks add column date_added_source text")
        con.commit()


def _day(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def today():
    return time.strftime("%Y-%m-%d")


def file_date(path):
    """The audio file's creation date ("YYYY-MM-DD"), its modification date when the file system has none; None if it's gone."""
    try:
        st = os.stat(path)
    except (OSError, TypeError):
        return None
    ts = getattr(st, "st_birthtime", None) or st.st_mtime
    return _day(ts) if ts and ts > 0 else None


def norm(value):
    """rekordbox / user dates to "YYYY-MM-DD" (None when it isn't a date)."""
    if value is None:
        return None
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.strftime("%Y-%m-%d")
    s = str(value).strip()[:10].replace("/", "-")
    try:
        return datetime.date.fromisoformat(s).isoformat()
    except ValueError:
        return None


def for_new(path, rekordbox_date=None):
    """(date, source) for a track entering the library."""
    d = norm(rekordbox_date)
    if d:
        return d, "rekordbox"
    d = file_date(path)
    if d:
        return d, "file"
    return today(), "added"


def offer(con, tid, date, source):
    """Store `date` for a track only when its source ranks higher than the stored one's (or nothing is stored)."""
    date = norm(date)
    if not date:
        return False
    r = con.execute("select date_added, date_added_source from tracks where id=?", (tid,)).fetchone()
    if not r:
        return False
    if r[0] and RANK.get(r[1], 0) >= RANK.get(source, 0):
        return False
    con.execute("update tracks set date_added=?, date_added_source=? where id=?", (date, source, tid))
    return True


def ensure(con, row):
    """The stored date of a track row (a dict); a track that has none gets one now by the rule, stored once."""
    if row.get("date_added"):
        return row["date_added"]
    d, src = for_new(row.get("_orig_path") or row.get("path"))
    con.execute("update tracks set date_added=?, date_added_source=? where id=? and (date_added is null or date_added='')", (d, src, row["id"]))
    con.commit()
    row["date_added"] = d
    return d


def earliest(con, keeper_id, other_ids):
    """Duplicate merge: the kept track takes the earliest date of all the copies (with that date's source)."""
    ids = [keeper_id] + list(other_ids)
    rows = [r for r in con.execute(f"select date_added, date_added_source from tracks where id in {db.IN_LIST}", (db.as_list(ids),)) if norm(r[0])]
    if not rows:
        return None
    d, src = min(rows, key=lambda r: norm(r[0]))
    con.execute("update tracks set date_added=?, date_added_source=? where id=?", (norm(d), src or "file", keeper_id))
    return norm(d)


# ------------------------------------------------------------------ one-time upgrade
def _rekordbox_dates():
    """{path: date} and {rekordbox content id: date} from the rekordbox library on this Mac (read from a copy), or empty."""
    by_path, by_id = {}, {}
    try:
        from . import importer
        import pathlib
        import shutil
        import tempfile
        src = importer.RB_MASTER
        if not pathlib.Path(src).is_file():
            return by_path, by_id
        from pyrekordbox import Rekordbox6Database
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="spinlist_rbdates_"))
        try:
            shutil.copy2(src, tmp / "master.db")
            rb = Rekordbox6Database(path=str(tmp / "master.db"))
            for c in rb.get_content().all():
                d = norm(c.StockDate) or norm(c.DateCreated)
                if d:
                    if c.FolderPath:
                        by_path[c.FolderPath] = d
                    by_id[str(c.ID)] = d
            try:
                rb.close()
            except Exception:
                pass
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    except Exception:
        pass
    return by_path, by_id


def migrate(con, rekordbox=None, force=False):
    """Run once (1.1): fix dates that are empty or only the scan day. Returns counts (also written to the audit log)."""
    ensure_column(con)
    if not force and db.get_setting(con, SETTING, False):
        return None
    rows = con.execute("select id, path, date_added, date_added_source, created, rb_id from tracks").fetchall()
    todo = [r for r in rows if not r["date_added_source"]]
    out = dict(checked=len(todo), rekordbox=0, file=0, kept=0, added=0, snapshot=None)
    if todo:
        from . import backup
        out["snapshot"] = backup.snapshot("before-date-added-fix")
        by_path, by_id = rekordbox if rekordbox is not None else _rekordbox_dates()
        for r in todo:
            stored = norm(r["date_added"])
            scan_day = _day(r["created"]) if r["created"] else None
            rbd = by_path.get(r["path"]) or by_id.get(str(r["rb_id"] or ""))
            if rbd:
                con.execute("update tracks set date_added=?, date_added_source='rekordbox' where id=?", (rbd, r["id"]))
                out["rekordbox"] += 1
            elif not stored or stored == scan_day:
                fd = file_date(r["path"])
                if fd:
                    con.execute("update tracks set date_added=?, date_added_source='file' where id=?", (fd, r["id"]))
                    out["file"] += 1
                else:
                    con.execute("update tracks set date_added=?, date_added_source='added' where id=?", (stored or scan_day or today(), r["id"]))
                    out["added"] += 1
            else:                                   # a date that isn't the scan day: rekordbox's (imported before 1.1) or the stick's
                con.execute("update tracks set date_added=?, date_added_source=? where id=?", (stored, "rekordbox" if r["rb_id"] else "file", r["id"]))
                out["kept"] += 1
    db.set_setting(con, SETTING, True)
    con.commit()
    from . import audit
    audit._finish(con, "date-added-fix", "Date Added fixed", [audit._c("Dates set by the rule", True,
                  f"{out['rekordbox']:,} from rekordbox, {out['file']:,} from the file, {out['kept']:,} kept, {out['added']:,} the day added "
                  f"({out['checked']:,} checked). The library before this is in Library snapshots.")], out)
    print(f"Date Added fix: {out}", flush=True)
    return out
