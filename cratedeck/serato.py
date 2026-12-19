"""Import a Serato DJ library into SpinList (SpinList 1.1, 19 Oct 2026: "Make it so that SpinList can import a serato library
no problem").

What comes in, read only (Serato's database, crates and the audio files' tags are never written; library files are parsed from copies):
  * every track in ~/Music/_Serato_/database V2 and in the _Serato_ folder at the root of every mounted drive (drive-relative paths):
    title, artist, album, genre, comment, label, composer, remixer, year, BPM, key, track colour, length, and Serato's Date Added
    (dates.py: Serato's date ranks like rekordbox's; a date typed in SpinList is never replaced);
  * crates (Subcrates/*.crate) in Serato's track order, nested crates ("A%%B") as folders; a crate that has sub-crates and tracks of
    its own becomes a folder holding a playlist of the same name. A crate with the same name on several drives becomes one playlist
    (the Mac's library first, then each drive);
  * smart crates (SmartCrates/*.scrate) become smart playlists when every rule has a SpinList equivalent, otherwise a normal playlist
    of what the rules match today, with a note saying why;
  * from each file's Serato tags (serato_tags.py): hot cues 1-8 with position, colour (snapped to the nearest CDJ hot-cue colour) and
    name; saved loops (CDJ memory loops); track colour; BPM lock; the beat grid, as SpinList's grid with a tempo per beat when Serato
    has several markers; Autotags BPM and gain.
Positions are moved onto the CDJ timeline per file (serato_timeline.py, unconfirmed until the real-Serato test).

Grid policy: Serato's grid and cues are the DJ's own, so they are kept as the truth. SpinList's analysis runs only for what is missing
(waveforms, key when Serato has none, energy) in analyze_imported(); its own grid is compared with Serato's and tracks that differ by
more than GRID_WARN_MS are listed (serato_grid_check), never changed. The grid is written into the track's analysis files with
SERATO_PPTH as their path, so the background re-analysis (reanalysis.py) treats them like rekordbox's and never replaces them.

Re-import is safe: tracks are matched by path (also across Unicode normal forms), merged, never duplicated. What the import last wrote
is remembered per track, cue list, grid and playlist (serato_tracks, serato_playlists); anything changed in SpinList since then is
kept and counted, never overwritten. Tracks that were already in SpinList before the first Serato import only get their empty fields
filled, Serato's cues when they have none, and Serato's grid when theirs is SpinList's own unedited analysis.
"""
import colorsys
import hashlib
import json
import os
import pathlib
import time
import unicodedata

from . import analyze, anlz, dates, db, importer, keys, msgs, serato_db, serato_tags, serato_timeline
from .msgs import Msg


SERATO_PPTH = "/Contents/serato-grid.wav"   # analysis files carrying Serato's grid: not SpinList's own (analyze.is_own_analysis)
GRID_WARN_MS = 5.0
SMART_FOLDER = "Serato smart crates"
FIELDS = ("title", "artist", "album", "genre", "comment", "label", "composer", "remixer", "year", "bpm", "key", "color")
CDJ_EXT = set(importer.AUDIO_EXT)

# CDJ / rekordbox hot-cue palette (rekordbox 6's 16 hot-cue colours)
CDJ_HOT = [0xDE44CF, 0xB432FF, 0xAA72FF, 0x6473FF, 0x305AFF, 0x50B4FF, 0x00E0FF, 0x1FA392,
           0x10B176, 0x28E214, 0xA5E116, 0xB4BE04, 0xC3AF04, 0xE0641B, 0xE62828, 0xFF127B]
# SpinList / rekordbox track colours 1-8 by hue: Pink, Red, Orange, Yellow, Green, Aqua, Blue, Purple
TRACK_HUES = {1: 325, 2: 0, 3: 30, 4: 55, 5: 120, 6: 185, 7: 225, 8: 275}

TABLES = """
create table if not exists serato_tracks(
  track_id integer primary key references tracks(id) on delete cascade,
  library text, rel text, imported text, cues_sig text, grid text, grid_sig text, grid_hash text, timeline_case text, shift_ms real,
  bpm_lock integer, autogain real, gain_db real, flips integer default 0, size_hint integer, size_tol integer, length real,
  pre_existing integer default 0, tags_read integer default 0, serato_path text, updated real);
create table if not exists serato_playlists(key text primary key, playlist_id integer, sig text, note text, kind text);
create table if not exists serato_grid_check(track_id integer primary key references tracks(id) on delete cascade, offset_ms real,
  serato_bpm real, our_bpm real, status text, checked_at real, rel_ms real);
"""


class NoSerato(importer.NoRekordbox):
    """No Serato library found: a plain answer, not a crash (server.py shows NoRekordbox messages as they are)."""


def ensure_tables(con):
    con.executescript(TABLES)


# ------------------------------------------------------------------ colours, keys, small helpers
def _lab(rgb):
    r, g, b = [((rgb >> s) & 255) / 255.0 for s in (16, 8, 0)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    x = (0.4124 * lin[0] + 0.3576 * lin[1] + 0.1805 * lin[2]) / 0.95047
    y = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    z = (0.0193 * lin[0] + 0.1192 * lin[1] + 0.9505 * lin[2]) / 1.08883
    f = [t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116 for t in (x, y, z)]
    return 116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])


_CDJ_LAB = [(c, _lab(c)) for c in CDJ_HOT]


def cue_color(rgb):
    """Serato cue colour -> the nearest CDJ hot-cue colour (RGB int), -1 when there is none."""
    if rgb is None or rgb < 0:
        return -1
    L = _lab(rgb)
    return min(_CDJ_LAB, key=lambda c: sum((a - b) ** 2 for a, b in zip(c[1], L)))[0]


def track_color(rgb):
    """Serato track colour -> SpinList colour 1-8 by hue; 0 for none / white / grey / black."""
    if rgb is None or rgb < 0:
        return 0
    r, g, b = [((rgb >> s) & 255) / 255.0 for s in (16, 8, 0)]
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if s < 0.15 or v < 0.15:
        return 0
    deg = h * 360
    return min(TRACK_HUES, key=lambda k: min(abs(deg - TRACK_HUES[k]), 360 - abs(deg - TRACK_HUES[k])))


