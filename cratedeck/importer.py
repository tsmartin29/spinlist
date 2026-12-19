"""Importers: Rekordbox master.db (tracks, cues, playlists, analysis) and plain folder scans."""
import os
import pathlib
import shutil
import time

from . import anlz, dates, db, keys, locate
from .msgs import Msg

AUDIO_EXT = {".mp3": 1, ".m4a": 4, ".aac": 4, ".flac": 5, ".wav": 11, ".aif": 12, ".aiff": 12}
# Rekordbox default hot-cue colours by slot (A..H), as written into ANLZ by Rekordbox itself
HOT_DEFAULT_RGB = {1: (255, 0, 23), 2: (0, 196, 255), 3: (51, 255, 0), 4: (77, 0, 255), 5: (0, 255, 48),
                   6: (255, 94, 0), 7: (0, 0, 255), 8: (255, 232, 0)}
COLOR_NAMES = ["", "Pink", "Red", "Orange", "Yellow", "Green", "Aqua", "Blue", "Purple"]
RB_SHARE = pathlib.Path("~/Library/Pioneer/rekordbox/share").expanduser()
RB_MASTER = pathlib.Path("~/Library/Pioneer/rekordbox/master.db").expanduser()


def file_type_for(path):
    return AUDIO_EXT.get(pathlib.Path(path).suffix.lower(), 0)


def _now():
    return time.time()


def _name(x):
    return (x.Name if x is not None else None) or ""


class NoRekordbox(Exception):
    """rekordbox isn't installed or has no library: a plain answer for the person, not a crash."""


def import_rekordbox(con, master_db=None, share=None, progress=None, copy_anlz=True):
    """Import a Rekordbox 6/7 library. Reads a *copy* of master.db; never modifies Rekordbox data."""
    from pyrekordbox import Rekordbox6Database
    import tempfile
    master_db = pathlib.Path(master_db or RB_MASTER)
    share = pathlib.Path(share or RB_SHARE)
    if not master_db.is_file():
        raise NoRekordbox(Msg("No rekordbox library was found on this Mac, so there's nothing to import. "
                              "If you don't use rekordbox, that's fine: click Add folder (or Add music… in the sidebar) to bring in your music.", "import.no_rekordbox"))
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="cratedeck_rb_"))
    shutil.copy2(master_db, tmp / "master.db")
    rb = Rekordbox6Database(path=str(tmp / "master.db"))
    stats = dict(tracks=0, updated=0, skipped=0, cues=0, playlists=0, anlz=0, missing=0)
    idmap = {}
    db_cues = {}
    for q in rb.get_cue().all():
        db_cues.setdefault(str(q.ContentID), []).append(q)
    contents = rb.get_content().all()
    for i, c in enumerate(contents):
        p = c.FolderPath
        if not p or not p.startswith("/") or not c.FileType or file_type_for(p) == 0:
            stats["skipped"] += 1
            continue
        real = locate.existing(p)          # rekordbox may spell a name in the other Unicode form (NFC / NFD) than the drive does
        exists = real is not None
        if exists:
            p = real
        st = os.stat(p) if exists else None
        rating = c.Rating or 0
        rating = round(rating / 51) if rating > 5 else rating
        color = int(c.ColorID) if str(c.ColorID or "").isdigit() else 0
        vals = dict(
            title=c.Title or pathlib.Path(p).stem, artist=_name(c.Artist), remixer=_name(c.Remixer),
            composer=_name(c.Composer) if hasattr(c, "Composer") else "", album=_name(c.Album),
            album_artist="", genre=_name(c.Genre), label=_name(c.Label), mix_name=c.Subtitle or "",
            comment=c.Commnt or "", isrc=c.ISRC or "", year=c.ReleaseYear or 0, track_no=c.TrackNo or 0,
            disc_no=c.DiscNo or 0, bpm=(c.BPM or 0) / 100.0, key=keys.to_camelot(c.Key.ScaleName if c.Key else None),
            duration=float(c.Length or 0), bitrate=c.BitRate or 0, sample_rate=c.SampleRate or 44100,
            bit_depth=c.BitDepth or 16, file_type=file_type_for(p), size=(st.st_size if st else (c.FileSize or 0)),
            mtime=(st.st_mtime if st else 0), rating=rating, color=color, play_count=c.DJPlayCount or 0,
            analyzed=1 if c.AnalysisDataPath else 0,
            rb_id=str(c.ID), missing=0 if exists else 1)
        rb_date = c.StockDate or c.DateCreated or None          # Date Added (dates.py): rekordbox's date first
        row = con.execute("select id from tracks where path=?", (p,)).fetchone()
        if row:
            tid = row["id"]
            sets = ",".join(f"{k}=?" for k in vals)
            con.execute(f"update tracks set {sets}, updated=? where id=?", (*vals.values(), _now(), tid))
            dates.offer(con, tid, rb_date, "rekordbox")        # a stored date is kept unless rekordbox's outranks it
            stats["updated"] += 1
        else:
            vals["date_added"], vals["date_added_source"] = dates.for_new(p, rb_date)
            cols = ",".join(vals)
            cur = con.execute(f"insert into tracks(path,{cols},created,updated) values(?,{','.join('?' * len(vals))},?,?)",
                              (p, *vals.values(), _now(), _now()))
            tid = cur.lastrowid
            stats["tracks"] += 1
        if not exists:
            stats["missing"] += 1
        idmap[str(c.ID)] = tid
        # analysis files
        if c.AnalysisDataPath:
            src_dat = share / c.AnalysisDataPath.lstrip("/")
            if src_dat.exists() and copy_anlz:
                dst = db.HOME / "anlz" / str(tid)
                dst.mkdir(parents=True, exist_ok=True)
                for ext in ("DAT", "EXT", "2EX"):
                    s_ = src_dat.with_suffix("." + ext)
                    if s_.exists():
                        shutil.copy2(s_, dst / f"ANLZ0000.{ext}")
                stats["anlz"] += 1
                con.execute("update tracks set anlz=?, analysis_ver=null where id=?", (str(dst), tid))     # Rekordbox's analysis now: not SpinList's
        # cues (Rekordbox keeps them in master.db; Kind 0=memory, 1-3=hot A-C, 4=load, 5-17=hot D-P)
        con.execute("delete from cues where track_id=?", (tid,))
        for q in db_cues.get(str(c.ID), []):
            k = q.Kind or 0
            if k == 4:
                continue
            slot = 0 if k == 0 else (k if k <= 3 else k - 1)
            end = q.OutMsec if (q.OutMsec or -1) > 0 else -1
            kind = "loop" if end > 0 else ("hot" if slot else "memory")
            rgb = HOT_DEFAULT_RGB.get(slot) if (q.Color in (None, -1, 255) and slot) else None
            col = (rgb[0] << 16 | rgb[1] << 8 | rgb[2]) if rgb else -1
            con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)",
                        (tid, kind, slot, max(q.InMsec or 0, 0), end, col, q.Comment or ""))
            stats["cues"] += 1
        con.flush()                                      # copying analysis files takes time: do not hold the write lock (db.py)
        if progress and i % 200 == 0:
            progress(i, len(contents), Msg("tracks", "import.rekordbox_tracks"))
    # playlists: only rekordbox's own are replaced (rekordbox_playlists remembers which SpinList playlist each rekordbox playlist is).
    # Playlists made in SpinList and Serato crates are never touched. Before 19 Oct 2026 every non-smart playlist was deleted here,
    # hand-made ones included, and rekordbox's smart playlists were added again on every import.
    pls = rb.get_playlist().all()
    plmap = sync_rekordbox_playlists(con, pls)
    songs = rb.get_playlist_songs().all()
    per = {}
    for s in songs:
        per.setdefault(str(s.PlaylistID), []).append(s)
    for rid, pid in plmap.items():
        if con.execute("select is_folder or smart is not null from playlists where id=?", (pid,)).fetchone()[0]:
            continue
        con.execute("delete from playlist_tracks where playlist_id=?", (pid,))
        pos = 0
        for s in sorted(per.get(rid, []), key=lambda x: x.TrackNo or 0):
            tid = idmap.get(str(s.ContentID))
            if tid:
                con.execute("insert or ignore into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", (pid, tid, pos))
                pos += 1
    stats["playlists"] = len(plmap)
    con.commit()
    rb.close()
    shutil.rmtree(tmp, ignore_errors=True)
    return stats


