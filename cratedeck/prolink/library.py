"""What LINK EXPORT shows a player: a read-only snapshot of the SpinList library (tracks, playlists, artists, albums, keys)
and each track's stored analysis turned into the blobs players ask for. Nothing here writes to the library."""
import pathlib
import sqlite3
import struct
import threading
import time

from .. import anlz, db, keys
from . import dbmsg

# menu item types (Deep Symmetry analysis; rekordbox 7 captures)
I_FOLDER, I_ALBUM, I_TITLE, I_GENRE, I_ARTIST, I_PLAYLIST, I_RATING, I_DURATION = 0x01, 0x02, 0x04, 0x06, 0x07, 0x08, 0x0A, 0x0B
I_TEMPO, I_LABEL, I_KEY, I_BITRATE, I_YEAR, I_COLOR_NONE, I_COMMENT = 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x13, 0x23
I_ORIG_ARTIST, I_REMIXER, I_DATE_ADDED, I_PATH, I_FILE_TYPE = 0x28, 0x29, 0x2E, 0x00, 0x2F
I_MENU_ARTIST, I_MENU_ALBUM, I_MENU_TRACK, I_MENU_PLAYLIST, I_MENU_BPM, I_MENU_KEY = 0x81, 0x82, 0x83, 0x84, 0x85, 0x8B
I_SORT_DEFAULT, I_SORT_ALPHA = 0xA1, 0xA2
FLAG_SCOPED = 0x01000000

# Audio decoder the player picks from the track-info title item: MP3 1 and FLAC 5 are confirmed on CDJ-3000 captures;
# AAC 4, WAV 0x0b, AIFF 0x0c come from other interoperability work and still need a hardware check.
DECODER = {".mp3": 1, ".m4a": 4, ".mp4": 4, ".aac": 4, ".flac": 5, ".wav": 0x0B, ".aif": 0x0C, ".aiff": 0x0C}
PLAYABLE = set(DECODER)


def menu_label(s):
    return "￺" + s + "￻"            # rekordbox wraps translatable menu names in these markers


def nfs_name(tid, path):
    return f"{tid}{pathlib.Path(path).suffix.lower()}"


