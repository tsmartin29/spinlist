"""Byte-level ANLZ (Pioneer track analysis) file handling.

We operate on raw chunks so untouched tags are preserved bit-for-bit.
"""
import struct

MAGIC = b"PMAI"


def iter_chunks(data):
    if data[:4] != MAGIC:
        raise ValueError("not an ANLZ file")
    hl = struct.unpack_from(">I", data, 4)[0]
    o = hl
    while o + 12 <= len(data):
        tag = data[o:o + 4]
        h, t = struct.unpack_from(">II", data, o + 4)
        if t < 12:
            raise ValueError(f"corrupt chunk {tag!r} at {o}")
        yield tag, o, h, t
        o += t


def build(header, chunks):
    body = b"".join(chunks)
    hdr = bytearray(header)
    struct.pack_into(">I", hdr, 8, len(hdr) + len(body))
    return bytes(hdr) + body


def split(data):
    hl = struct.unpack_from(">I", data, 4)[0]
    return data[:hl], [(tag, data[o:o + t]) for tag, o, h, t in iter_chunks(data)]


def ppth_chunk(path):
    raw = path.encode("utf-16-be") + b"\x00\x00"
    return b"PPTH" + struct.pack(">III", 16, 16 + len(raw), len(raw)) + raw


def get_path(data):
    for tag, o, h, t in iter_chunks(data):
        if tag == b"PPTH":
            n = struct.unpack_from(">I", data, o + 12)[0]
            return data[o + 16:o + 16 + n - 2].decode("utf-16-be")
    return None


def patch_path(data, new_path):
    """Return a copy of `data` whose PPTH points at `new_path` (USB-relative, e.g. /Contents/A/B/c.wav)."""
    header, chunks = split(data)
    out = [ppth_chunk(new_path) if tag == b"PPTH" else raw for tag, raw in chunks]
    return build(header, out)


def beat_grid(dat):
    """Return list of (beat_in_bar, bpm, time_ms) from the PQTZ tag of a .DAT file."""
    for tag, o, h, t in iter_chunks(dat):
        if tag == b"PQTZ":
            n = struct.unpack_from(">I", dat, o + 20)[0]
            out = []
            for i in range(n):
                b, bpm, ms = struct.unpack_from(">HHI", dat, o + 24 + 8 * i)
                out.append((b, bpm / 100.0, ms))
            return out
    return []


def tags(data):
    return [t.decode() for t, *_ in iter_chunks(data)]


def parse_cues_dat(dat):
    """PCOB lists from a .DAT: [{'list': 'hot'|'memory', 'hot_cue', 'type', 'time', 'loop_time'}]"""
    out = []
    for tag, o, h, t in iter_chunks(dat):
        if tag != b"PCOB":
            continue
        ltype, _u, count = struct.unpack_from(">IHH", dat, o + 12)
        p = o + h
        for _ in range(count):
            if dat[p:p + 4] != b"PCPT":
                break
            elen = struct.unpack_from(">I", dat, p + 8)[0]
            hot, status = struct.unpack_from(">II", dat, p + 12)
            typ = dat[p + 28]
            time, loop = struct.unpack_from(">II", dat, p + 32)
            out.append(dict(list="hot" if ltype == 1 else "memory", hot_cue=hot, type=typ, time=time,
                            loop_time=None if loop == 0xffffffff else loop, status=status))
            p += elen
    return out


def parse_cues_ext(ext):
    """PCO2 lists from a .EXT: adds color id/RGB and comment."""
    out = []
    for tag, o, h, t in iter_chunks(ext):
        if tag != b"PCO2":
            continue
        ltype, count = struct.unpack_from(">IH", ext, o + 12)
        p = o + h
        for _ in range(count):
            if ext[p:p + 4] != b"PCP2":
                break
            hl, elen = struct.unpack_from(">II", ext, p + 4)
            hot = struct.unpack_from(">I", ext, p + 12)[0]
            typ = ext[p + 16]
            time, loop = struct.unpack_from(">II", ext, p + 20)
            color_id = ext[p + 28]
            clen = struct.unpack_from(">I", ext, p + 0x28)[0]
            comment = ext[p + 0x2c:p + 0x2c + max(clen - 2, 0)].decode("utf-16-be", "ignore") if clen else ""
            q = p + 0x2c + clen
            color_code, r, g, b = ext[q:q + 4] if q + 4 <= p + elen else (0, 0, 0, 0)
            out.append(dict(list="hot" if ltype == 1 else "memory", hot_cue=hot, type=typ, time=time,
                            loop_time=None if loop == 0xffffffff else loop, color_id=color_id,
                            comment=comment, rgb=(r, g, b)))
            p += elen
    return out


# ------------------------------------------------------------------ cue chunk builders
def _pcpt(cue):
    hot = cue["num"] if cue["kind"] != "memory" else 0
    is_loop = cue["kind"] == "loop"
    status = 0 if cue["kind"] == "hot" else 4
    end = cue["end_ms"] if cue.get("end_ms", -1) is not None and cue["end_ms"] >= 0 else 0xffffffff
    return (b"PCPT" + struct.pack(">IIIIIHH", 0x1c, 0x38, hot, status, 0x10000, 0xffff, 0xffff)[0:0]
            + struct.pack(">IIIII", 0x1c, 0x38, hot, status, 0x10000)
            + struct.pack(">HHBBH", 0xffff, 0xffff, 2 if is_loop else 1, 0, 1000)
            + struct.pack(">II", cue["start_ms"], end) + b"\x00" * 16)


def _pcp2(cue):
    hot = cue["num"] if cue["kind"] != "memory" else 0
    is_loop = cue["kind"] == "loop"
    end = cue["end_ms"] if cue.get("end_ms") is not None and cue["end_ms"] >= 0 else 0xffffffff
    com = cue.get("comment") or ""
    cb = (com.encode("utf-16-be") + b"\x00\x00") if com else b""
    rgb = cue.get("color", -1)
    r, g, b = ((rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255) if rgb is not None and rgb >= 0 else (0, 0, 0)
    body = struct.pack(">IBBHII", hot, 2 if is_loop else 1, 0, 1000, cue["start_ms"], end)
    body += bytes([0, 1]) + b"\x00" * 6 + struct.pack(">HHI", 0, 0, len(cb)) + cb
    body += bytes([0, r, g, b]) + (b"\x00" * 40 if cb else b"")
    return b"PCP2" + struct.pack(">II", 16, 12 + len(body)) + body


def build_pcob(kind, cues):
    """kind: 'hot' or 'memory'. cues: list of dicts with start_ms/end_ms/num/kind."""
    ltype = 1 if kind == "hot" else 0
    ents = b"".join(_pcpt(c) for c in cues)
    memcount = 0xffffffff if kind == "hot" or not cues else len(cues)
    return (b"PCOB" + struct.pack(">III", 24, 24 + len(ents), ltype) + struct.pack(">HHI", 0, len(cues), memcount) + ents)


def build_pco2(kind, cues):
    ltype = 1 if kind == "hot" else 0
    ents = b"".join(_pcp2(c) for c in cues)
    return b"PCO2" + struct.pack(">III", 20, 20 + len(ents), ltype) + struct.pack(">HH", len(cues), 0) + ents
