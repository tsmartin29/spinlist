"""The player's browse menu (Rekordbox: Preferences > Devices > Category / Sort) and the DJ name shown when a stick loads.

Request, 9 Oct 2026: let the DJ pick which categories the CDJ's top menu lists (Genre, Artist, BPM, ...), in which order, and
which sort options the player offers inside a list.

Where the menu lives on a stick (decoded 9 Oct 2026 from a Rekordbox export and Rekordbox 7's own master.db settings):
  export.pdb table 17 (rekordcrate calls it "Menu"), one 8-byte row per category:
      u16 column id (table 16 label), u16 category id, u8 info column (Rekordbox djmdCategory.InfoOrder, 99 = none),
      u8 visibility (0 shown, 1 hidden), u16 position (1 = top; 0 when hidden)
  export.pdb table 18, one 8-byte row per sort option:
      u16 column id, u16 sort id, u8 state (0 shown, 1 hidden, 2 shown and used as the list's sub column), u8 position, u16 0
  exportLibrary.db tables category(category_id, menuItem_id, sequenceNo, isVisible) and
      sort(sort_id, menuItem_id, sequenceNo, isVisible, isSelectedAsSubColumn); the category/sort ids are the same as in export.pdb.
Rekordbox's own export also has two visibility values seen only on MATCHING (3) and DATE ADDED (5); a custom menu writes 0/1 there.

Nobody who leaves the setting alone gets anything new: with no setting the fixed rows copied from Rekordbox are written exactly as
before (byte for byte)."""
import json
import pathlib
import struct
import time

from .msgs import Msg

RES = pathlib.Path(__file__).parent / "resources"
KEY = "cdj_menu"
NAME_KEY = "cdj_dj_name"
NAME_MAX = 32
LABELS_KEY = "cdj_labels"          # {category id: "CRATES"}: own text for a menu entry (EXPERIMENT, see column_rows)
LABEL_MAX = 16

_OL = json.loads((RES / "onelib_static.json").read_text())
_PDB = {int(k): [bytes.fromhex(h) for h in v] for k, v in json.loads((RES / "pdb_static_rows.json").read_text()).items()}
_ITEM = {r[0]: r[2].strip("￺￻") for r in _OL["menuItem"]["rows"]}
_LABEL = {"BPM": "BPM", "DJ PLAY COUNT": "DJ play count", "HOT CUE BANK": "Hot cue bank"}


def _label(item_id):
    n = _ITEM[item_id]
    return _LABEL.get(n, n.capitalize())


def _rows(t):
    return [dict(zip(_OL[t]["cols"], r)) for r in _OL[t]["rows"]]


def _default_order(rows, idk):
    shown = sorted((r for r in rows if r["isVisible"]), key=lambda r: r["sequenceNo"])
    return [r[idk] for r in shown]


CATEGORIES = [dict(id=r["category_id"], label=_label(r["menuItem_id"]), word=_ITEM[r["menuItem_id"]]) for r in _rows("category")]
_CAT_ITEM = {r["category_id"]: r["menuItem_id"] for r in _rows("category")}
SORTS = [dict(id=r["sort_id"], label=_label(r["menuItem_id"])) for r in _rows("sort")]
DEFAULT = dict(categories=_default_order(_rows("category"), "category_id"), sorts=_default_order(_rows("sort"), "sort_id"))
_CAT_IDS = {c["id"] for c in CATEGORIES}
_SORT_IDS = {s["id"] for s in SORTS}
# "SpinList pick" (one click in the panel): built for the booth. Playlists first, then the CDJ-3000's Matching, Key and BPM for mixing,
# Genre and Date added for digging, Search and History last. Album, Folder and the rarely used lists are off.
PICK = dict(categories=[5, 26, 12, 6, 1, 27, 2, 4, 18, 22],     # Playlist, Matching, Key, BPM, Genre, Date added, Artist, Track, Search, History
            sorts=[0, 1, 2, 12, 17, 16, 4])                     # Default, Alphabet, Artist, Key, Date added, DJ play count, BPM
# Sort options are a plain checklist (few options); the player lists the ticked ones in this order.
SORT_ORDER = DEFAULT["sorts"] + [s["id"] for s in SORTS if s["id"] not in DEFAULT["sorts"]]