def sync_rekordbox_playlists(con, pls):
    """Create / update / remove SpinList's copies of rekordbox's playlists and folders. Returns {rekordbox id: SpinList playlist id}.
    A library imported before this table existed adopts its playlists by name and kind on the first re-import (no duplicates);
    playlists rekordbox no longer has are removed only if they came from rekordbox."""
    con.execute("create table if not exists rekordbox_playlists(rb_id text primary key, playlist_id integer)")
    alive = {r[0] for r in con.execute("select id from playlists")}
    known = {r[0]: r[1] for r in con.execute("select rb_id, playlist_id from rekordbox_playlists") if r[1] in alive}
    first = not con.execute("select 1 from rekordbox_playlists limit 1").fetchone()
    pool = {}
    if first:
        try:
            serato_ids = {r[0] for r in con.execute("select playlist_id from serato_playlists")}
        except Exception:
            serato_ids = set()
        for r in con.execute("select id, name, is_folder, smart from playlists order by id"):
            if r[0] not in serato_ids:
                pool.setdefault((r[1], bool(r[2]), r[3] is not None), []).append(r[0])
    plmap = {}
    for p in sorted(pls, key=lambda x: (x.Seq or 0)):
        rid = str(p.ID)
        is_folder = 1 if p.Attribute == 1 else 0
        smart = p.SmartList if p.Attribute == 4 else None
        pid = known.get(rid)
        if pid is None and first:
            cands = pool.get((p.Name, bool(is_folder), smart is not None))
            pid = cands.pop(0) if cands else None
        if pid is None:
            pid = con.execute("insert into playlists(name,is_folder,seq,smart) values(?,?,?,?)", (p.Name, is_folder, p.Seq or 0, smart)).lastrowid
        else:
            con.execute("update playlists set name=?, is_folder=?, seq=?, smart=? where id=?", (p.Name, is_folder, p.Seq or 0, smart, pid))
        con.execute("insert or replace into rekordbox_playlists(rb_id, playlist_id) values(?,?)", (rid, pid))
        plmap[rid] = pid
    for p in pls:
        con.execute("update playlists set parent_id=? where id=?", (plmap.get(str(p.ParentID), 0), plmap[str(p.ID)]))
    for rid, pid in known.items():                     # deleted in rekordbox since the last import
        if rid not in plmap:
            con.execute("delete from playlist_tracks where playlist_id=?", (pid,))
            con.execute("delete from playlists where id=?", (pid,))
            con.execute("delete from rekordbox_playlists where rb_id=?", (rid,))
    return plmap


