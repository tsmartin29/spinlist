"""Pioneer DeviceSQL export.pdb writer.

Row and page encoders are validated against a known-good CDJ-3000 export by
re-encoding every parsed row (see tests/test_pdb_roundtrip.py).
"""
import struct
from .pdb import (PAGE, HEAP, enc_str, T_TRACKS, T_GENRES, T_ARTISTS, T_ALBUMS, T_LABELS,
                  T_KEYS, T_COLORS, T_PLTREE, T_PLENT, T_ARTWORK, TRACK_STR)


def pad4(b):
    return b + b"\x00" * (-len(b) % 4)


def enc_track(t, idx):
    fixed = bytearray(0x5e)
    struct.pack_into("<HHIII", fixed, 0, 0x24, (idx << 5) & 0xffff, t.get("bitmask", 788224),
                     t["sample_rate"], t.get("composer_id", 0))
    struct.pack_into("<I", fixed, 0x10, t["file_size"])
    struct.pack_into("<I", fixed, 0x14, t.get("h14", 0))
    struct.pack_into("<HH", fixed, 0x18, t.get("h18", 0x9b93), t.get("h1a", 0xc00e))
    struct.pack_into("<IIIII", fixed, 0x1c, t.get("artwork_id", 0), t.get("key_id", 0),
                     t.get("orig_artist_id", 0), t.get("label_id", 0), t.get("remixer_id", 0))
    struct.pack_into("<IIIIIII", fixed, 0x30, t["bitrate"], t.get("track_number", 0), t["tempo"],
                     t.get("genre_id", 0), t.get("album_id", 0), t.get("artist_id", 0), t["id"])
    struct.pack_into("<HHHHHH", fixed, 0x4c, t.get("disc", 0), t.get("play_count", 0),
                     t.get("year", 0), t["sample_depth"], t["duration"], t.get("u56", 0x29))
    fixed[0x58] = t.get("color_id", 0)
    fixed[0x59] = t.get("rating", 0)
    struct.pack_into("<HH", fixed, 0x5a, t["file_type"], t.get("u5c", 3))
    strings, offs, pos = b"", [], 0x88
    for name in TRACK_STR:
        if not enc_str(t.get(name, ""))[0] & 1 and name != "isrc":   # long strings are 4-byte aligned
            gap = -pos % 4
            strings += b"\x00" * gap
            pos += gap
        offs.append(pos)
        if name == "isrc" and t.get("isrc"):
            raw = t["isrc"].encode("ascii")
            s = b"\x90" + struct.pack("<H", len(raw) + 6) + b"\x00\x03" + raw + b"\x00"
        else:
            s = enc_str(t.get(name, ""))
        strings += s
        pos += len(s)
    return pad4(bytes(fixed) + struct.pack("<21H", *offs) + strings)


def enc_artist(a, idx):
    name = a["name"]
    s = enc_str(name)
    if len(s) > 254:
        return pad4(struct.pack("<HHIBBH", 0x64, (idx << 5) & 0xffff, a["id"], 3, 0, 0x0c) + s)
    if s[0] & 1:
        return pad4(struct.pack("<HHIBB", 0x60, (idx << 5) & 0xffff, a["id"], 3, 0x0a) + s)
    return pad4(struct.pack("<HHIBBH", 0x60, (idx << 5) & 0xffff, a["id"], 3, 0x0c, 0) + s)


def enc_album(a, idx):
    s = enc_str(a["name"])
    if s[0] & 1:
        return pad4(struct.pack("<HHIIIIBB", 0x80, (idx << 5) & 0xffff, 0, a.get("artist_id", 0),
                                a["id"], 0, 3, 0x16) + s)
    return pad4(struct.pack("<HHIIIIBBH", 0x80, (idx << 5) & 0xffff, 0, a.get("artist_id", 0),
                            a["id"], 0, 3, 0x18, 0) + s)


