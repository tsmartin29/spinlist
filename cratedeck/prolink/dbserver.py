"""dbserver: how players browse LINK EXPORT and fetch track data. TCP 12523 tells a player which port the dbserver is on;
each player then keeps one connection open and pipelines requests on it."""
import socket
import struct
import threading

from . import dbmsg
from . import library as L

DISCOVERY_PORT = 12523

R_SETUP, R_TEARDOWN = 0x0000, 0x0100
R_ROOT, R_ARTISTS, R_ALBUMS, R_TRACKS = 0x1000, 0x1002, 0x1003, 0x1004
R_ALBUMS_BY_ARTIST, R_TRACKS_BY_ALBUM, R_PLAYLIST, R_TRACKS_BY_ARTIST_ALBUM, R_SORT = 0x1102, 0x1103, 0x1105, 0x1202, 0x1400
R_METADATA, R_ARTWORK, R_PREVIEW, R_UPLOAD_PREVIEW, R_TRACK_INFO, R_CUES = 0x2002, 0x2003, 0x2004, 0x2005, 0x2102, 0x2104
R_BEATGRID, R_SEEK, R_DETAIL, R_CUES_EXT, R_TAG, R_TAG_2EX = 0x2204, 0x2504, 0x2904, 0x2B04, 0x2C04, 0x2D04
R_RENDER, R_PREPARE_3007, R_PREPARE_3100 = 0x3000, 0x3007, 0x3100
OK, MENU_HEADER, MENU_ITEM, MENU_FOOTER = 0x4000, 0x4001, 0x4101, 0x4201
A_ARTWORK, A_PREVIEW, A_SEEK, A_BEATGRID, A_CUES, A_DETAIL, A_CUES_EXT, A_TAG = 0x4002, 0x4402, 0x4502, 0x4602, 0x4702, 0x4A02, 0x4E02, 0x4F02
NOT_FOUND = 0x32


def fourcc(v):
    return struct.pack("<I", v).decode("latin-1")


class Session:
    """One player's connection: remembers the last prepared menu per menu location until the player renders it."""

    def __init__(self, source, number, log):
        self.source, self.number, self.log = source, number, log
        self.menus = {}

    def _ok(self, txid, req, n):
        return [(txid, OK, [req, n])]

    def _prepare(self, txid, req, loc, items):
        self.menus[loc] = items
        return self._ok(txid, req, len(items))

    def _not_found(self, txid, req, resp, trailing=False):
        return [(txid, resp, [req, NOT_FOUND, 0, b""] + ([0] if trailing else []))]

    def _data(self, txid, req, resp, blob, tail=None):
        return [(txid, resp, [req, 0, len(blob), blob] + ([] if tail is None else [tail]))]

    def handle(self, txid, req, args):
        if req == R_SETUP:
            return [(txid, R_SETUP, [self.number] + args[1:2])]
        if req == R_TEARDOWN:
            return None
        if not args:
            return self._ok(txid, req, 0)
        dmst = args[0] if isinstance(args[0], int) else 0
        loc = (dmst >> 16) & 0xFF
        num = lambda i: args[i] if i < len(args) and isinstance(args[i], int) else 0
        lib = self.source.get()
        if req in (R_PREPARE_3007, R_PREPARE_3100, R_UPLOAD_PREVIEW):
            return self._ok(txid, req, 0)
        if req == R_RENDER:
            items = self.menus.get(loc, [])
            off, lim = num(1), num(2)
            off = min(off, len(items))
            end = len(items) if lim <= 0 else min(len(items), off + lim)
            out = [(txid, MENU_HEADER, [1, 0])]
            out += [(txid, MENU_ITEM, it) for it in items[off:end]]
            return out + [(txid, MENU_FOOTER, [])]
        if req == R_ROOT:
            return self._prepare(txid, req, loc, lib.root_menu())
        if req == R_SORT:
            return self._prepare(txid, req, loc, lib.sort_menu())
        if req == R_ARTISTS:
            return self._prepare(txid, req, loc, lib.artist_menu())
        if req == R_ALBUMS:
            return self._prepare(txid, req, loc, lib.album_menu())
        if req == R_TRACKS:
            return self._prepare(txid, req, loc, lib.all_tracks())
        if req == R_ALBUMS_BY_ARTIST:
            return self._prepare(txid, req, loc, lib.album_menu(num(2)))
        if req == R_TRACKS_BY_ALBUM:
            return self._prepare(txid, req, loc, lib.tracks_where(album_id=num(2)))
        if req == R_TRACKS_BY_ARTIST_ALBUM:
            return self._prepare(txid, req, loc, lib.tracks_where(artist_id=num(2), album_id=num(3)))
        if req == R_PLAYLIST:
            return self._prepare(txid, req, loc, lib.playlist_menu(num(2), num(3) == 1))
        if req in (R_METADATA, R_TRACK_INFO):
            items = lib.metadata(num(1)) if req == R_METADATA else lib.track_info(num(1))
            if items is None:
                self.menus[loc] = []
                return self._ok(txid, req, 0xFFFFFFFF)
            if req == R_TRACK_INFO:
                t = lib.tracks[num(1)]
                self.log(f"player {dmst >> 24} is loading “{t['title']}”")
            return self._prepare(txid, req, loc, items)
        if req == R_ARTWORK:
            return self._not_found(txid, req, A_ARTWORK)
        a = self.source.analysis(num(2) if req == R_PREVIEW else num(1))
        dat, ext, ex2 = a.get("DAT", {}), a.get("EXT", {}), a.get("2EX", {})
        if req in (R_TAG, R_TAG_2EX):
            tag, kind = fourcc(num(2)), fourcc(num(3)).rstrip("\0")      # little-endian: 0x34565750 = "PWV4"
            sec = {"DAT": dat, "EXT": ext, "2EX": ex2}.get(kind, {}).get(tag)
            return self._data(txid, req, A_TAG, L.tag_blob(sec), 1) if sec else self._not_found(txid, req, A_TAG, True)
        if req == R_BEATGRID:
            b = L.beat_grid_blob(dat["PQTZ"]) if "PQTZ" in dat else None
            return self._data(txid, req, A_BEATGRID, b, 0) if b else self._not_found(txid, req, A_BEATGRID)
        if req == R_PREVIEW:
            return self._data(txid, req, A_PREVIEW, L.preview_blob(dat["PWAV"], dat.get("PWV2"))) if "PWAV" in dat else \
                self._not_found(txid, req, A_PREVIEW)
        if req == R_DETAIL:
            b = L.detail_blob(ext["PWV3"]) if "PWV3" in ext else None
            return self._data(txid, req, A_DETAIL, b) if b else self._not_found(txid, req, A_DETAIL)
        if req == R_SEEK:
            return self._data(txid, req, A_SEEK, L.seek_blob(dat["PVBR"])) if "PVBR" in dat else self._not_found(txid, req, A_SEEK)
        if req == R_CUES_EXT:
            blob, n = L.cue_ext_blob(lib.cues(num(1))) if num(1) in lib.tracks else (b"", 0)
            return [(txid, A_CUES_EXT, [req, 0, len(blob), blob, n])]
        if req == R_CUES:
            return self._not_found(txid, req, A_CUES)
        self.log(f"unsupported request {req:#06x}: answered empty")
        return self._ok(txid, req, 0)