def _audio_under(root):
    root = pathlib.Path(root)
    return [p for p in root.rglob("*") if p.suffix.lower() in AUDIO_EXT and not p.name.startswith(".")
            and not any(part.startswith(".") for part in p.relative_to(root).parts)]


def _add_files(con, files, progress=None, msg=Msg("scan", "import.scan")):
    """Insert the files not yet in the library. Returns (added, unreadable, ids of every file now in the library)."""
    added = unreadable = 0
    ids = []
    for i, p in enumerate(files):
        if progress and i % 25 == 0:
            progress(i, len(files), msg)
        sp = str(p)
        row = con.execute("select id from tracks where path=?", (sp,)).fetchone()
        if row:                                                  # already known: a file that came back is no longer missing or trashed
            con.execute("update tracks set missing=0, trashed=0 where id=?", (row["id"],))
            ids.append(row["id"])
            continue
        try:
            t = read_tags(p)
        except Exception:
            unreadable += 1
            continue
        cols = ",".join(t)
        ids.append(con.execute(f"insert into tracks(path,{cols},created,updated) values(?,{','.join('?' * len(t))},?,?)",
                               (sp, *t.values(), _now(), _now())).lastrowid)
        added += 1
        con.flush()                                              # reading tags takes time: do not hold the write lock (db.py)
    con.commit()
    return added, unreadable, ids


def scan_folder(con, root, progress=None):
    """Add new audio files under `root` (reading tags). Skips macOS resource forks and hidden files."""
    added, unreadable, ids = _add_files(con, _audio_under(root), progress)
    return dict(added=added, skipped=len(ids) - added + unreadable)


def add_paths(con, paths, progress=None):
    """Add any mix of audio files and folders (e.g. dropped from Finder); folders are searched inside.
    Returns the ids of every song dropped, new or already in the library, so the caller can act on all of them."""
    files, ignored = [], 0
    for raw in paths or []:
        p = pathlib.Path(str(raw)).expanduser()
        if p.is_dir():
            files += _audio_under(p)
        elif p.is_file() and p.suffix.lower() in AUDIO_EXT and not p.name.startswith("."):
            files.append(p)
        else:
            ignored += 1
    added, unreadable, ids = _add_files(con, list(dict.fromkeys(files)), progress, Msg("Adding songs", "import.adding_songs"))
    ids = list(dict.fromkeys(ids))
    return dict(added=added, already=len(ids) - added, ignored=ignored + unreadable, ids=ids)


def read_tags(p):
    """Read tags + stream info with tinytag (MIT). Robust for AIFF/WAV ID3, MP4, FLAC, MP3."""
    from tinytag import TinyTag
    p = pathlib.Path(p)
    t = TinyTag.get(str(p))
    st = p.stat()
    other = {k.lower(): (v[0] if isinstance(v, list) and v else v) for k, v in (getattr(t, "other", None) or {}).items()}
    def first(*names):
        for n in names:
            v = other.get(n)
            if v:
                return str(v[0] if isinstance(v, (list, tuple)) else v)
        return ""
    try:
        bpm = float(first("bpm", "tbpm") or 0)
    except ValueError:
        bpm = 0.0
    year = str(t.year or "")[:4]
    ftype = file_type_for(p)
    return dict(
        title=t.title or p.stem, artist=t.artist or "", remixer=first("remixer", "mixartist"), composer=t.composer or "",
        album=t.album or "", album_artist=t.albumartist or "", genre=t.genre or "",
        label=first("label", "organization", "publisher"), mix_name="", comment=t.comment or "", isrc=first("isrc"),
        year=int(year) if year.isdigit() else 0, track_no=int(t.track or 0), disc_no=int(t.disc or 0), bpm=bpm,
        key=keys.to_camelot(first("initial_key", "initialkey", "key")),
        duration=float(t.duration or 0), bitrate=int(round(t.bitrate or 0)), sample_rate=int(t.samplerate or 44100),
        bit_depth=int(t.bitdepth or (16 if ftype in (11, 12, 5) else 0)), file_type=ftype,
        size=st.st_size, mtime=st.st_mtime, **dict(zip(("date_added", "date_added_source"), dates.for_new(p))))