def enc_idname(a, idx):          # genre / label
    return pad4(struct.pack("<I", a["id"]) + enc_str(a["name"]))


def enc_key(a, idx):
    return pad4(struct.pack("<II", a["id"], a["id"]) + enc_str(a["name"]))


def enc_color(a, idx):
    return pad4(struct.pack("<IBBH", 0, a["id"], a["id"], 0) + enc_str(a["name"]))


def enc_pltree(n, idx):
    return pad4(struct.pack("<IIIII", n["parent_id"], 0, n["sort"], n["id"], 1 if n["is_folder"] else 0)
                + enc_str(n["name"]))


def enc_plent(e, idx):
    return struct.pack("<III", e["entry"], e["track_id"], e["playlist_id"])


def enc_artwork(a, idx):
    return pad4(struct.pack("<I", a["id"]) + enc_str(a["path"]))


ENC = {T_TRACKS: enc_track, T_GENRES: enc_idname, T_ARTISTS: enc_artist, T_ALBUMS: enc_album,
       T_LABELS: enc_idname, T_KEYS: enc_key, T_COLORS: enc_color, T_PLTREE: enc_pltree,
       T_PLENT: enc_plent, T_ARTWORK: enc_artwork}


def build_data_page(index, ttype, nxt, seq, rows_bytes):
    """rows_bytes: list of already-encoded rows. Returns 4096 bytes."""
    n = len(rows_bytes)
    heap = b"".join(rows_bytes)
    groups = (n + 15) // 16
    idx_size = 2 * n + 4 * groups
    used = len(heap)
    free = PAGE - HEAP - used - idx_size
    if free < 0:
        raise ValueError("page overflow")
    page = bytearray(PAGE)
    struct.pack_into("<IIIII", page, 0, 0, index, ttype, nxt, seq)
    v = (n & 0x1fff) | ((n & 0x7ff) << 13)
    page[0x18:0x1b] = v.to_bytes(3, "little")
    page[0x1b] = 0x24
    # rekordbox's own fresh export: the "last transaction" wrote every row of the page (count n, first row 0), and each row
    # group's transaction flags (the u16 after the presence flags) equal its presence flags. The old 1 / n-1 with all-zero
    # transaction flags described a transaction that touched no row.
    struct.pack_into("<HHHH", page, 0x1c, free, used, n, 0)
    page[HEAP:HEAP + used] = heap
    off = 0
    offsets = []
    for r in rows_bytes:
        offsets.append(off)
        off += len(r)
    for g in range(groups):
        base = PAGE - g * 0x24
        cnt = min(16, n - g * 16)
        for r in range(cnt):
            struct.pack_into("<H", page, base - 6 - 2 * r, offsets[g * 16 + r])
        struct.pack_into("<HH", page, base - 4, (1 << cnt) - 1, (1 << cnt) - 1)   # presence, transaction flags
    return bytes(page)


IDX_SLOTS = 0x3ec            # index-entry slots in an index page (the 0x3ec rekordbox stores at 0x24)
NO_PAGE = 0x03ffffff


def build_index_page(index, ttype, first_data, data_pages, seq=1):
    """first_data: the table's first data page, or None for an empty table (rekordbox then stores 0x03ffffff).
    The body is 1 header word + IDX_SLOTS entry words (0x38..0xfeb); the last 20 bytes of the page stay zero, exactly as
    rekordbox writes them. (The old code wrote 4 extra 0x1ffffff8 words into that trailer.)"""
    page = bytearray(PAGE)
    nxt = first_data if first_data is not None else NO_PAGE
    struct.pack_into("<IIIII", page, 0, 0, index, ttype, nxt, seq)
    page[0x1b] = 0x64
    count = len(data_pages)
    struct.pack_into("<HHHH", page, 0x20, 1 if count else 0x1fff, 0 if count else 0x1fff, IDX_SLOTS, count)
    struct.pack_into("<IIII", page, 0x28, index, nxt, NO_PAGE, 0)
    words = [(0x1fff << 16) | count] + [(p << 3) | 3 for p in data_pages]
    words += [0x1ffffff8] * (1 + IDX_SLOTS - len(words))
    for k, w in enumerate(words):
        struct.pack_into("<I", page, 0x38 + 4 * k, w & 0xffffffff)
    assert 0x38 + 4 * len(words) == PAGE - 20
    return bytes(page)