def to_key(k):
    """Serato's key text ("Am", "F#", "8A", Open Key "1m") -> Camelot, or None."""
    if not k:
        return None
    k = str(k).strip()
    c = keys.to_camelot(k)
    if c:
        return c
    low = k.lower().replace(" ", "")
    if low[-1:] in ("m", "d") and low[:-1].isdigit() and 1 <= int(low[:-1]) <= 12:
        n = (int(low[:-1]) - 1 + 7) % 12 + 1
        return f"{n}{'A' if low[-1] == 'm' else 'B'}"
    return None


def _date(r):
    for k in ("uadd", "tadd"):
        v = r.get(k)
        try:
            ts = int(float(v))
        except (TypeError, ValueError):
            continue
        if ts > 0:
            return time.strftime("%Y-%m-%d", time.localtime(ts))
    return None


def _nfc(p):
    return unicodedata.normalize("NFC", p or "")


def _sha(obj):
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def _same(a, b):
    if a in (None, "") and b in (None, ""):
        return True
    try:
        return abs(float(a) - float(b)) < 1e-6
    except (TypeError, ValueError):
        return str(a) == str(b)


def _empty(v):
    return v is None or v == "" or v == 0


def _year(r):
    for k in ("ttyr", "tyr"):
        s = str(r.get(k) or "")[:4]
        if s.isdigit():
            return int(s)
    return None


def serato_values(r, info):
    """SpinList column values from a database record + the file's tags (None = Serato has nothing for it)."""
    bpm = serato_db.num(r.get("tbpm"))
    if not bpm and info:
        bpm = (info.get("autotags") or {}).get("bpm")
        if not bpm and info.get("grid"):
            bpm = info["grid"][-1].get("bpm")
    col = r.get("ulbl")
    if (col is None or track_color(col) == 0) and info and info.get("color") is not None:
        col = info["color"]
    return dict(title=r.get("tsng") or None, artist=r.get("tart") or None, album=r.get("talb") or None, genre=r.get("tgen") or None,
                comment=r.get("tcom") or None, label=r.get("tlbl") or None, composer=r.get("tcmp") or None, remixer=r.get("trmx") or None,
                year=_year(r), bpm=round(bpm, 2) if bpm else None, key=to_key(r.get("tkey")), color=track_color(col) if col is not None else None)


# ------------------------------------------------------------------ reading everything (cached between scan and import)
_TAGS = {}


def file_tags(path):
    """serato_tags.read(path), cached by (size, mtime); None when the file isn't there or can't be read."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    k = (path, st.st_size, st.st_mtime)
    if k not in _TAGS:
        try:
            _TAGS[k] = serato_tags.read(path)
        except Exception as e:                    # a damaged tag never stops the import
            _TAGS[k] = dict(error=f"{type(e).__name__}: {e}"[:160], cues=[], loops=[], grid=[], autotags={}, color=None, flips=0,
                            bpm_lock=None, conflicts=0, has=[])
        if len(_TAGS) > 200000:
            _TAGS.clear()
    return _TAGS[k]


def _exists(p):
    try:
        return os.path.isfile(p)
    except (OSError, ValueError):
        return False


def load_all(home=None, volumes="/Volumes", libraries=None):
    """Every Serato library found -> list of serato_db.Library (read from copies)."""
    found = libraries if libraries is not None else serato_db.find(home, volumes)
    return [serato_db.load(f, root) for f, root in found]


def collect(libs, only_under=None):
    """Tracks of every library, one per path (the first library that lists a path wins), in library order. only_under: keep just the
    tracks inside that folder (the real-Serato test imports only its own test tracks)."""
    seen, out = set(), []
    pre = _nfc(str(only_under).rstrip("/") + "/") if only_under else None
    for lib in libs:
        for r in lib.tracks:
            k = _nfc(r["path"])
            if k in seen or (pre and not k.startswith(pre)):
                continue
            seen.add(k)
            r["_lib"] = str(lib.folder)
            out.append(r)
    return out


def scan(home=None, volumes="/Volumes", progress=None, libraries=None):
    """What a Serato import would bring in, without changing anything: counts for the 'found' screen."""
    libs = load_all(home, volumes, libraries)
    if not libs:
        raise NoSerato(Msg("No Serato library was found on this Mac or on a connected drive. If your music is on an external drive, "
                           "connect it and try again.", "serato.err.none_found"))
    tracks = collect(libs)
    out = dict(libraries=[dict(folder=str(l.folder), **(msgs.fields("drive", Msg("This Mac", "serato.this_mac")) if l.root == "/" else dict(drive=pathlib.Path(l.root).name)),
                               tracks=len(l.tracks), crates=len(l.crates), smart=len(l.smart)) for l in libs],
               tracks=len(tracks), crates=len({n for l in libs for n in l.crates}), smart=len({n for l in libs for n in l.smart}),
               drives=sum(1 for l in libs if l.root != "/"), cues=0, loops=0, grids=0, missing=0, not_cdj=0)
    for i, r in enumerate(tracks):
        if progress and i % 100 == 0:
            progress(i, len(tracks), Msg("Reading Serato cues and grids", "serato.reading"))
        p = r["path"]
        if pathlib.Path(p).suffix.lower() not in CDJ_EXT:
            out["not_cdj"] += 1
            continue
        if not _exists(p):
            out["missing"] += 1
            continue
        info = file_tags(p)
        if info:
            out["cues"] += len(info["cues"])
            out["loops"] += len(info["loops"])
            out["grids"] += 1 if info["grid"] else 0
    if progress:
        progress(len(tracks), len(tracks), Msg("Done", "multi.done"))
    return out


# ------------------------------------------------------------------ the import
def _track_lookup(con):
    """{path: id}, {NFC path: id}, {NFC path Serato gave a track (also after a re-link in SpinList): id}, {id: path}."""
    exact, norm, spath, byid = {}, {}, {}, {}
    for r in con.execute("select id, path from tracks"):
        exact[r["path"]] = r["id"]
        norm.setdefault(_nfc(r["path"]), r["id"])
        byid[r["id"]] = r["path"]
    try:
        for r in con.execute("select track_id, serato_path from serato_tracks where serato_path is not null"):
            spath.setdefault(_nfc(r[1]), r[0])
    except Exception:
        pass
    return exact, norm, spath, byid


def _cue_rows(info, shift):
    rows = []
    for c in info.get("cues", []):
        n = int(c["index"]) + 1
        if 1 <= n <= 16:
            rows.append(("hot", n, max(int(round(c["ms"] + shift)), 0), -1, cue_color(c.get("rgb")), c.get("name") or ""))
    for l in info.get("loops", []):
        s, e = max(int(round(l["start"] + shift)), 0), max(int(round(l["end"] + shift)), 0)
        if e > s:
            rows.append(("loop", 0, s, e, cue_color(l.get("rgb")), l.get("name") or ""))
    return rows


def cues_sig(con, tid):
    return _sha([tuple(r) for r in con.execute("select kind, num, start_ms, end_ms, color, comment from cues where track_id=? "
                                               "order by kind, num, start_ms, end_ms", (tid,))])


def _put_cues(con, tid, rows):
    con.execute("delete from cues where track_id=?", (tid,))
    con.executemany("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)",
                    [(tid, *r) for r in rows])


def apply_file_tags(con, tid, path, info, st, stats, first_time):
    """Cues, loops, grid, BPM lock and gain from one file's Serato tags, respecting edits made in SpinList. `st` = serato_tracks row."""
    case = serato_timeline.case_of(path)
    shift = serato_timeline.shift_for(case, path)
    rows = _cue_rows(info, shift)
    stored = cues_sig(con, tid)
    has_cues = con.execute("select 1 from cues where track_id=? limit 1", (tid,)).fetchone() is not None
    if st is not None and st["tags_read"]:
        mine = stored == st["cues_sig"]                       # the cue list is still what the last import wrote
    elif st is not None and st["pre_existing"]:
        mine = not has_cues                                   # in SpinList before Serato: only a track without cues gets Serato's
    else:
        mine = True
    current = sorted(tuple(r) for r in con.execute("select kind, num, start_ms, end_ms, color, comment from cues where track_id=?", (tid,)))
    if not mine and rows and all(c[5].startswith("Auto") for c in current):
        mine = True                                           # only SpinList's automatic cues: the DJ's Serato cues win
    new_sig = st["cues_sig"] if st is not None else None
    if mine:
        if sorted(rows) != current:
            _put_cues(con, tid, rows)
        stats["cues"] += sum(1 for r in rows if r[0] == "hot")
        stats["loops"] += sum(1 for r in rows if r[0] == "loop")
        new_sig = cues_sig(con, tid)
    elif rows and sorted(rows) != current:
        stats["kept_cues"] += 1
    stats["flips"] += info.get("flips", 0)
    stats["conflicts"] += info.get("conflicts", 0)
    grid = info.get("grid") or []
    if grid:
        stats["grids"] += 1
        if len(grid) > 1:
            stats["tempo_maps"] += 1
    at = info.get("autotags") or {}
    con.execute("""update serato_tracks set cues_sig=?, grid=?, grid_sig=?, timeline_case=?, shift_ms=?, bpm_lock=?, autogain=?, gain_db=?,
                   flips=?, tags_read=1 where track_id=?""",
                (new_sig, json.dumps(grid) if grid else None, _sha([grid, shift]) if grid else None, case, shift,
                 None if info.get("bpm_lock") is None else int(info["bpm_lock"]), at.get("autogain"), at.get("gain_db"), info.get("flips", 0), tid))
    if grid:
        refresh_grid(con, tid, stats)


