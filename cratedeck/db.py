"""SpinList library store (SQLite)."""
import json
import os
import pathlib
import sqlite3
import threading
import time

from .msgs import Msg

HOME = pathlib.Path(os.environ.get("CRATEDECK_HOME", "~/Library/Application Support/BoothProof")).expanduser()


def _migrate_legacy_home():
    """One-time move of the pre-rename data folder (Application Support/CrateDeck) to BoothProof."""
    if "CRATEDECK_HOME" in os.environ or HOME.exists():
        return
    legacy = HOME.parent / "CrateDeck"
    if not legacy.is_dir():
        return
    try:
        legacy.rename(HOME)
        dbp = HOME / "library.db"
        if dbp.exists():
            con = sqlite3.connect(str(dbp), timeout=30)
            old, new = str(legacy) + "/", str(HOME) + "/"
            con.execute("update tracks set anlz = ? || substr(anlz, ?) where anlz like ? || '%'",
                        (new, len(old) + 1, old))
            con.commit()
            con.close()
    except Exception:
        pass


_migrate_legacy_home()

SCHEMA = """
create table if not exists tracks(
  id integer primary key,
  path text unique not null,
  title text, artist text, remixer text, composer text, album text, album_artist text,
  genre text, label text, mix_name text, comment text, isrc text,
  year integer default 0, track_no integer default 0, disc_no integer default 0,
  bpm real default 0, key text, duration real default 0,
  bitrate integer default 0, sample_rate integer default 44100, bit_depth integer default 16,
  file_type integer default 0, size integer default 0, mtime real default 0,
  rating integer default 0, color integer default 0, play_count integer default 0,
  energy integer default 0,
  date_added text, analyzed integer default 0, anlz text,
  rb_id text, missing integer default 0, artwork text,
  sha1 text, created real, updated real
);
create index if not exists tracks_artist on tracks(artist);
create index if not exists tracks_title on tracks(title);
create index if not exists tracks_bpm on tracks(bpm);
create index if not exists tracks_key on tracks(key);
create table if not exists cues(
  id integer primary key, track_id integer not null references tracks(id) on delete cascade,
  kind text not null,          -- 'memory' | 'hot' | 'loop'
  num integer default 0,       -- hot cue slot 1..16 (A..P); 0 for memory
  start_ms integer not null, end_ms integer default -1,
  color integer default -1, comment text default ''
);
create index if not exists cues_track on cues(track_id);
create table if not exists playlists(
  id integer primary key, parent_id integer default 0, name text not null,
  is_folder integer default 0, seq integer default 0, smart text
);
create table if not exists playlist_tracks(
  playlist_id integer not null references playlists(id) on delete cascade,
  track_id integer not null references tracks(id) on delete cascade,
  pos integer not null, primary key(playlist_id, pos)
);
create index if not exists pt_track on playlist_tracks(track_id);
create table if not exists tags(track_id integer references tracks(id) on delete cascade, tag text, primary key(track_id, tag));
create table if not exists plays(id integer primary key, track_id integer references tracks(id) on delete set null,
  played_at text, session text, device text);
create table if not exists audit_log(id integer primary key, ts real, action text, summary text, ok integer, detail text);
create table if not exists settings(k text primary key, v text);
create table if not exists usb_manifest(volume text, track_id integer, dev_path text, exported_at real, primary key(volume, track_id));
create table if not exists usb_profiles(id integer primary key, name text unique, volume_uuid text, config text);
"""

_OFF_HALF = "{t}.bpm > 0 and {t}.bpm * 2 <> round({t}.bpm * 2)"
BPM_HALF = f"""
create trigger if not exists bpm_half_insert after insert on tracks when {_OFF_HALF.format(t='new')}
begin update tracks set bpm = round(new.bpm * 2) / 2.0 where id = new.id; end;
create trigger if not exists bpm_half_update after update of bpm on tracks when {_OFF_HALF.format(t='new')}
begin update tracks set bpm = round(new.bpm * 2) / 2.0 where id = new.id; end;
"""

_local = threading.local()

# ---- one writer at a time (22 Oct 2026: "database is locked" during the first missing-file search, while the background grid pass ran)
# SQLite lets one connection write at a time; every other writer waits BUSY_TIMEOUT seconds for it, then fails. The rules every writer follows:
#   1. A write transaction is SHORT. Never keep one open while waiting for slow work (analysing, copying files): commit right after each
#      result. In a loop that is fast per item (reading tags) call con.flush() once per item: it commits once a second. (The pass wrote
#      a track and committed only every 10th: the lock was held for minutes.)
#   2. A write that must happen now goes through retry_locked(): it waits for the lock longer than BUSY_TIMEOUT, and if it never comes
#      free it raises Busy, which a job reports as a plain message with a retry (server.start_job).
BUSY_TIMEOUT = 30           # seconds a statement waits for the write lock (sqlite's busy handler)
LOCK_RETRY_SECONDS = 180    # retry_locked keeps trying this long in all (each try already waits BUSY_TIMEOUT)
FLUSH_AFTER = 1.0           # Connection.flush(): commit a transaction that has been open this long


