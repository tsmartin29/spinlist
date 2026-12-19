"""Serato's library files, read only (SpinList 1.1, 19 Oct 2026): "database V2", crates (Subcrates/*.crate) and smart crates
(SmartCrates/*.scrate). Written for SpinList from public format notes (Holzhaus serato-tags, serato-tools field names); no code copied.

All three are the same tag-length-value format: a 4-letter ASCII tag, a u32 big-endian length, then the value. The tag's first letter
says the type: o / r = a nested list of fields, t / p = UTF-16 big-endian text, u = u32, s = u16, b = one-byte boolean ("vrsn" is
text). Paths ("pfil" in the database, "ptrk" in crates) are relative to the drive the _Serato_ folder is on, with no leading slash.

Fields SpinList reads from a database track ("otrk"):
  pfil path, ttyp file type, tsng title, tart artist, talb album, tgen genre, tcom comment, tgrp grouping, tlbl label, tcmp composer,
  trmx remixer, ttyr / tyr year, tbpm BPM, tkey key, tlen length, tsiz size, tbit bitrate, tsmp sample rate, uadd / tadd date added
  (Unix time), utme file time, ulbl track colour, bbgl grid locked, bmis missing, bcrt corrupt, bply played, utkn track number,
  udsc disc number.
Smart crate rules ("rurt"): urkt field id, trft condition, trpt text value, urpt number value, trtt date value; rart = match all,
rlut = live update.

Every file is copied to a temporary folder first and parsed from the copy, so Serato's own files are only ever read once, never locked
or written.
"""
import os
import pathlib
import shutil
import struct
import tempfile
import unicodedata

from .msgs import Msg

CRATE_SEP = "%%"


# ------------------------------------------------------------------ TLV
def parse(data, start=0, end=None, depth=0):
    """[(tag, value)] for a TLV byte string. Nested lists stay lists; unknown types stay bytes."""
    end = len(data) if end is None else end
    out = []
    i = start
    while i + 8 <= end:
        tag = bytes(data[i:i + 4]).decode("latin-1")
        n = struct.unpack_from(">I", data, i + 4)[0]
        a, b = i + 8, min(i + 8 + n, end)
        i = i + 8 + n
        out.append((tag, _value(tag, data, a, b, depth)))
    return out


def _value(tag, data, a, b, depth):
    c = tag[:1]
    raw = bytes(data[a:b])
    if tag == "vrsn" or c in ("t", "p"):
        return raw.decode("utf-16-be", "ignore").rstrip("\0")
    if c == "u":
        return struct.unpack(">I", raw)[0] if len(raw) == 4 else int.from_bytes(raw, "big") if raw else 0
    if c == "s":
        return struct.unpack(">H", raw)[0] if len(raw) == 2 else int.from_bytes(raw, "big") if raw else 0
    if c == "b":
        return bool(raw[0]) if raw else False
    if c in ("o", "r") and depth < 8:
        if len(raw) >= 8 and _looks_tlv(raw):
            return parse(raw, depth=depth + 1)
        return int.from_bytes(raw, "big") if 0 < len(raw) <= 4 else raw     # "rart" / "rlut" style flags
    return raw


def _looks_tlv(raw):
    i = 0
    while i + 8 <= len(raw):
        if not all(32 < x < 127 for x in raw[i:i + 4]):
            return False
        i += 8 + struct.unpack_from(">I", raw, i + 4)[0]
    return i == len(raw)


def as_dict(fields):
    """Nested field list -> dict (first value wins; nested lists become lists of dicts under their tag)."""
    out = {}
    for k, v in fields:
        if isinstance(v, list):
            out.setdefault(k, []).append(as_dict(v))
        elif k not in out:
            out[k] = v
    return out


# ------------------------------------------------------------------ text fields
def num(v):
    """'128.00' / '320.0kbps' / '44.1k' / '9.8MB' -> float (None if no number)."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", ".")
    digits = ""
    for ch in s:
        if ch.isdigit() or ch in ".-" and not (ch == "-" and digits):
            digits += ch
        elif digits:
            break
    try:
        x = float(digits)
    except ValueError:
        return None
    low = s.lower()
    if low.endswith("k") or low.endswith("khz"):
        x *= 1000
    elif low.endswith("mb"):
        x *= 1024 * 1024
    elif low.endswith("kb") and not low.endswith("kbps"):
        x *= 1024
    elif low.endswith("gb"):
        x *= 1024 ** 3
    return x


def length_s(v):
    """'05:23.45' / '5:23' / '1:02:03' / '323.4' -> seconds."""
    if v is None:
        return None
    s = str(v).strip()
    try:
        parts = [float(p) for p in s.split(":")]
    except ValueError:
        return None
    t = 0.0
    for p in parts:
        t = t * 60 + p
    return t


def size_hint(v):
    """(bytes, tolerance) from Serato's size text: '9.8MB' is only good to +-0.05 MB."""
    if v is None:
        return None, None
    s = str(v).strip()
    x = num(s)
    if x is None:
        return None, None
    dec = s.split(".")[1] if "." in s else ""
    places = len([c for c in dec if c.isdigit()])
    unit = 1024 * 1024 if s.lower().endswith("mb") else 1024 if s.lower().endswith("kb") else 1024 ** 3 if s.lower().endswith("gb") else 1
    return int(x), int(0.5 * unit / (10 ** places)) + 4096