def import_serato(con, home=None, volumes="/Volumes", progress=None, libraries=None, only_under=None):
    """Import (or re-import) every Serato library found. Returns counts for the summary screen."""
    ensure_tables(con)
    dates.ensure_column(con)
    libs = load_all(home, volumes, libraries)
    if not libs:
        raise NoSerato(Msg("No Serato library was found on this Mac or on a connected drive. If your music is on an external drive, "
                           "connect it and try again.", "serato.err.none_found"))
    stats = dict(libraries=len(libs), drives=sum(1 for l in libs if l.root != "/"), tracks=0, merged=0, missing=0, not_cdj=0, cues=0,
                 loops=0, grids=0, tempo_maps=0, crates=0, smart_live=0, smart_fixed=0, kept_fields=0, kept_cues=0, kept_grids=0,
                 kept_playlists=0, kept_deleted=0, flips=0, conflicts=0, unreadable=0, errors=[e for l in libs for e in l.errors][:20],
                 notes=[], not_cdj_files=[])
    tracks = collect(libs, only_under)
    exact, norm, spath, byid = _track_lookup(con)
    st_rows = {r["track_id"]: r for r in con.execute("select * from serato_tracks")}
    idmap = {}                                                    # NFC path -> SpinList id
    now = time.time()
    for i, r in enumerate(tracks):
        if progress and i % 100 == 0:
            progress(i, len(tracks), Msg("Importing Serato tracks", "serato.importing"))
        p = r["path"]
        ext = pathlib.Path(p).suffix.lower()
        if ext not in CDJ_EXT:                                    # e.g. Ogg: Serato plays it, CDJs don't
            stats["not_cdj"] += 1
            if len(stats["not_cdj_files"]) < 50:
                stats["not_cdj_files"].append(p)
            continue
        tid = exact.get(p) or norm.get(_nfc(p))
        fp = p
        if tid is None and spath.get(_nfc(p)) in byid:            # re-linked in SpinList: the file is where SpinList points now
            tid = spath[_nfc(p)]
            fp = byid[tid]
        exists = _exists(fp)
        info = file_tags(fp) if exists else None
        if info and info.get("error"):
            stats["unreadable"] += 1
        sv = serato_values(r, info)
        length = serato_db.length_s(r.get("tlen"))
        hint, tol = serato_db.size_hint(r.get("tsiz"))
        st = st_rows.get(tid) if tid else None
        sdate = _date(r)
        wrote = set()
        if tid is None:                                           # a new track
            base = None
            if exists:
                try:
                    base = importer.read_tags(p)
                except Exception:
                    base = None
            if base is None:
                base = dict(title=pathlib.Path(p).stem, artist="", remixer="", composer="", album="", album_artist="", genre="", label="",
                            mix_name="", comment="", isrc="", year=0, track_no=0, disc_no=0, bpm=0.0, key=None,
                            duration=float(length or 0), bitrate=int(serato_db.num(r.get("tbit")) or 0),
                            sample_rate=int(serato_db.num(r.get("tsmp")) or 44100), bit_depth=16, file_type=importer.file_type_for(p),
                            size=int(hint or 0), mtime=0.0)
                base["date_added"], base["date_added_source"] = (sdate, "serato") if sdate else dates.for_new(p)
            elif sdate:
                base["date_added"], base["date_added_source"] = sdate, "serato"
            for k, v in sv.items():
                if v is not None and v != "":
                    base[k] = v
                    wrote.add(k)
            if not base.get("duration") and length:
                base["duration"] = float(length)
            base["missing"] = 0 if exists else 1
            cols = ",".join(base)
            tid = con.execute(f"insert into tracks(path,{cols},created,updated) values(?,{','.join('?' * len(base))},?,?)",
                              (p, *base.values(), now, now)).lastrowid
            exact[p] = tid
            norm[_nfc(p)] = tid
            byid[tid] = p
            stats["tracks"] += 1
            con.execute("insert or replace into serato_tracks(track_id, library, rel, pre_existing, size_hint, size_tol, length, updated) "
                        "values(?,?,?,0,?,?,?,?)", (tid, r["_lib"], r.get("rel"), hint, tol, length, now))
            con.execute("update serato_tracks set serato_path=? where track_id=?", (p, tid))
            st = con.execute("select * from serato_tracks where track_id=?", (tid,)).fetchone()
            first = True
        else:                                                     # already in SpinList: merge
            cur = con.execute("select * from tracks where id=?", (tid,)).fetchone()
            sets = {}
            if st is None:                                        # in SpinList before any Serato import
                con.execute("insert or replace into serato_tracks(track_id, library, rel, pre_existing, size_hint, size_tol, length, updated) "
                            "values(?,?,?,1,?,?,?,?)", (tid, r["_lib"], r.get("rel"), hint, tol, length, now))
                con.execute("update serato_tracks set serato_path=? where track_id=?", (p, tid))
                st = con.execute("select * from serato_tracks where track_id=?", (tid,)).fetchone()
            else:
                con.execute("update serato_tracks set library=?, rel=?, size_hint=?, size_tol=?, length=?, serato_path=?, updated=? where track_id=?",
                            (r["_lib"], r.get("rel"), hint, tol, length, p, now, tid))
            last = json.loads(st["imported"] or "{}")
            for k, v in sv.items():
                if v in (None, ""):
                    continue
                c = cur[k]
                if k in last:
                    if not _same(c, last[k]):                     # changed in SpinList since the last import: keep it
                        if not _same(c, v):
                            stats["kept_fields"] += 1
                        continue
                elif st["pre_existing"]:                          # SpinList's own value from before Serato: only fill empty ones
                    if not _empty(c):
                        continue
                if not _same(c, v):
                    sets[k] = v
                wrote.add(k)
            if cur["missing"] and exists:
                sets["missing"] = 0
            if not exists and not cur["missing"]:
                sets["missing"] = 1
            if sets:
                con.execute(f"update tracks set {','.join(k + '=?' for k in sets)}, updated=? where id=?", (*sets.values(), now, tid))
            if sdate:
                dates.offer(con, tid, sdate, "serato")
            stats["merged"] += 1
            first = False
        # what this import wrote, to recognise later edits made in SpinList
        if wrote:
            row = con.execute(f"select {','.join(FIELDS)} from tracks where id=?", (tid,)).fetchone()
            last = json.loads(st["imported"] or "{}") if st["imported"] else {}
            for k in wrote:
                last[k] = row[k]
            con.execute("update serato_tracks set imported=? where track_id=?", (json.dumps(last), tid))
        if not exists:
            stats["missing"] += 1
        elif info:
            apply_file_tags(con, tid, fp, info, st, stats, first)
        idmap[_nfc(p)] = tid
        con.flush()                                      # reading each file's tags takes time: do not hold the write lock (db.py)
    con.commit()
    _import_playlists(con, libs, idmap, tracks, stats)
    con.commit()
    msgs.put_list(stats, "notes", stats["notes"])
    msgs.put_list(stats, "errors", stats["errors"])
    db.set_setting(con, "serato_last_import", dict(stats, at=time.strftime("%Y-%m-%d %H:%M")))
    if progress:
        progress(len(tracks), len(tracks), Msg("Done", "multi.done"))
    return stats


