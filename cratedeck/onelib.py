"""OneLibrary (exportLibrary.db) writer/reader for CDJ-3000X, Opus Quad, XDJ-AZ, Omnis-DUO.

SQLCipher database; key and cipher settings as used by Rekordbox's own exports.
"""
import json
import os
import pathlib

from sqlcipher3 import dbapi2 as sqlite3

KEY = "r8gddnr4k847830ar6cqzbkk0el6qytmb3trbbx805jm74vez64i5o8fnrqryqls"
RES = pathlib.Path(__file__).parent / "resources"


def _connect(path, create=False):
    con = sqlite3.connect(str(path))
    con.execute(f"PRAGMA key='{KEY}'")
    con.execute("PRAGMA cipher_compatibility=4")
    return con


def mytag_master_dbid():
    """The My Tag master DBID stored in RES/exportExt.pdb (table 7, first row, u32 at 0x18), the file the exporter copies to
    every stick unchanged. OneLibrary property.myTagMasterDBID must hold the same value (rekordbox's own exports agree)."""
    import struct
    d = (RES / "exportExt.pdb").read_bytes()
    page = struct.unpack_from("<I", d, 28 + 16 * 7 + 8)[0]               # table 7 first page (its index page)
    page = struct.unpack_from("<I", d, page * 4096 + 0x0c)[0]           # -> first data page
    return struct.unpack_from("<I", d, page * 4096 + 0x28 + 0x18)[0]


def read_all(path):
    con = _connect(path)
    out = {}
    for (t,) in con.execute("select name from sqlite_master where type='table'").fetchall():
        cols = [r[1] for r in con.execute(f"pragma table_info({t})")]
        out[t] = [dict(zip(cols, r)) for r in con.execute(f"select * from {t}")]
    con.close()
    return out


def write_onelib(path, m):
    """m: dict with lists: contents, artists, albums, genres, labels, keys, playlists, playlist_content,
    images, cues (optional), menu_rows (optional) and property dict. Rows are dicts keyed by column name."""
    path = pathlib.Path(path)
    if path.exists():
        path.unlink()
    con = _connect(path, create=True)
    con.executescript((RES / "onelib_schema.sql").read_text())
    static = json.loads((RES / "onelib_static.json").read_text())

    def put(table, rows):
        if not rows:
            return
        cols = list(rows[0].keys())
        con.executemany(f"insert into {table}({','.join(cols)}) values({','.join('?' * len(cols))})",
                        [[r.get(c) for c in cols] for r in rows])

    menu = m.get("menu_rows") or {}                     # the player's category/sort menu (cdjmenu.py); absent = Rekordbox's fixed rows
    for t in ("menuItem", "category", "sort", "myTag", "color"):
        cols, rows = static[t]["cols"], static[t]["rows"]
        put(t, menu.get(t) or [dict(zip(cols, r)) for r in rows])
    put("key", m["keys"])
    for t, k in (("artist", "artists"), ("album", "albums"), ("genre", "genres"), ("label", "labels"),
                 ("image", "images"), ("content", "contents"), ("playlist", "playlists"),
                 ("playlist_content", "playlist_content"), ("cue", "cues")):
        put(t, m.get(k, []))
    prop = dict(zip(static["property"]["cols"], static["property"]["rows"][0]))
    prop.update(m.get("property", {}))
    prop["numberOfContents"] = len(m["contents"])
    put("property", [prop])
    prop["myTagMasterDBID"] = mytag_master_dbid()       # always the exportExt.pdb value shipped beside it
    con.commit()
    con.close()
    # Journal mode stays DELETE. rekordbox 7 writes WAL, but a WAL file without its -shm/-wal sidecars cannot be opened
    # from read-only media (rekordbox's own file fails the same way), while DELETE mode is what CDJs already read from
    # SpinList sticks. Checked 2026-10-10; revisit only if rekordbox is shown to object to DELETE mode.
    return path