# ------------------------------------------------------------------ libraries
class Library:
    """One _Serato_ folder: its database tracks, crates and smart crates, with absolute paths."""

    def __init__(self, folder, root):
        self.folder = pathlib.Path(folder)
        self.root = str(root)                    # the drive the paths are relative to ("/" for the Mac's own library)
        self.tracks = []                         # dicts of the database fields + "path" (absolute) + "rel"
        self.crates = {}                         # full name ("A%%B") -> [absolute paths] in Serato's order
        self.smart = {}                          # name -> dict(match_all, live, rules=[{field, cond, text, number, date}])
        self.version = ""
        self.errors = []

    def abspath(self, rel):
        rel = str(rel or "")
        if not rel:
            return ""
        if rel.startswith("/"):
            return rel
        if self.root == "/":
            return "/" + rel
        return os.path.join(self.root, rel)


def find(home=None, volumes="/Volumes"):
    """[(folder, root)] for every Serato library: the Mac's own (~/Music/_Serato_, paths from "/") and the _Serato_ folder at the root
    of each mounted drive (paths from that drive)."""
    out = []
    home = pathlib.Path(home).expanduser() if home else pathlib.Path("~/Music/_Serato_").expanduser()
    if (home / "database V2").is_file():
        out.append((home, "/"))
    if volumes:
        try:
            vols = sorted(pathlib.Path(volumes).iterdir())
        except OSError:
            vols = []
        for v in vols:
            f = v / "_Serato_"
            try:
                if (f / "database V2").is_file() or (f / "Subcrates").is_dir():
                    if f.resolve() != home.resolve():
                        out.append((f, str(v)))
            except OSError:
                pass
    return out


def _copy(src, tmp):
    dst = pathlib.Path(tmp) / f"{len(os.listdir(tmp))}_{pathlib.Path(src).name}"
    shutil.copyfile(src, dst)
    return dst.read_bytes()


def crate_name(stem):
    """Subcrates file name (without .crate) -> list of crate names, outermost first ("A%%B" -> ["A", "B"])."""
    return [p for p in unicodedata.normalize("NFC", stem).split(CRATE_SEP) if p != ""] or [stem]


def load(folder, root):
    """Read one _Serato_ folder from copies. Never writes anything there."""
    lib = Library(folder, root)
    tmp = tempfile.mkdtemp(prefix="spinlist_serato_")
    try:
        dbf = lib.folder / "database V2"
        if dbf.is_file():
            data = _copy(dbf, tmp)
            for tag, v in parse(data):
                if tag == "vrsn":
                    lib.version = v
                elif tag == "otrk" and isinstance(v, list):
                    d = as_dict(v)
                    d["rel"] = d.get("pfil", "")
                    d["path"] = lib.abspath(d["rel"])
                    if d["path"]:
                        lib.tracks.append(d)
        sub = lib.folder / "Subcrates"
        if sub.is_dir():
            for f in sorted(sub.glob("*.crate")):
                if f.name.startswith("._"):
                    continue
                try:
                    items = parse(_copy(f, tmp))
                except (OSError, struct.error) as e:
                    lib.errors.append(Msg(f"{f.name}: {e}", "serato.crate_error", name=f.name, error=str(e)))
                    continue
                paths = []
                for tag, v in items:
                    if tag == "otrk" and isinstance(v, list):
                        p = as_dict(v).get("ptrk")
                        if p:
                            paths.append(lib.abspath(p))
                lib.crates[CRATE_SEP.join(crate_name(f.stem))] = paths
        sc = lib.folder / "SmartCrates"
        if sc.is_dir():
            for f in sorted(sc.glob("*.scrate")):
                if f.name.startswith("._"):
                    continue
                try:
                    lib.smart[CRATE_SEP.join(crate_name(f.stem))] = smart_rules(parse(_copy(f, tmp)))
                except (OSError, struct.error) as e:
                    lib.errors.append(Msg(f"{f.name}: {e}", "serato.crate_error", name=f.name, error=str(e)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return lib


def _flag(v):
    if isinstance(v, list):                       # a nested flag: the first number / bool inside
        for d in v:
            for x in d.values():
                if isinstance(x, (bool, int)):
                    return bool(x)
        return False
    if isinstance(v, (bytes, bytearray)):
        return any(v)
    return bool(v)


def smart_rules(fields):
    d = as_dict(fields)
    rules = []
    for r in d.get("rurt", []):
        rules.append(dict(field=r.get("urkt"), cond=r.get("trft", ""), text=r.get("trpt"), number=r.get("urpt"), date=r.get("trtt")))
    return dict(match_all=_flag(d.get("rart", False)), live=_flag(d.get("rlut", False)), rules=rules)