# ------------------------------------------------------------------ crates and smart crates
def _pl_ids(con, pid):
    return [r[0] for r in con.execute("select track_id from playlist_tracks where playlist_id=? order by pos", (pid,))]


def _set_pl_tracks(con, pid, ids):
    con.execute("delete from playlist_tracks where playlist_id=?", (pid,))
    con.executemany("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", [(pid, t, n) for n, t in enumerate(ids)])


def _ensure_node(con, key, name, parent, is_folder, seq, stats, smart=None):
    """The playlist / folder for a Serato crate key. Returns (id, created, deleted_by_user)."""
    r = con.execute("select playlist_id from serato_playlists where key=?", (key,)).fetchone()
    if r:
        if con.execute("select 1 from playlists where id=?", (r[0],)).fetchone():
            return r[0], False, False
        stats["kept_deleted"] += 1                                # deleted in SpinList: not brought back
        return None, False, True
    pid = con.execute("insert into playlists(name,is_folder,seq,smart,parent_id) values(?,?,?,?,?)",
                      (name, 1 if is_folder else 0, seq, smart, parent or 0)).lastrowid
    con.execute("insert into serato_playlists(key, playlist_id, kind) values(?,?,?)", (key, pid, "folder" if is_folder else "crate"))
    return pid, True, False


def _fill(con, key, pid, ids, created, stats, note=None):
    r = con.execute("select sig from serato_playlists where key=?", (key,)).fetchone()
    if not created and r and r[0] is not None and _sha(_pl_ids(con, pid)) != r[0]:
        stats["kept_playlists"] += 1                              # changed in SpinList since the last import
        return
    _set_pl_tracks(con, pid, ids)
    con.execute("update serato_playlists set sig=?, note=? where key=?", (_sha(ids), note, key))


def _fixed_note(label, why):
    """The note for a smart crate imported as a fixed copy: its name plus why (`why` is one of the serato.why.* messages)."""
    t = f"“{label}” is a fixed copy of what the Serato smart crate matched on import day: {why}"
    c = getattr(why, "code", None)
    if c == "serato.why.unreadable_setting":
        return Msg(t, "serato.note.unreadable_setting", label=label)
    if c == "serato.why.no_rules":
        return Msg(t, "serato.note.no_rules", label=label)
    if c == "serato.why.rule.filename":
        return Msg(t, "serato.note.rule.filename", label=label)
    if c == "serato.why.rule.grouping":
        return Msg(t, "serato.note.rule.grouping", label=label)
    if c == "serato.why.rule.composer":
        return Msg(t, "serato.note.rule.composer", label=label)
    if c == "serato.why.rule.plays":
        return Msg(t, "serato.note.rule.plays", label=label)
    if c == "serato.why.rule.other":
        return Msg(t, "serato.note.rule.other", label=label, rule=why.params.get("rule", ""))
    return t