class Busy(Exception):
    """The library stayed locked by other work for the whole waiting time. Nothing was lost; the person can try again."""

    def __init__(self):
        super().__init__(Msg("SpinList is busy saving other work, so this could not finish. Nothing was lost. Try again in a minute.", "job.db_busy"))


def is_locked(e):
    return isinstance(e, sqlite3.OperationalError) and any(w in str(e).lower() for w in ("locked", "busy"))


def retry_locked(fn, con, progress=None, message=None):
    """Run fn() (writes ending in con.commit()); if the library is locked by another writer, undo this try, wait and run it again, for up
    to LOCK_RETRY_SECONDS. fn must be safe to run again from the start. Raises Busy when the lock never came free. progress(msg): called
    while waiting, so the screen says why nothing moves."""
    end = time.monotonic() + LOCK_RETRY_SECONDS
    while True:
        try:
            return fn()
        except sqlite3.OperationalError as e:
            if not is_locked(e):
                raise
            try:
                con.rollback()
            except sqlite3.Error:
                pass
            if time.monotonic() >= end:
                raise Busy() from e
            if progress and message is not None:
                progress(message)
            time.sleep(0.25)


class Connection(sqlite3.Connection):
    """sqlite3.Connection that remembers when its write transaction began, so a long loop can commit as it goes (flush)."""
    _t0 = None

    def execute(self, *a, **k):
        was = self.in_transaction
        cur = super().execute(*a, **k)
        if self.in_transaction and not was:
            self._t0 = time.monotonic()
        return cur

    def executemany(self, *a, **k):
        was = self.in_transaction
        cur = super().executemany(*a, **k)
        if self.in_transaction and not was:
            self._t0 = time.monotonic()
        return cur

    def commit(self):
        super().commit()
        self._t0 = None

    def rollback(self):
        super().rollback()
        self._t0 = None

    def flush(self, max_age=None):
        """Commit the open transaction if it has been open max_age seconds (default FLUSH_AFTER). Call it once per item in a loop that does
        slow work between writes. Returns True when it committed."""
        if not self.in_transaction:
            return False
        age = time.monotonic() - self._t0 if self._t0 is not None else float("inf")
        if age < (FLUSH_AFTER if max_age is None else max_age):
            return False
        self.commit()
        return True


def connect(path=None):
    path = pathlib.Path(path) if path else HOME / "library.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=BUSY_TIMEOUT, factory=Connection)
    con.row_factory = sqlite3.Row
    con.execute("pragma foreign_keys=on")
    con.execute("pragma journal_mode=wal")
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("pragma table_info(tracks)")}
    if "feat" not in cols:
        con.execute("alter table tracks add column feat text")
    if "trashed" not in cols:
        con.execute("alter table tracks add column trashed integer default 0")
    if "key_user" not in cols:              # 1 = the user typed this key in; analysis never changes it
        con.execute("alter table tracks add column key_user integer default 0")
    added = [c for c in ("bpm_user", "energy_user") if c not in cols]     # 1.1.2: the same for a typed BPM / energy (server.update_track
    for c in added:                                                          # sets them; analysis keeps the value)
        con.execute(f"alter table tracks add column {c} integer default 0")
    if added and "bpm" in cols:                                              # an existing library: mark what was typed before the flags existed
        _backfill_user_flags(con)
    if "date_added_source" not in cols:     # where date_added came from: user / rekordbox / file / added (dates.py)
        con.execute("alter table tracks add column date_added_source text")
    if "analysis_ver" not in cols:          # which SpinList analysis made the track's grid and waveforms (analyze.ANALYSIS_VERSION); null = before 1.0.3 or not SpinList's
        con.execute("alter table tracks add column analysis_ver integer")
    if "grid_sig" not in cols:              # 1.2.0: fingerprint of the automatic grid SpinList last wrote (gridedit.grid_sig); a different grid in the files = the person edited it
        con.execute("alter table tracks add column grid_sig text")
    # Every BPM is on a 0.5 step (9 Oct 2026: 127.66 shows as 127.5). Triggers catch every writer; the update fixes what is
    # already stored. Only the number changes: Rekordbox's beat grids stay exactly where Rekordbox put them.
    from .features import CDJ_EXPORT_V2
    if CDJ_EXPORT_V2:                                    # 1.0.7 left tempos as analysed (features.py)
        con.executescript(BPM_HALF)
        if con.execute(f"select 1 from tracks where {_OFF_HALF.format(t='tracks')} limit 1").fetchone():
            con.execute(f"update tracks set bpm = round(bpm * 2) / 2.0 where {_OFF_HALF.format(t='tracks')}")
            con.commit()
    return con