class Library:
    """Immutable snapshot. `Library.load()` reads the database once; `Source` keeps it fresh."""

    def __init__(self, tracks, playlists, entries, home):
        self.home = home
        self.tracks = tracks                              # id -> dict
        self.order = sorted(tracks, key=lambda i: (tracks[i]["title"] or "").lower())
        self.playlists = playlists                        # id -> dict(parent_id, name, is_folder, seq)
        self.entries = entries                            # playlist id -> [track ids]
        self.artists, self.albums, self.genres, self.keys = {}, {}, {}, {}
        for t in tracks.values():
            t["artist_id"] = self._ent(self.artists, t["artist"])
            t["album_id"] = self._ent(self.albums, t["album"])
            t["genre_id"] = self._ent(self.genres, t["genre"])
            cam = keys.to_camelot(t["key"]) or ""
            t["key_label"] = cam
            t["key_id"] = self._ent(self.keys, cam)
        self.by_name = {nfs_name(i, t["path"]): i for i, t in tracks.items()}

    @staticmethod
    def _ent(table, name):
        name = (name or "").strip()
        if not name:
            return 0
        if name not in table:
            table[name] = len(table) + 1
        return table[name]

    @classmethod
    def load(cls, path=None):
        path = pathlib.Path(path) if path else db.HOME / "library.db"
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            cols = {r[1] for r in con.execute("pragma table_info(tracks)")}
            trashed = " and coalesce(trashed,0)=0" if "trashed" in cols else ""
            tracks = {}
            for r in con.execute(f"select * from tracks where coalesce(missing,0)=0{trashed}"):
                t = dict(r)
                if pathlib.Path(t["path"]).suffix.lower() in PLAYABLE:
                    tracks[t["id"]] = t
            pls = {r["id"]: dict(r) for r in con.execute("select id, parent_id, name, is_folder, seq, smart from playlists")}
            entries = {}
            for r in con.execute("select playlist_id, track_id from playlist_tracks order by playlist_id, pos"):
                if r["track_id"] in tracks:
                    entries.setdefault(r["playlist_id"], []).append(r["track_id"])
        finally:
            con.close()
        return cls(tracks, pls, entries, path.parent)

    # ------------------------------------------------------------------ menus (lists of dbmsg.item argument lists)
    def track_row(self, t, flags=0, position=0):
        a11, a12, l3 = (0x05, t["key_id"], t["key_label"]) if t["key_label"] else (0, 0, "")
        return dbmsg.item(id=t["id"], label1=t["title"] or pathlib.Path(t["path"]).stem, type=I_TITLE, flags=flags, artwork=0,
                          position=position, a10=0x100, a11=a11, a12=a12, label3=l3, a15=int(round((t["bpm"] or 0) * 100)))

    def track_rows(self, ids, flags=0, numbered=False):
        return [self.track_row(self.tracks[i], flags, n + 1 if numbered else 0) for n, i in enumerate(ids) if i in self.tracks]

    def root_menu(self):
        items = [dbmsg.item(id=0x05, label1=menu_label("PLAYLIST"), type=I_MENU_PLAYLIST)]
        if self.artists:
            items.append(dbmsg.item(id=0x02, label1=menu_label("ARTIST"), type=I_MENU_ARTIST))
        if self.albums:
            items.append(dbmsg.item(id=0x03, label1=menu_label("ALBUM"), type=I_MENU_ALBUM))
        items.append(dbmsg.item(id=0x04, label1=menu_label("TRACK"), type=I_MENU_TRACK))
        return items

    def sort_menu(self):
        s = lambda i, t, n: dbmsg.item(id=i, label1=menu_label(n), type=t)
        return [s(0, I_SORT_DEFAULT, "DEFAULT"), s(1, I_SORT_ALPHA, "ALPHABET"), s(2, I_MENU_ARTIST, "ARTIST"), s(3, I_MENU_ALBUM, "ALBUM"),
                s(4, I_MENU_BPM, "BPM"), s(0x0C, I_MENU_KEY, "KEY")]

    def all_tracks(self):
        return self.track_rows(self.order)

    def artist_menu(self):
        return [dbmsg.item(id=i, label1=n, type=I_ARTIST) for n, i in sorted(self.artists.items(), key=lambda x: x[0].lower())]

    def album_menu(self, artist_id=None):
        names = {t["album_id"] for t in self.tracks.values() if artist_id in (None, 0xFFFFFFFF) or t["artist_id"] == artist_id}
        return [dbmsg.item(id=i, label1=n, type=I_ALBUM) for n, i in sorted(self.albums.items(), key=lambda x: x[0].lower()) if i in names]

    def tracks_where(self, artist_id=None, album_id=None):
        def ok(t):
            return ((artist_id in (None, 0xFFFFFFFF) or t["artist_id"] == artist_id) and
                    (album_id in (None, 0xFFFFFFFF) or t["album_id"] == album_id))
        return self.track_rows([i for i in self.order if ok(self.tracks[i])], FLAG_SCOPED)

    def playlist_menu(self, pid, is_folder):
        if not is_folder:
            return self.track_rows(self.entries.get(pid, []), FLAG_SCOPED, numbered=True)
        kids = sorted((p for p in self.playlists.values() if (p["parent_id"] or 0) == pid and not p.get("smart")),
                      key=lambda p: (p["seq"] or 0, p["id"]))
        return [dbmsg.item(parent=pid, id=p["id"], label1=p["name"], type=I_FOLDER if p["is_folder"] else I_PLAYLIST, position=n + 1)
                for n, p in enumerate(kids)]

    def metadata(self, tid):
        t = self.tracks.get(tid)
        if not t:
            return None
        added = (t.get("date_added") or "")[:10]
        return [
            self.track_row(t),
            dbmsg.item(parent=1, id=t["artist_id"], label1=t["artist"] or "", type=I_ARTIST),
            dbmsg.item(parent=1, id=t["album_id"], label1=t["album"] or "", type=I_ALBUM),
            dbmsg.item(id=int(round(t["duration"] or 0)), type=I_DURATION),
            dbmsg.item(id=int(round((t["bpm"] or 0) * 100)), type=I_TEMPO),
            dbmsg.item(parent=1, id=t["key_id"], label1=t["key_label"], type=I_KEY),
            dbmsg.item(id=max(0, min(5, int(t["rating"] or 0))), type=I_RATING),
            dbmsg.item(id=0, type=I_COLOR_NONE),
            dbmsg.item(id=t["genre_id"], label1=t["genre"] or "", type=I_GENRE),
            dbmsg.item(parent=1, id=t["id"], label1=added, type=I_DATE_ADDED),
            dbmsg.item(id=t["id"], label1=t["comment"] or "", type=I_COMMENT),
            dbmsg.item(id=int(t["bitrate"] or 0), type=I_BITRATE),
            dbmsg.item(id=int(t["year"] or 0), type=I_YEAR),
            dbmsg.item(id=0, label1=t["label"] or "", type=I_LABEL),
            dbmsg.item(id=0, type=I_ORIG_ARTIST),
            dbmsg.item(id=0, label1=t["remixer"] or "", type=I_REMIXER),
        ]

    def track_info(self, tid):
        """What a player asks for when it loads a track: decoder, length, tempo, and the NFS path it then reads."""
        t = self.tracks.get(tid)
        if not t:
            return None
        ext = pathlib.Path(t["path"]).suffix.lower()
        try:
            size = pathlib.Path(t["path"]).stat().st_size
        except OSError:
            size = t["size"] or 0
        return [
            dbmsg.item(id=DECODER.get(ext, 1), type=I_TITLE),
            dbmsg.item(id=int(round(t["duration"] or 0)), type=I_DURATION),
            dbmsg.item(id=int(round((t["bpm"] or 0) * 100)), type=I_TEMPO),
            dbmsg.item(id=t["id"], type=I_COMMENT),
            dbmsg.item(parent=min(size, 0xFFFFFFFF), id=t["id"], label1=self.nfs_path(t), type=I_PATH),
            dbmsg.item(id=1, type=I_FILE_TYPE),
            dbmsg.item(id=t["key_id"], label1=t["key_label"], type=I_KEY),
        ]

    def nfs_path(self, t):
        return "/" + nfs_name(t["id"], t["path"])

    # ------------------------------------------------------------------ analysis
    def analysis(self, tid):
        """{ext: {tag: raw section bytes}} from the stored analysis, with this track's cues and our path; {} if not analysed."""
        t = self.tracks.get(tid)
        if not t or not t.get("anlz"):
            return {}
        from .. import exporter                     # read-only use of the USB exporter's analysis builder
        con = sqlite3.connect(f"file:{self.home / 'library.db'}?mode=ro", uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            files = exporter.make_anlz_files(con, dict(track_id=tid, anlz_src=t["anlz"], dev_path=self.nfs_path(t)))
        except Exception:
            files = {}
        finally:
            con.close()
        out = {}
        for ext, data in files.items():
            try:
                _, chunks = anlz.split(data)
            except Exception:
                continue
            secs = out.setdefault(ext, {})
            for tag, raw in chunks:
                secs.setdefault(tag.decode("latin-1"), raw)
        return out

    def cues(self, tid):
        con = sqlite3.connect(f"file:{self.home / 'library.db'}?mode=ro", uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in con.execute("select * from cues where track_id=? order by kind, num, start_ms", (tid,))]
        finally:
            con.close()


# ---------------------------------------------------------------------- analysis sections -> dbserver blobs
def _body(raw):
    return raw[struct.unpack_from(">I", raw, 4)[0]:]


def tag_blob(raw):
    """0x2c04 / 0x2d04: little-endian length, then the whole ANLZ section, padded to 4 bytes."""
    pad = (-len(raw)) % 4
    return struct.pack("<I", len(raw) + pad) + raw + b"\0" * pad


def beat_grid_blob(pqtz):
    """0x2204: 20-byte little-endian header, then 16 bytes per beat (beat in bar, BPM x 100, ms, eight 0xff)."""
    if len(pqtz) < 24:
        return None
    unk, count = struct.unpack_from(">II", pqtz, 16)
    body = _body(pqtz)
    n = min(len(body) // 8, count)
    out = bytearray(struct.pack("<5I", unk, n, 16 * n, 1, 1))
    for i in range(n):
        beat, bpm, ms = struct.unpack_from(">HHI", body, 8 * i)
        out += struct.pack("<HHI", beat, bpm, ms) + b"\xff" * 8
    return bytes(out)


def preview_blob(pwav, pwv2=None):
    """0x2004: 400 (height, whiteness) pairs from PWAV, the 100-byte tiny preview from PWV2, 4 zero bytes."""
    cols = _body(pwav)[:400]
    out = bytearray()
    for c in cols:
        out += bytes([c & 0x1F, c >> 5])
    out += b"\0" * (800 - len(out))
    tiny = _body(pwv2)[:100] if pwv2 else b""
    return bytes(out) + tiny.ljust(100, b"\0") + b"\0\0\0\0"


def detail_blob(pwv3):
    """0x2904: little-endian header (entries, entry size, entries, rate, 1) then the PWV3 entries."""
    if len(pwv3) < 24:
        return None
    size, n = struct.unpack_from(">II", pwv3, 12)
    rate = struct.unpack_from(">H", pwv3, 20)[0]
    body = _body(pwv3)
    size = max(size, 1)
    n = min(n, len(body) // size)
    return struct.pack("<5I", n, size, n, rate, 1) + body[:n * size]


def seek_blob(pvbr):
    body = _body(pvbr)
    return b"".join(struct.pack("<I", struct.unpack_from(">I", body, i)[0]) for i in range(0, len(body) - 3, 4))


def cue_ext_blob(cues):
    """0x2b04 reply body: one variable-length little-endian entry per hot cue / memory cue / loop (layout from Deep Symmetry's
    analysis: length 0x00, hot cue number 0x04, kind 0x06 (1 memory, 2 loop), start 0x0c, loop end 0x10, comment length 0x48).
    Times in milliseconds. Unverified on hardware."""
    out, n = bytearray(), 0
    for c in cues:
        hot = int(c["num"] or 0) if c["kind"] == "hot" else 0
        if c["kind"] == "hot" and not 1 <= hot <= 8:
            continue
        kind = 2 if (c.get("end_ms") or -1) > c["start_ms"] else 1
        e = bytearray(0x4E)
        struct.pack_into("<I", e, 0, len(e))
        e[4] = hot
        e[6] = kind
        struct.pack_into("<II", e, 0x0C, max(0, int(c["start_ms"])), max(0, int(c["end_ms"])) if kind == 2 else 0xFFFFFFFF)
        out += e
        n += 1
    return bytes(out), n


class Source:
    """Keeps a fresh Library snapshot: reloaded when the database file changes (at most every few seconds)."""

    def __init__(self, path=None):
        self.path = pathlib.Path(path) if path else db.HOME / "library.db"
        self._lib, self._stamp, self._checked = None, None, 0
        self._lock = threading.Lock()
        self._anlz = {}

    def _db_stamp(self):
        st = []
        for suffix in ("", "-wal"):
            try:
                s = pathlib.Path(str(self.path) + suffix).stat()
                st.append((s.st_mtime_ns, s.st_size))
            except OSError:
                st.append(None)
        return tuple(st)

    def get(self):
        with self._lock:
            now = time.monotonic()
            if self._lib is None or now - self._checked > 3:
                self._checked = now
                stamp = self._db_stamp()
                if stamp != self._stamp or self._lib is None:
                    self._lib, self._stamp, self._anlz = Library.load(self.path), stamp, {}
            return self._lib

    def analysis(self, tid):
        lib = self.get()
        with self._lock:
            if tid in self._anlz:
                return self._anlz[tid]
        a = lib.analysis(tid)
        with self._lock:
            if len(self._anlz) > 64:
                self._anlz.clear()
            self._anlz[tid] = a
        return a