def _import_playlists(con, libs, idmap, tracks, stats):
    crates = {}
    for lib in libs:                                              # same crate on several drives: one playlist, Mac first
        for name, paths in lib.crates.items():
            crates.setdefault(name, []).extend(paths)
    names = set(crates)
    for name in list(names):                                      # parents named only through their children ("A%%B" without "A")
        parts = name.split(serato_db.CRATE_SEP)
        for k in range(1, len(parts)):
            names.add(serato_db.CRATE_SEP.join(parts[:k]))
    seq0 = (con.execute("select max(seq) from playlists").fetchone()[0] or 0) + 1
    order = sorted(names, key=lambda n: [p.lower() for p in n.split(serato_db.CRATE_SEP)])
    has_kids = {n for n in names for m in names if m.startswith(n + serato_db.CRATE_SEP)}
    node = {}
    for seq, name in enumerate(order, seq0):
        parts = name.split(serato_db.CRATE_SEP)
        parent = node.get(serato_db.CRATE_SEP.join(parts[:-1])) if len(parts) > 1 else 0
        if len(parts) > 1 and parent is None:                     # its parent folder was deleted in SpinList
            continue
        ids = list(dict.fromkeys(idmap[_nfc(p)] for p in crates.get(name, []) if _nfc(p) in idmap))
        if name in has_kids:
            fid, _, gone = _ensure_node(con, "folder:" + name, parts[-1], parent, True, seq, stats)
            node[name] = fid
            if fid is None:
                continue
            if crates.get(name):                                  # the crate's own tracks, inside its folder, first
                pid, created, gone = _ensure_node(con, "crate:" + name, parts[-1], fid, False, 0, stats)
                if pid:
                    _fill(con, "crate:" + name, pid, ids, created, stats)
                    stats["crates"] += 1
        else:
            pid, created, gone = _ensure_node(con, "crate:" + name, parts[-1], parent, False, seq, stats)
            if pid:
                _fill(con, "crate:" + name, pid, ids, created, stats)
                stats["crates"] += 1
    smart = {}
    for lib in libs:
        for name, spec in lib.smart.items():
            smart.setdefault(name, spec)
    if not smart:
        return
    fid, _, gone = _ensure_node(con, "folder:" + SMART_FOLDER, SMART_FOLDER, 0, True, seq0 + len(order), stats)
    if fid is None:
        return
    for seq, name in enumerate(sorted(smart, key=str.lower)):
        spec = smart[name]
        mapped, why = smart_to_spinlist(spec)
        label = name.split(serato_db.CRATE_SEP)[-1]
        key = "smart:" + name
        if mapped is not None:
            pid, created, gone = _ensure_node(con, key, label, fid, False, seq, stats, smart=json.dumps(mapped))
            if pid:
                r = con.execute("select sig from serato_playlists where key=?", (key,)).fetchone()
                cur = con.execute("select smart from playlists where id=?", (pid,)).fetchone()[0]
                if created or (r and r[0] == _sha(cur)):
                    con.execute("update playlists set smart=? where id=?", (json.dumps(mapped), pid))
                    con.execute("update serato_playlists set sig=?, note=null where key=?", (_sha(json.dumps(mapped)), key))
                else:
                    stats["kept_playlists"] += 1
                stats["smart_live"] += 1
        else:
            ids = [idmap[_nfc(r["path"])] for r in tracks if _nfc(r["path"]) in idmap and serato_match(spec, r)]
            note = _fixed_note(label, why)
            pid, created, gone = _ensure_node(con, key, label, fid, False, seq, stats)
            if pid:
                _fill(con, key, pid, ids, created, stats, str(note))
                stats["smart_fixed"] += 1
                stats["notes"].append(note)


# Serato smart crate field ids (urkt) and conditions (trft), from public notes (serato-tools); unconfirmed against Serato-written files
SMART_FIELDS = {4: "filename", 6: "title", 7: "artist", 8: "album", 9: "genre", 15: "bpm", 17: "comment", 19: "grouping", 20: "remixer",
                21: "label", 22: "composer", 23: "year", 25: "added", 51: "key", 79: "plays"}
SERATO_FIELD = {"filename": None, "title": "tsng", "artist": "tart", "album": "talb", "genre": "tgen", "bpm": "tbpm", "comment": "tcom",
                "grouping": "tgrp", "remixer": "trmx", "label": "tlbl", "composer": "tcmp", "year": "ttyr", "added": "uadd", "key": "tkey",
                "plays": None}
TEXT_OPS = {"cond_con_str": "contains", "cond_dnc_str": "not_contains", "cond_is_str": "is", "cond_isn_str": "is_not"}
NUM_OPS = {"cond_greq_uint": ">=", "cond_lseq_uint": "<=", "cond_is_uint": "=", "cond_isn_uint": "!="}
DATE_OPS = {"cond_bef_time": "<", "cond_aft_time": ">", "cond_bef_str": "<", "cond_aft_str": ">", "cond_bef_date": "<", "cond_aft_date": ">"}
LIVE_TEXT = {"title", "artist", "album", "genre", "comment", "remixer", "label"}


def _rule_value(rule):
    for k in ("text", "date", "number"):
        if rule.get(k) not in (None, ""):
            return rule[k]
    return None


def _as_day(v):
    if v is None:
        return None
    try:
        ts = int(float(v))
        if ts > 100000:
            return time.strftime("%Y-%m-%d", time.localtime(ts))
    except (TypeError, ValueError):
        pass
    return dates.norm(str(v))