def _own_grid_bpm(anlz_dir):
    """The tempo of the grid in a track's own analysis files (SpinList's placeholder PPTH; None for Rekordbox's or Serato's), on the
    0.5 step tracks.bpm is kept on. Reads only the chunk headers, the path and the grid."""
    import struct
    from .analyze import PLACEHOLDER
    from .features import CDJ_EXPORT_V2
    try:
        with open(pathlib.Path(anlz_dir) / "ANLZ0000.DAT", "rb") as fh:
            head = fh.read(12)
            if head[:4] != b"PMAI":
                return None
            o, size = struct.unpack(">I", head[4:8])[0], fh.seek(0, 2)
            own, tempos = False, None
            while o + 12 <= size:
                fh.seek(o)
                tag, h, t = fh.read(4), *struct.unpack(">II", fh.read(8))
                if t < 12:
                    return None
                if tag == b"PPTH":
                    n = struct.unpack(">I", fh.read(4))[0]
                    own = fh.read(max(n - 2, 0)).decode("utf-16-be", "ignore") == PLACEHOLDER
                elif tag == b"PQTZ":
                    fh.seek(o + h)
                    raw = fh.read(t - h)
                    tempos = [struct.unpack_from(">HHI", raw, i)[1] for i in range(0, len(raw) - 7, 8)]
                o += t
    except (OSError, struct.error, ValueError):
        return None
    if not own or not tempos:
        return None
    bpm = max(set(tempos), key=tempos.count) / 100.0
    return round(bpm * 2) / 2.0 if CDJ_EXPORT_V2 else bpm


def _backfill_user_flags(con):
    """Once, when bpm_user / energy_user are first added to a library that exists (1.1.2): a BPM or energy typed in before the flags
    existed left no record, so the flag comes from the evidence there is. bpm_user: the stored BPM differs by more than 0.05 from the
    grid in the track's own analysis files (a grid the person edited carries its own BPM, so it matches; Rekordbox's and Serato's
    files are not looked at). energy_user: the stored energy differs from the one the energy pass last gave (feat.energy_auto), OR there is no
    energy_auto at all (the pass only records it from 1.1.2, so a 1.1.1 library has no evidence either way). When unsure the user's
    value is kept, so a re-analysis never overwrites something typed in. Trade-off: an automatic 1.1.1 energy that was never typed also
    gets marked and stops being re-rated by the energy pass (the person can still change it by hand). Only a track whose energy_auto
    equals the stored energy is left free. Returns (bpm flags set, energy flags set)."""
    nb = ne = 0
    for r in con.execute("select id, bpm, energy, feat, anlz from tracks").fetchall():
        if r["bpm"] and r["anlz"]:
            g = _own_grid_bpm(r["anlz"])
            if g is not None and abs(float(r["bpm"]) - g) > 0.05:
                con.execute("update tracks set bpm_user=1 where id=?", (r["id"],))
                nb += 1
        if r["energy"] is not None:
            try:
                auto = json.loads(r["feat"]).get("energy_auto") if r["feat"] else None
            except (ValueError, AttributeError):
                auto = None
            if auto is None or int(r["energy"]) != int(auto):       # no evidence it was automatic: keep it
                con.execute("update tracks set energy_user=1 where id=?", (r["id"],))
                ne += 1
    con.commit()
    return nb, ne


# Any number of ids in ONE SQL parameter (2026-10-18: a 39,500-track playlist hit SQLite's limit of 32,766 "?" per statement):
#     con.execute(f"select * from tracks where id in {db.IN_LIST}", (db.as_list(ids),))
IN_LIST = "(select value from json_each(?))"


def as_list(values):
    """The JSON array json_each() reads: ids (or paths) for an `in {IN_LIST}` clause."""
    return json.dumps(list(values))


def rows(con, sql, args=()):
    return [dict(r) for r in con.execute(sql, args)]


def get_setting(con, k, default=None):
    r = con.execute("select v from settings where k=?", (k,)).fetchone()
    return json.loads(r[0]) if r else default


def set_setting(con, k, v):
    con.execute("insert into settings(k,v) values(?,?) on conflict(k) do update set v=excluded.v", (k, json.dumps(v)))
    con.commit()