def _index_next(index_page_bytes, nxt):
    """An empty table's index page links (at 0x0c) to its in-file empty-candidate page, but keeps 0x03ffffff at 0x2c."""
    b = bytearray(index_page_bytes)
    struct.pack_into("<I", b, 0x0c, nxt)
    return bytes(b)


def history_page(index, nxt, date, seq=7):
    """Table 19 ("history") as rekordbox 7.2.18 writes it on a fresh stick: one deleted and one live row, each holding the
    export date and the library version "1000". SpinList used to leave this table empty."""
    d = date.encode("ascii")
    assert len(d) == 10
    def row(shift, rid):
        return (struct.pack("<HHII", 0x0280, shift, rid, 0) + bytes([0x17]) + d + bytes([0x19, 0x1e, 0x0b]) + b"1000"
                + b"\x03" + b"\x00" * 9)
    rows = [row(0x00, 0), row(0x20, 1)]
    page = bytearray(build_data_page(index, 19, nxt, seq, rows))
    page[0x18:0x1b] = (2 | (1 << 13)).to_bytes(3, "little")     # 2 offsets allocated, 1 live row
    page[0x1b] = 0x34
    struct.pack_into("<HH", page, PAGE - 4, 0x2, 0x3)           # row 0 deleted, row 1 present; both touched
    struct.pack_into("<HH", page, 0x20, 2, 0)
    return bytes(page)


# ---------------------------------------------------------------- file assembly
import json as _json
import pathlib as _pl

_STATIC = {int(k): [bytes.fromhex(h) for h in v] for k, v in
           _json.loads((_pl.Path(__file__).parent / "resources" / "pdb_static_rows.json").read_text()).items()}
_COLUMNS = _STATIC[16]
T_COLUMNS_ROWS = 16
NUM_TABLES = 20
COLORS = ["Pink", "Red", "Orange", "Yellow", "Green", "Aqua", "Blue", "Purple"]