def smart_to_spinlist(spec):
    """(SpinList smart spec, None) when every rule maps, else (None, plain reason)."""
    rules = []
    for r in spec.get("rules", []):
        f = SMART_FIELDS.get(r.get("field"))
        cond = str(r.get("cond") or "")
        v = _rule_value(r)
        if f is None:
            return None, Msg("one of its rules uses a Serato setting SpinList can't read yet.", "serato.why.unreadable_setting")
        if f in LIVE_TEXT and cond in TEXT_OPS:
            rules.append(dict(field=f, op=TEXT_OPS[cond], value=str(v or "")))
        elif f in ("bpm", "year") and cond in NUM_OPS:
            rules.append(dict(field=f, op=NUM_OPS[cond], value=v))
        elif f == "added" and cond in DATE_OPS and _as_day(v):
            rules.append(dict(field="date_added", op=DATE_OPS[cond], value=_as_day(v)))
        elif f == "key" and cond in ("cond_is_str", "cond_isn_str") and to_key(v):
            rules.append(dict(field="key", op=TEXT_OPS[cond], value=to_key(v)))
        else:
            label = f
            if f == "filename":
                return None, Msg("SpinList's smart playlists can't use its “file name” rule, so it won't update by itself.", "serato.why.rule.filename")
            if f == "grouping":
                return None, Msg("SpinList's smart playlists can't use its “grouping” rule, so it won't update by itself.", "serato.why.rule.grouping")
            if f == "composer":
                return None, Msg("SpinList's smart playlists can't use its “composer” rule, so it won't update by itself.", "serato.why.rule.composer")
            if f == "plays":
                return None, Msg("SpinList's smart playlists can't use its “play count” rule, so it won't update by itself.", "serato.why.rule.plays")
            return None, Msg(f"SpinList's smart playlists can't use its “{label}” rule, so it won't update by itself.", "serato.why.rule.other", rule=label)
    if not rules:
        return None, Msg("it has no rules SpinList could read.", "serato.why.no_rules")
    return dict(match="all" if spec.get("match_all") else "any", rules=rules, sort="date_added", desc=True), None


def serato_match(spec, r):
    """Does a Serato database record match a smart crate's rules (for a fixed copy)? Unknown rules never match."""
    res = []
    for rule in spec.get("rules", []):
        f = SMART_FIELDS.get(rule.get("field"))
        cond = str(rule.get("cond") or "")
        v = _rule_value(rule)
        if f is None:
            res.append(False)
            continue
        if f == "filename":
            x = pathlib.Path(r.get("path", "")).name
        elif f == "year":
            x = _year(r)
        elif f == "added":
            x = _date(r)
        elif f == "key":
            x = to_key(r.get("tkey")) or r.get("tkey")
            v = to_key(v) or v
        elif f == "plays":
            x = None
        else:
            x = r.get(SERATO_FIELD[f])
        if cond in TEXT_OPS:
            a, b = str(x or "").lower(), str(v or "").lower()
            res.append({"contains": b in a, "not_contains": b not in a, "is": a == b, "is_not": a != b}[TEXT_OPS[cond]])
        elif cond in NUM_OPS:
            try:
                a, b = float(serato_db.num(x) or 0), float(v)
            except (TypeError, ValueError):
                res.append(False)
                continue
            res.append({">=": a >= b, "<=": a <= b, "=": a == b, "!=": a != b}[NUM_OPS[cond]])
        elif cond in DATE_OPS:
            a, b = x or "", _as_day(v) or ""
            res.append(bool(a and b) and (a < b if DATE_OPS[cond] == "<" else a > b))
        else:
            res.append(False)
    if not res:
        return False
    return all(res) if spec.get("match_all") else any(res)