def clean(cfg):
    """Validated copy of a menu setting, or None for 'Rekordbox default'. Raises ValueError on an unusable choice."""
    if not cfg:
        return None
    cats = list(dict.fromkeys(int(c) for c in cfg.get("categories", []) if int(c) in _CAT_IDS))
    picked = {int(s) for s in cfg.get("sorts", []) if int(s) in _SORT_IDS}
    sorts = [s for s in SORT_ORDER if s in picked]
    if not cats:
        raise ValueError(Msg("Tick at least one category for the player's menu.", "cdjmenu.err.one_category"))
    if not sorts:
        raise ValueError(Msg("Tick at least one sort option.", "cdjmenu.err.one_sort"))
    return dict(categories=cats, sorts=sorts)


def clean_labels(labels):
    """{category id: label} with only real categories, tidied to the CDJ's capitals. Empty text = the player's own word."""
    out = {}
    for k, v in (labels or {}).items():
        cid = int(k)
        txt = " ".join(str(v or "").upper().split())
        if cid not in _CAT_IDS or not txt:
            continue
        if not all(32 <= ord(ch) < 127 for ch in txt):
            raise ValueError(Msg("Menu names can use plain letters, numbers and punctuation only (no accents or emoji).", "cdjmenu.err.label_chars"))
        if len(txt) > LABEL_MAX:
            raise ValueError(Msg(f"Menu names can be at most {LABEL_MAX} characters.", "cdjmenu.err.label_len", max=LABEL_MAX))
        if txt != _ITEM[_CAT_ITEM[cid]]:
            out[str(cid)] = txt
    return out


def get_labels(con):
    from . import db
    try:
        return {int(k): v for k, v in clean_labels(db.get_setting(con, LABELS_KEY, None)).items()}
    except (ValueError, TypeError, AttributeError):
        return {}


def get(con):
    from . import db
    try:
        return clean(db.get_setting(con, KEY, None))
    except (ValueError, TypeError, AttributeError):
        return None


def state(con):
    """What the CDJ menu panel shows."""
    from . import db
    cfg = get(con)
    return dict(custom=cfg is not None, chosen=cfg or DEFAULT, default=DEFAULT, pick=clean(PICK), categories=CATEGORIES,
                sorts=[next(s for s in SORTS if s["id"] == i) for i in SORT_ORDER], labels=get_labels(con), label_max=LABEL_MAX, dj_name=db.get_setting(con, NAME_KEY, "") or "",
                dj_name_max=NAME_MAX)


def save(con, body):
    from . import db
    if body.get("reset"):
        con.execute("delete from settings where k=?", (KEY,))
        con.commit()
    elif "categories" in body or "sorts" in body:
        db.set_setting(con, KEY, clean(body))
    if "labels" in body:
        db.set_setting(con, LABELS_KEY, clean_labels(body["labels"]))
    if body.get("reset"):
        con.execute("delete from settings where k=?", (LABELS_KEY,))
        con.commit()
    if "dj_name" in body:
        db.set_setting(con, NAME_KEY, clean_name(body["dj_name"]))
    return state(con)


# ------------------------------------------------------------------ export.pdb rows (tables 17 and 18)
def column_rows(labels, markers=True):
    """export.pdb table 16 (the menu's words) with the DJ's own words, or None when there are none.
    Row: u16 column id, u16 kind, then the word as a UTF-16 DeviceSQL string (0x90, u16 length + 4, 0x00), Rekordbox wraps it in
    U+FFFA ... U+FFFB. EXPERIMENT (9 Oct 2026): whether a CDJ shows these words or draws its own built-in ones is NOT KNOWN yet;
    `markers=False` writes the bare word, for testing which form a player accepts."""
    if not labels:
        return None
    by_item = {_CAT_ITEM[c]: t for c, t in labels.items()}
    out = []
    for r in _PDB[16]:
        col, kind = struct.unpack_from("<HH", r)
        if col not in by_item:
            out.append(r)
            continue
        txt = ("\ufffa" + by_item[col] + "\ufffb") if markers else by_item[col]
        raw = txt.encode("utf-16le")
        row = struct.pack("<HH", col, kind) + b"\x90" + struct.pack("<H", len(raw) + 4) + b"\x00" + raw
        out.append(row + b"\x00" * (-len(row) % 4))
    return out


