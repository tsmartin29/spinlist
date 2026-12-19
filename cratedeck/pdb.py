"""Pioneer DeviceSQL export.pdb reader.

Layout knowledge from the public Deep Symmetry "crate-digger" analysis, validated
against a known-good CDJ-3000 USB export.
"""
import struct
from dataclasses import dataclass, field

PAGE = 4096
HEAP = 0x28
T_TRACKS, T_GENRES, T_ARTISTS, T_ALBUMS, T_LABELS, T_KEYS, T_COLORS = 0, 1, 2, 3, 4, 5, 6
T_PLTREE, T_PLENT = 7, 8
T_ARTWORK, T_COLUMNS = 13, 16
T_HIST_PL, T_HIST_ENT, T_HISTORY = 17, 18, 19


def read_str(b, off):
    """Decode a DeviceSQL string at absolute offset `off` in bytes `b`."""
    h = b[off]
    if h & 1:                      # short ASCII
        n = (h >> 1) - 1
        return b[off + 1: off + 1 + n].decode("latin-1")
    if h == 0x40:                  # long ASCII
        n = struct.unpack_from("<H", b, off + 1)[0] - 4
        return b[off + 4: off + 4 + n].decode("latin-1")
    if h == 0x90:                  # UTF-16LE
        n = struct.unpack_from("<H", b, off + 1)[0] - 4
        return b[off + 4: off + 4 + n].decode("utf-16le")
    raise ValueError(f"bad string header {h:#x} at {off}")


def enc_str(s):
    if s == "":
        return b"\x03"
    if s.isascii():
        raw = s.encode("ascii")
        if len(raw) <= 126:
            return bytes([((len(raw) + 1) << 1) | 1]) + raw
        return b"\x40" + struct.pack("<H", len(raw) + 4) + b"\x00" + raw
    raw = s.encode("utf-16le")
    return b"\x90" + struct.pack("<H", len(raw) + 4) + b"\x00" + raw


@dataclass
class Page:
    index: int
    type: int
    next: int
    seq: int
    flags: int
    raw: bytes
    rows: list = field(default_factory=list)   # list of (row_offset_in_page, present)