# ------------------------------------------------------------------ the beat grid in the analysis files
def grid_chunks(beats_ms, bpms, nums):
    """(PQTZ, PQT2) for a grid with its own beat-in-bar numbers (Serato restarts the bar at every marker). Same layout as
    analyze.grid_chunks: PQTZ holds each beat's millisecond rounded down, PQT2 the microseconds after it."""
    import struct
    beats = []
    for t, b, n in zip(beats_ms, bpms, nums):
        us = int(round(max(t, 0.0) * 1000))
        beats.append((int(n), int(round(b * 100)), us // 1000, us % 1000))
    pqtz = analyze._tag(b"PQTZ", struct.pack(">III", 0, 0x80000, len(beats)), b"".join(struct.pack(">HHI", b, tp, ms) for b, tp, ms, _ in beats))
    if not beats:
        return pqtz, None
    check = sum(b + tp + ms for b, tp, ms, _ in beats) & 0xFFFFFFFF
    flag = 0x01000002 if len({tp for _, tp, _, _ in beats}) == 1 else 0x02000002
    head = (struct.pack(">III", 0, flag, 0) + struct.pack(">HHI", *beats[0][:3]) + struct.pack(">HHI", *beats[-1][:3])
            + struct.pack(">IIII", len(beats), check, 0, 0))
    return pqtz, analyze._tag(b"PQT2", head, b"".join(struct.pack(">H", us) for *_, us in beats))


def serato_grid_ms(con, tid):
    """Serato's grid of a track on the CDJ timeline: (beats_ms, bpms, nums) or None."""
    r = con.execute("select s.grid, s.shift_ms, t.duration from serato_tracks s join tracks t on t.id=s.track_id where s.track_id=?", (tid,)).fetchone()
    if not r or not r["grid"]:
        return None
    t, b, n = serato_tags.grid_beats(json.loads(r["grid"]), r["duration"] or None)
    shift = r["shift_ms"] or 0.0
    keep = [(x * 1000.0 + shift, bb, nn) for x, bb, nn in zip(t, b, n) if x * 1000.0 + shift >= 0]
    if len(keep) < 2:
        return None
    return [k[0] for k in keep], [k[1] for k in keep], [k[2] for k in keep]


def _pqtz_hash(d):
    f = pathlib.Path(d) / "ANLZ0000.DAT"
    if not f.exists():
        return None
    data = f.read_bytes()
    for tag, o, h, t in anlz.iter_chunks(data):
        if tag == b"PQTZ":
            return hashlib.sha1(data[o:o + t]).hexdigest()
    return None


def write_grid(d, beats_ms, bpms, nums):
    """Put a grid into a track's analysis files (DAT: PQTZ, EXT: PQT2 after the cue lists) and mark them as not SpinList's own."""
    pqtz, pqt2 = grid_chunks(beats_ms, bpms, nums)
    d = pathlib.Path(d)
    for name in ("ANLZ0000.DAT", "ANLZ0000.EXT", "ANLZ0000.2EX"):
        f = d / name
        if not f.exists():
            continue
        header, chunks = anlz.split(f.read_bytes())
        new = []
        for tag, raw in chunks:
            if tag == b"PPTH":
                raw = anlz.ppth_chunk(SERATO_PPTH)
            elif tag == b"PQTZ":
                raw = pqtz
            elif tag == b"PQT2":
                continue
            new.append(raw)
        if name == "ANLZ0000.EXT" and pqt2:
            tags = [t for t, _ in chunks if t != b"PQT2"]
            at = max((i + 1 for i, t in enumerate(tags) if t == b"PCO2"), default=len(new))
            new.insert(at, pqt2)
        tmp = d / (".tmp_" + name)
        tmp.write_bytes(anlz.build(header, new))
        tmp.replace(f)
    return _pqtz_hash(d)


def refresh_grid(con, tid, stats=None):
    """Write Serato's grid into the track's existing analysis files when that is safe: the files hold the grid this import wrote
    before (unchanged since), or SpinList's own unedited analysis. Rekordbox's analysis and grids edited in SpinList are kept."""
    r = con.execute("select t.anlz, s.grid_hash, s.pre_existing from tracks t join serato_tracks s on s.track_id=t.id where t.id=?", (tid,)).fetchone()
    if not r or not r["anlz"] or not (pathlib.Path(r["anlz"]) / "ANLZ0000.DAT").exists():
        return False
    d = pathlib.Path(r["anlz"])
    cur = _pqtz_hash(d)
    ours = r["grid_hash"] is not None and cur == r["grid_hash"]
    own = analyze.is_own_analysis(d) and not (d / "ANLZ0000.DAT.orig").exists()
    if not (ours or own):
        if stats is not None:
            stats["kept_grids"] += 1
        return False
    g = serato_grid_ms(con, tid)
    if not g:
        return False
    h = write_grid(d, *g)
    con.execute("update serato_tracks set grid_hash=? where track_id=?", (h, tid))
    con.execute("update tracks set analysis_ver=null where id=?", (tid,))
    if own and not ours:                  # a SpinList analysis ran over it (e.g. Analyze, Auto-cue or an export before the waveforms
        last = _restore_bpm(con, tid, g)  # were built)
        if last.get("key"):
            con.execute("update tracks set key=? where id=? and coalesce(key_user,0)=0", (last["key"], tid))
        if stats is not None:
            stats["healed"] = stats.get("healed", 0) + 1
    return True


def _restore_bpm(con, tid, g):
    """The BPM follows Serato's grid: the BPM the import wrote, else the grid's middle tempo. Returns what the import last wrote."""
    last = json.loads(con.execute("select imported from serato_tracks where track_id=?", (tid,)).fetchone()[0] or "{}")
    bpm = last.get("bpm") or round(sorted(g[1])[len(g[1]) // 2], 2)
    con.execute("update tracks set bpm=? where id=? and coalesce(bpm_user,0)=0", (bpm, tid))      # a typed BPM wins (1.1.2)
    return last


def grid_for_analysis(con, tid):
    """Serato's grid of a track as analyze_worker writes it (beats_ms, bpms, beat-in-bar), or None."""
    try:
        return serato_grid_ms(con, tid)
    except Exception:
        return None


def after_analysis(con, tid):
    """Called by analyze.py right after a SpinList analysis stored a track (Analyze, Auto-cue, an export, a folder add): a track with
    a Serato grid keeps that grid (written again into the new files if needed), Serato's BPM, and stays out of the background
    re-analysis. Its key is kept by analyze.KEY_SQL_SERATO. Returns True when the track has a Serato grid."""
    r = con.execute("select t.anlz from tracks t join serato_tracks s on s.track_id=t.id where t.id=? and s.grid is not null", (tid,)).fetchone()
    if not r or not r[0] or not (pathlib.Path(r[0]) / "ANLZ0000.DAT").exists():
        return False
    g = serato_grid_ms(con, tid)
    if not g:
        return False
    h = write_grid(r[0], *g)
    con.execute("update serato_tracks set grid_hash=? where track_id=?", (h, tid))
    con.execute("update tracks set analysis_ver=null where id=?", (tid,))
    _restore_bpm(con, tid, g)
    return True


def heal(con):
    """Put Serato's grid (and BPM / key) back on imported tracks whose analysis files a SpinList analysis has replaced since (its own,
    unedited files that no longer hold the grid this import wrote). Grids edited in SpinList are left alone. Returns how many."""
    ensure_tables(con)
    n = 0
    for (tid,) in con.execute("select s.track_id from serato_tracks s join tracks t on t.id=s.track_id where s.grid is not null "
                              "and t.anlz is not null and t.anlz!=''").fetchall():
        r = con.execute("select t.anlz, s.grid_hash from tracks t join serato_tracks s on s.track_id=t.id where t.id=?", (tid,)).fetchone()
        if _pqtz_hash(r["anlz"]) != r["grid_hash"] and refresh_grid(con, tid):
            n += 1
    con.commit()
    return n


# ------------------------------------------------------------------ SpinList's analysis for what Serato doesn't have
def _our_beats(d):
    data = (pathlib.Path(d) / "ANLZ0000.DAT").read_bytes()
    return [float(ms) for _, _, ms in anlz.beat_grid(data)]


def compare_grids(serato_ms, ours_ms):
    """(median offset ms (Serato - ours, wrapped to the nearest beat), Serato tempo, our tempo)."""
    import numpy as np
    a, b = np.asarray(serato_ms, float), np.asarray(ours_ms, float)
    if len(a) < 8 or len(b) < 8:
        return None, None, None
    lo, hi = max(a[0], b[0]), min(a[-1], b[-1])
    sel = a[(a >= lo) & (a <= hi)]
    if len(sel) < 8:
        return None, None, None
    j = np.clip(np.searchsorted(b, sel), 1, len(b) - 1)
    near = np.where(np.abs(b[j - 1] - sel) <= np.abs(b[j] - sel), b[j - 1], b[j])
    off = float(np.median(sel - near))
    return off, 60000.0 / float(np.median(np.diff(a))), 60000.0 / float(np.median(np.diff(b)))


def _store(con, tid, s):
    """analyze.analyze_many's store step for imported Serato tracks: waveforms, energy and (when Serato has none) the key from
    SpinList's analysis; the grid and BPM stay Serato's, and the two grids are compared."""
    row = con.execute("select t.duration, t.key, s.grid from tracks t left join serato_tracks s on s.track_id=t.id where t.id=?", (tid,)).fetchone()
    if row is None:
        return False
    if row["grid"]:
        ours = _our_beats(s["anlz"])
        con.execute("update tracks set duration=coalesce(nullif(duration,0), ?) where id=?", (s["duration"], tid))
        g = serato_grid_ms(con, tid)
        if g:
            off, sb, ob = compare_grids(g[0], ours)
            status = "unclear" if off is None else "measured"
            if off is not None and abs(sb / ob - 1) >= 0.005:
                ratio = sb / ob
                status = "tempo-half" if abs(ratio - 0.5) < 0.01 else "tempo-double" if abs(ratio - 2) < 0.02 else "tempo"
            con.execute("insert or replace into serato_grid_check(track_id, offset_ms, serato_bpm, our_bpm, status, checked_at) values(?,?,?,?,?,?)",
                        (tid, None if off is None else round(off, 1), None if sb is None else round(sb, 2), None if ob is None else round(ob, 2),
                         status, time.time()))
            h = write_grid(s["anlz"], *g)
            con.execute("update serato_tracks set grid_hash=? where track_id=?", (h, tid))
        con.execute(f"update tracks set key=coalesce(key, ?), energy={analyze.ENERGY_SQL}, analyzed=1, anlz=?, feat=?, analysis_ver=null where id=?",
                    (s["key"], s["energy"], s["anlz"], s["feat"], tid))
    else:
        con.execute(f"update tracks set bpm={analyze.BPM_SQL}, key=coalesce(key, ?), energy={analyze.ENERGY_SQL}, analyzed=1, anlz=?, duration=coalesce(nullif(duration,0), ?), "
                    "feat=?, analysis_ver=? where id=?", (s["bpm"], s["key"], s["energy"], s["anlz"], s["duration"], s["feat"], s.get("ver"), tid))
    if s.get("cue_plan") and not con.execute("select 1 from cues where track_id=?", (tid,)).fetchone():
        from . import autocue
        autocue.apply(con, tid, s["cue_plan"], "missing")
    return True


def analysis_todo(con, ids=None):
    ensure_tables(con)
    q = ("select t.id from tracks t join serato_tracks s on s.track_id=t.id where t.missing=0 and coalesce(t.trashed,0)=0 "
         "and (t.anlz is null or t.anlz='')")
    if ids is not None:
        return [r[0] for r in con.execute(q + f" and t.id in {db.IN_LIST}", (db.as_list(ids),))]
    return [r[0] for r in con.execute(q)]


def analyze_imported(con, ids=None, progress=None, workers=None, store_root=None):
    """Waveforms, energy and missing keys for imported Serato tracks that have no analysis yet; Serato's grids stay."""
    healed = heal(con)
    todo = analysis_todo(con, ids)
    res = analyze.analyze_many(con, todo, store_root or db.HOME, progress=progress, workers=workers, low_priority=True, store=_store,
                               keep_serato_grid=False)
    res["healed"] = healed
    res["grid_usual_ms"] = grade_grids(con)
    res["grid_differs"] = con.execute("select count(*) from serato_grid_check where status not in ('ok','unclear')").fetchone()[0]
    return res


def grade_grids(con):
    """Serato and SpinList may put "the beat" at slightly different points of a kick, the same for every track. So each track's offset is
    judged against the library's usual offset (the median over every measured track; 0 with fewer than 3): more than GRID_WARN_MS
    away from it = "differs". Returns the usual offset."""
    import statistics
    rows = con.execute("select track_id, offset_ms from serato_grid_check where offset_ms is not null and status in ('measured','ok','differs')").fetchall()
    base = statistics.median(r[1] for r in rows) if len(rows) >= 3 else 0.0
    for tid, off in rows:
        rel = off - base
        con.execute("update serato_grid_check set rel_ms=?, status=? where track_id=?", (round(rel, 1), "ok" if abs(rel) <= GRID_WARN_MS else "differs", tid))
    db.set_setting(con, "serato_grid_usual_ms", round(base, 1))
    con.commit()
    return round(base, 1)


def grid_report(con):
    ensure_tables(con)
    return [dict(r) for r in con.execute("""select g.*, t.title, t.artist from serato_grid_check g join tracks t on t.id=g.track_id
        where g.status not in ('ok','unclear') order by abs(coalesce(g.rel_ms, g.offset_ms, 0)) desc""")]


# ------------------------------------------------------------------ missing files
def missing(con):
    ensure_tables(con)
    return [dict(r) for r in con.execute("""select t.id, t.title, t.artist, t.path, t.size, s.size_hint, s.library from tracks t
        join serato_tracks s on s.track_id=t.id where t.missing=1 and coalesce(t.trashed,0)=0 order by t.artist, t.title""")]


def relink(con, folder, progress=None, idx=None):
    """Find moved Serato tracks under `folder` (one folder or a list) by file name + size (Serato's size is only given to 0.1 MB, so when several
    files share the name, the closest size wins) and point SpinList at them; then read their Serato cues and grid. Nothing is moved or written.
    `idx` = a name index already built by locate.build_index (the automatic search shares one walk with the other missing tracks)."""
    from . import locate
    ensure_tables(con)
    lost = missing(con)
    if not lost:
        return dict(fixed=0, still_missing=0, already=0)
    if idx is None:
        folders = [folder] if isinstance(folder, (str, pathlib.Path)) else list(folder)
        idx, _ = locate.build_index([str(pathlib.Path(f).expanduser()) for f in folders],
                                    {_nfc(pathlib.Path(t["path"]).name).lower() for t in lost}, progress)
    stats = dict(fixed=0, still_missing=0, already=0, cues=0, loops=0, grids=0, tempo_maps=0, kept_cues=0, kept_grids=0, flips=0, conflicts=0)
    exact, norm, _, _ = _track_lookup(con)
    for i, t in enumerate(lost):
        if progress:
            progress(i, len(lost), Msg("Re-linking", "serato.relinking"))
        cands = idx.get(_nfc(pathlib.Path(t["path"]).name).lower(), [])
        want = t["size_hint"] or t["size"] or 0
        tol = con.execute("select size_tol from serato_tracks where track_id=?", (t["id"],)).fetchone()[0] or 4096
        best = None
        for c in cands:
            try:
                sz = os.path.getsize(c)
            except OSError:
                continue
            d = abs(sz - want) if want else 0
            if (not want or d <= tol) and (best is None or d < best[0]):
                best = (d, c, sz)
        if not best:
            stats["still_missing"] += 1
            continue
        _, c, sz = best
        other = exact.get(c) or norm.get(_nfc(c))
        if other and other != t["id"]:
            stats["already"] += 1                                   # that file is already a separate track in SpinList
            continue
        con.execute("update tracks set path=?, missing=0, size=?, mtime=? where id=?", (c, sz, os.path.getmtime(c), t["id"]))
        st = con.execute("select * from serato_tracks where track_id=?", (t["id"],)).fetchone()
        info = file_tags(c)
        if info:
            apply_file_tags(con, t["id"], c, info, st, stats, False)
        stats["fixed"] += 1
    con.commit()
    return stats