class DBServer:
    def __init__(self, source, number, bind_ip, log):
        self.source, self.number, self.log = source, number, log
        self.bind_ip = bind_ip
        self.stop = threading.Event()
        self.disc = self._listen(DISCOVERY_PORT)
        self.main = self._listen(0)
        self.port = self.main.getsockname()[1]
        self.threads = [threading.Thread(target=self._accept, args=(self.disc, self._discovery), daemon=True, name="prolink-db-disc"),
                        threading.Thread(target=self._accept, args=(self.main, self._session), daemon=True, name="prolink-db")]
        self.sessions = 0

    def _listen(self, port):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.bind_ip, port))
        s.listen(16)
        s.settimeout(0.5)
        return s

    def start(self):
        for t in self.threads:
            t.start()

    def close(self):
        self.stop.set()
        for s in (self.disc, self.main):
            try:
                s.close()
            except OSError:
                pass

    def _accept(self, sock, fn):
        while not self.stop.is_set():
            try:
                c, addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            c.settimeout(None)
            threading.Thread(target=self._guard, args=(fn, c, addr), daemon=True, name="prolink-db-conn").start()

    def _guard(self, fn, c, addr):
        try:
            fn(c, addr)
        except (dbmsg.Closed, ConnectionError, OSError):
            pass
        except Exception as e:                       # never let one bad request take the server down
            self.log(f"dbserver error from {addr[0]}: {e!r}")
        finally:
            try:
                c.close()
            except OSError:
                pass

    def _discovery(self, c, addr):
        c.settimeout(3)
        r = dbmsg.Reader(c)
        if r.take(len(dbmsg.DISCOVERY_QUERY)) == dbmsg.DISCOVERY_QUERY:
            c.sendall(struct.pack(">H", self.port))

    def _session(self, c, addr):
        r = dbmsg.Reader(c)
        greeting = r.field()                          # number 1
        c.sendall(dbmsg.num4(greeting[1]))
        self.sessions += 1
        s = Session(self.source, self.number, self.log)
        while not self.stop.is_set():
            txid, req, args = r.message()
            out = s.handle(txid, req, args)
            if out is None:
                return
            c.sendall(b"".join(dbmsg.encode(t, m, a) for t, m, a in out))