def parse_pages(data):
    ntables = struct.unpack_from("<I", data, 8)[0]
    tables = []
    for i in range(ntables):
        t, _e, first, last = struct.unpack_from("<IIII", data, 28 + 16 * i)
        tables.append((t, first, last))
    pages = {}
    for i in range(len(data) // PAGE):
        raw = data[i * PAGE:(i + 1) * PAGE]
        _z, idx, typ, nxt, seq = struct.unpack_from("<IIIII", raw, 0)
        if idx != i:
            continue
        flags = raw[0x1b]
        n = (raw[0x18] | raw[0x19] << 8 | raw[0x1a] << 16) & 0x1fff
        p = Page(idx, typ, nxt, seq, flags, raw)
        if not (flags & 0x40):     # data page (0x40 bit == index/strange page)
            groups = (n + 15) // 16
            for g in range(groups):
                base = PAGE - g * 0x24
                present = struct.unpack_from("<H", raw, base - 4)[0]
                for r in range(min(16, n - g * 16)):
                    off = struct.unpack_from("<H", raw, base - 6 - 2 * r)[0]
                    p.rows.append((off, bool(present >> r & 1)))
        pages[i] = p
    return tables, pages


def table_rows(tables, pages, ttype):
    """Yield (page, abs bytes offset) for every present row of a table, following page chain."""
    for t, first, last in tables:
        if t != ttype:
            continue
        idx, seen = first, set()
        while idx in pages and idx not in seen:
            seen.add(idx)
            p = pages[idx]
            for off, present in p.rows:
                if present:
                    yield p, HEAP + off
            if idx == last:
                break
            idx = p.next


TRACK_STR = ["isrc", "texter", "u2", "u3", "u4", "message", "kuvo_public", "autoload_hotcues",
             "u5", "u6", "date_added", "release_date", "mix_name", "u7", "analyze_path",
             "analyze_date", "comment", "title", "u8", "filename", "file_path"]


def parse_track(raw, o):
    u16 = lambda x: struct.unpack_from("<H", raw, o + x)[0]
    u32 = lambda x: struct.unpack_from("<I", raw, o + x)[0]
    t = dict(subtype=u16(0), index_shift=u16(2), bitmask=u32(4), sample_rate=u32(8),
             composer_id=u32(0xc), file_size=u32(0x10), artwork_id=u32(0x1c), key_id=u32(0x20),
             orig_artist_id=u32(0x24), label_id=u32(0x28), remixer_id=u32(0x2c),
             bitrate=u32(0x30), track_number=u32(0x34), tempo=u32(0x38), genre_id=u32(0x3c),
             album_id=u32(0x40), artist_id=u32(0x44), id=u32(0x48), disc=u16(0x4c),
             play_count=u16(0x4e), year=u16(0x50), sample_depth=u16(0x52), duration=u16(0x54),
             color_id=raw[o + 0x58], rating=raw[o + 0x59], file_type=u16(0x5a),
             h14=u32(0x14), h18=u16(0x18), h1a=u16(0x1a), u56=u16(0x56), u5c=u16(0x5c))
    offs = struct.unpack_from("<21H", raw, o + 0x5e)
    for name, so in zip(TRACK_STR, offs):
        if name == "isrc" and raw[o + so] == 0x90 and raw[o + so + 4] == 3:
            n = struct.unpack_from("<H", raw, o + so + 1)[0]
            t[name] = raw[o + so + 5: o + so + n - 1].decode("ascii")
        else:
            t[name] = read_str(raw, o + so)
    return t


def parse_named(raw, o, kind):
    """artists/albums/genres/labels/keys/colors rows -> dict"""
    if kind == "genre" or kind == "label":
        return dict(id=struct.unpack_from("<I", raw, o)[0], name=read_str(raw, o + 4))
    if kind == "artist":
        sub, shift, aid = struct.unpack_from("<HHI", raw, o)
        so = raw[o + 9] if sub == 0x60 else struct.unpack_from("<H", raw, o + 10)[0]
        if sub == 0x60:
            so = raw[o + 9]
        return dict(id=aid, name=read_str(raw, o + so))
    if kind == "album":
        sub, shift, unk, aid = struct.unpack_from("<HHII", raw, o)[:4] if False else (0, 0, 0, 0)
        sub = struct.unpack_from("<H", raw, o)[0]
        artist_id, aid = struct.unpack_from("<II", raw, o + 8)
        so = raw[o + 21] if sub == 0x80 else struct.unpack_from("<H", raw, o + 22)[0]
        return dict(id=aid, artist_id=artist_id, name=read_str(raw, o + so))
    if kind == "key":
        kid, kid2 = struct.unpack_from("<II", raw, o)
        return dict(id=kid, name=read_str(raw, o + 8))
    if kind == "color":
        cid = raw[o + 5]
        return dict(id=cid, name=read_str(raw, o + 8))
    raise ValueError(kind)


def parse_playlist_node(raw, o):
    parent, _u, sort, nid, is_folder = struct.unpack_from("<IIIII", raw, o)
    return dict(parent_id=parent, sort=sort, id=nid, is_folder=bool(is_folder),
                name=read_str(raw, o + 20))


def parse_playlist_entry(raw, o):
    entry, track, plid = struct.unpack_from("<III", raw, o)
    return dict(entry=entry, track_id=track, playlist_id=plid)


class Pdb:
    def __init__(self, path):
        self.data = open(path, "rb").read()
        self.tables, self.pages = parse_pages(self.data)

    def rows(self, ttype):
        for p, off in table_rows(self.tables, self.pages, ttype):
            yield p.raw, off

    def tracks(self):
        return [parse_track(r, o) for r, o in self.rows(T_TRACKS)]

    def named(self, ttype, kind):
        return [parse_named(r, o, kind) for r, o in self.rows(ttype)]

    def playlists(self):
        return [parse_playlist_node(r, o) for r, o in self.rows(T_PLTREE)]

    def entries(self):
        return [parse_playlist_entry(r, o) for r, o in self.rows(T_PLENT)]