def _paginate(ttype, rows_bytes):
    """Split encoded rows across as few 4 KiB pages as fit. Returns list of row-lists."""
    pages, cur, used = [], [], 0
    for r in rows_bytes:
        need = len(r) + 2
        n = len(cur) + 1
        extra_group = 4 if (n - 1) % 16 == 0 else 0
        if cur and HEAP + used + len(r) + 2 * n + 4 * ((n + 15) // 16) > PAGE:
            pages.append(cur); cur, used = [], 0
            n, extra_group = 1, 4
        cur.append(r); used += len(r)
    if cur:
        pages.append(cur)
    return pages


def assemble_pdb(model):
    """model keys: tracks, genres, artists, albums, labels, keys, colors, playlists, entries, artwork, and optionally menu_rows
    ({17: rows, 18: rows} from cdjmenu.pdb_rows; absent = Rekordbox's fixed menu).
    Every list holds dicts as consumed by the enc_* functions. Returns bytes of a complete export.pdb."""
    per_table = {
        T_TRACKS: model["tracks"], T_GENRES: model["genres"], T_ARTISTS: model["artists"],
        T_ALBUMS: model["albums"], T_LABELS: model["labels"], T_KEYS: model["keys"],
        T_COLORS: model.get("colors") or [{"id": i + 1, "name": n} for i, n in enumerate(COLORS)],
        T_PLTREE: model["playlists"], T_PLENT: model["entries"], T_ARTWORK: model["artwork"],
    }
    encoded = {}
    for tt, items in per_table.items():
        encoded[tt] = [ENC[tt](it, i % 16 if False else _idx_in_page(tt, items, i)) for i, it in enumerate(items)]
    encoded[T_COLUMNS_ROWS] = list(_COLUMNS)
    # decide page grouping first (indices inside a page affect index_shift, so re-encode per page)
    layout = {}
    npage = 1
    for tt in range(NUM_TABLES):
        if tt in per_table:
            items = per_table[tt]
            groups, cur = [], []
            for it in items:
                trial = cur + [it]
                rows = [ENC[tt](x, k) for k, x in enumerate(trial)]
                size = sum(len(r) for r in rows) + 2 * len(rows) + 4 * ((len(rows) + 15) // 16)
                if cur and HEAP + size > PAGE:
                    groups.append(cur); cur = [it]
                else:
                    cur = trial
            if cur:
                groups.append(cur)
            layout[tt] = groups
        elif tt in _STATIC:
            layout[tt] = [None]
        else:
            layout[tt] = []
    T_HISTORY = 19
    layout[T_HISTORY] = ["history"]                      # rekordbox never leaves table 19 empty
    # Page numbers, laid out like rekordbox: each table's index page, then its data pages. A table with no rows gets its own
    # all-zero empty-candidate page right after its index page (inside the file); tables with rows get empty candidates
    # just past the end of the file. (SpinList used to point every empty candidate past EOF and had no zero pages.)
    first, last, pages_of, empty_cand = {}, {}, {}, {}
    for tt in range(NUM_TABLES):
        first[tt] = npage
        npage += 1
        pages_of[tt] = list(range(npage, npage + len(layout[tt])))
        npage += len(layout[tt])
        last[tt] = pages_of[tt][-1] if pages_of[tt] else first[tt]
        if not pages_of[tt]:
            empty_cand[tt] = npage                       # zero page, stays all zero
            npage += 1
    file_pages = npage
    for tt in range(NUM_TABLES):
        if tt not in empty_cand:
            empty_cand[tt] = npage
            npage += 1
    out = bytearray(file_pages * PAGE)
    seq = 2
    for tt in range(NUM_TABLES):
        if pages_of[tt]:
            # rekordbox lists data pages in the index body only for table 19, and stamps that index page with the data page's
            # sequence number (the others keep 1)
            hist = tt == T_HISTORY
            idx = build_index_page(first[tt], tt, pages_of[tt][0], pages_of[tt] if hist else [], seq=seq + 1 if hist else 1)
        else:
            idx = _index_next(build_index_page(first[tt], tt, None, [], seq=1), empty_cand[tt])
        out[first[tt] * PAGE:(first[tt] + 1) * PAGE] = idx
        for k, pno in enumerate(pages_of[tt]):
            nxt = pages_of[tt][k + 1] if k + 1 < len(pages_of[tt]) else empty_cand[tt]
            seq += 1
            if tt == T_HISTORY:
                out[pno * PAGE:(pno + 1) * PAGE] = history_page(pno, nxt, model.get("export_date") or _today(), seq)
                continue
            if tt in _STATIC:
                rows = list((model.get("menu_rows") or {}).get(tt) or _STATIC[tt])   # 17/18: the player's menu (cdjmenu.py)
            else:
                rows = [ENC[tt](x, j) for j, x in enumerate(layout[tt][k])]
            out[pno * PAGE:(pno + 1) * PAGE] = build_data_page(pno, tt, nxt, seq, rows)
    hdr = struct.pack("<IIIIIII", 0, PAGE, NUM_TABLES, npage, 5, seq + 1, 0)   # next_unused: past every empty candidate
    out[0:28] = hdr
    for tt in range(NUM_TABLES):
        struct.pack_into("<IIII", out, 28 + 16 * tt, tt, empty_cand[tt], first[tt], last[tt])
    return bytes(out)


def _today():
    import time
    return time.strftime("%Y-%m-%d")


def _idx_in_page(tt, items, i):
    return 0