def pdb_rows(cfg, labels=None):
    """{16: rows, 17: rows, 18: rows} for a custom menu, or None to keep Rekordbox's fixed rows. Row order and every other byte
    stay as Rekordbox wrote them."""
    cols = column_rows(labels)
    if not cfg:
        return {16: cols} if cols else None
    pos_c = {c: i + 1 for i, c in enumerate(cfg["categories"])}
    pos_s = {s: i + 1 for i, s in enumerate(cfg["sorts"])}
    cats = []
    for r in _PDB[17]:
        col, cid, info, _vis, _pos = struct.unpack("<HHBBH", r)
        cats.append(struct.pack("<HHBBH", col, cid, info, 0 if cid in pos_c else 1, pos_c.get(cid, 0)))
    sorts = []
    for r in _PDB[18]:
        col, sid, st, _pos, pad = struct.unpack("<HHBBH", r)
        if sid in pos_s:
            st, pos = (2 if st == 2 else 0), pos_s[sid]
        else:
            st, pos = 1, 0
        sorts.append(struct.pack("<HHBBH", col, sid, st, pos, pad))
    out = {17: cats, 18: sorts}
    if cols:
        out[16] = cols
    return out


# ------------------------------------------------------------------ exportLibrary.db rows
def onelib_rows(cfg, labels=None):
    """{'category': rows, 'sort': rows, 'menuItem': rows} as dicts for onelib.write_onelib, or None to keep the fixed rows."""
    items = None
    if labels:
        by_item = {_CAT_ITEM[c]: t for c, t in labels.items()}
        items = [dict(r, name="\ufffa" + by_item[r["menuItem_id"]] + "\ufffb") if r["menuItem_id"] in by_item else r for r in _rows("menuItem")]
    if not cfg:
        return dict(menuItem=items) if items else None
    pos_c = {c: i + 1 for i, c in enumerate(cfg["categories"])}
    pos_s = {s: i + 1 for i, s in enumerate(cfg["sorts"])}
    cats = [dict(r, sequenceNo=pos_c.get(r["category_id"], 0), isVisible=1 if r["category_id"] in pos_c else 0) for r in _rows("category")]
    sorts = [dict(r, sequenceNo=pos_s.get(r["sort_id"], 0), isVisible=1 if r["sort_id"] in pos_s else 0) for r in _rows("sort")]
    return dict(category=cats, sort=sorts, **(dict(menuItem=items) if items else {}))


# ------------------------------------------------------------------ DJ name (PIONEER/djprofile.nxs)
# 160 bytes, decoded from a Rekordbox stick: u16 BE 0x0045, u16 BE 0x00c8, u48 BE save time (ms since 1970), zeros,
# 4 bytes at 0x1c of unknown meaning (not a checksum of the name; kept as found; a new file gets zeros there, never the
# original value, in case it identifies a Rekordbox account), the name at 0x20 as ASCII, zero-padded to 0xa0.
# NOT YET CONFIRMED ON A PLAYER that a SpinList-written name shows (the 4 unknown bytes may matter).
NXS_SIZE, NXS_NAME = 0xa0, 0x20
_NXS_TEMPLATE = bytes.fromhex("004500c80000000000000000" + "00" * 20)


def clean_name(s):
    s = " ".join(str(s or "").split())
    if not s:
        return ""
    if not all(32 <= ord(ch) < 127 for ch in s):
        raise ValueError(Msg("The DJ name can use plain letters, numbers and punctuation only (no accents or emoji).", "cdjmenu.err.name_chars"))
    if len(s) > NAME_MAX:
        raise ValueError(Msg(f"The DJ name can be at most {NAME_MAX} characters.", "cdjmenu.err.name_len", max=NAME_MAX))
    return s


def read_profile_name(data):
    if len(data) != NXS_SIZE:
        return None
    return data[NXS_NAME:].split(b"\0")[0].decode("ascii", "replace")


def build_profile(name, existing=None, now=None):
    """djprofile.nxs bytes holding `name`. An existing Rekordbox-written file keeps its header; only the name changes."""
    head = bytearray(existing[:NXS_NAME] if existing and len(existing) == NXS_SIZE else _NXS_TEMPLATE)
    if not (existing and len(existing) == NXS_SIZE):
        head[6:12] = int((now if now is not None else time.time()) * 1000).to_bytes(6, "big")
    return bytes(head) + name.encode("ascii").ljust(NXS_SIZE - NXS_NAME, b"\0")
