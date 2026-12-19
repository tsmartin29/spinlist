"""Write Serato tags (the reverse direction of serato_tags.py).

The forward bridge reads a Serato library; the reverse bridge carries authored data the other way, so a DJ's Serato
library stays in sync after a gig: hot cues, saved loops, cue/loop colours and names, the track colour and the BPM lock
go back into a "Serato Markers2" payload that Serato (and serato_tags.parse_markers2) reads identically.

Only the AUTHORED layer is written here. The DERIVED layer (beat grid, tempo) is SpinList's own analysis and is not
pushed into Serato's grid tags: Serato keeps its grid, SpinList keeps the reconciled one, and the authored cues are the
only thing that must travel. This module builds the payload bytes only; it never touches a file or an audio tag on its
own. Wiring it to rewrite a real Serato database or audio file is a separate, gated step (features.BRIDGE_WRITEBACK).
"""
import base64
import struct

from . import bridge

# CDJ / rekordbox hot-cue palette -> a sensible Serato RGB. rekordbox and Serato use slightly different swatches; when a
# cue came from rekordbox we keep its exact RGB (Serato stores arbitrary 24-bit colours), so no lossy re-mapping is
# forced. This table is only a fallback for a cue that has no colour at all.
DEFAULT_CUE_RGB = 0xCC0000


def _b64_lines(raw, width=72):
    """Serato's base64 container: standard base64, '=' padding stripped, a newline every 72 characters."""
    s = base64.b64encode(raw).decode().rstrip("=")
    return "\n".join(s[i:i + width] for i in range(0, len(s), width)).encode()


def _entry(name, data):
    return name.encode("ascii") + b"\0" + struct.pack(">I", len(data)) + data


def build_markers2(cues=(), loops=(), color=None, bpm_lock=False, pad_to=0):
    """Build a "Serato Markers2" payload from authored data.

    cues:  iterable of dict(index, ms, rgb, name)              (index = hot-cue slot 0-based, as Serato numbers them)
    loops: iterable of dict(index, start, end, rgb, name, locked)
    color: the track colour (24-bit int) or None; bpm_lock: bool.
    The bytes are exactly what serato_tags.parse_markers2 reads back. `pad_to` null-pads the payload to a fixed size
    (Serato writes a fixed-width GEOB); 0 leaves it tight."""
    body = b"\x01\x01"
    if color is not None:
        body += _entry("COLOR", b"\0" + int(color).to_bytes(3, "big"))
    for c in cues:
        rgb = int(c.get("rgb", DEFAULT_CUE_RGB) if c.get("rgb") is not None else DEFAULT_CUE_RGB)
        name = (c.get("name") or "").encode("utf-8")
        body += _entry("CUE", b"\0" + bytes([int(c["index"]) & 0xFF]) + struct.pack(">I", int(c["ms"]))
                       + b"\0" + rgb.to_bytes(3, "big") + b"\0\0" + name + b"\0")
    for l in loops:
        rgb = int(l.get("rgb", 0x27AAE1) if l.get("rgb") is not None else 0x27AAE1)
        name = (l.get("name") or "").encode("utf-8")
        body += _entry("LOOP", b"\0" + bytes([int(l["index"]) & 0xFF]) + struct.pack(">II", int(l["start"]), int(l["end"]))
                       + b"\xff\xff\xff\xff" + b"\0" + rgb.to_bytes(3, "big") + b"\0" + bytes([1 if l.get("locked") else 0])
                       + name + b"\0")
    body += _entry("BPMLOCK", bytes([1 if bpm_lock else 0]))
    body += b"\0"
    payload = b"\x01\x01" + _b64_lines(body)
    if pad_to and len(payload) < pad_to:
        payload += b"\0" * (pad_to - len(payload))
    return payload


# ------------------------------------------------------------------ SpinList cues -> Serato structures
def db_cues_to_serato(db_cues):
    """Turn SpinList's own cue rows (kind/num/start_ms/end_ms/color/comment) into Serato cues + loops.

    SpinList hot-cue slots are 1-based (pads 1..16); Serato numbers them from 0, so the slot is shifted down by one.
    Loops have no slot in SpinList, so they are numbered in the order given. A memory cue that a DJ named is carried as a
    Serato cue on the next free slot; an unnamed / auto memory cue (derived) is left out. Colours and names travel 1:1."""
    cues, loops = [], []
    used = set()

    def rgb_of(c):
        col = c.get("color", -1)
        return None if col is None or col < 0 else int(col)

    for c in db_cues:
        if c["kind"] == "hot":
            slot = max(int(c.get("num") or 1) - 1, 0)
            used.add(slot)
            cues.append(dict(index=slot, ms=int(c["start_ms"]), rgb=rgb_of(c), name=c.get("comment") or ""))
        elif c["kind"] == "loop":
            loops.append(dict(index=len(loops), start=int(c["start_ms"]),
                              end=int(c["end_ms"]) if c.get("end_ms", -1) and c["end_ms"] >= 0 else int(c["start_ms"]),
                              rgb=rgb_of(c), name=c.get("comment") or "", locked=False))
    # named (authored) memory cues go onto free hot-cue slots so Serato shows them
    for c in db_cues:
        if c["kind"] == "memory" and bridge.is_authored(c):
            slot = next(s for s in range(16) if s not in used)
            used.add(slot)
            cues.append(dict(index=slot, ms=int(c["start_ms"]), rgb=rgb_of(c), name=c.get("comment") or ""))
    cues.sort(key=lambda c: c["index"])
    return cues, loops


def markers2_for_track(db_cues, color=None, bpm_lock=False):
    """Convenience: build the Serato Markers2 payload straight from SpinList cue rows."""
    cues, loops = db_cues_to_serato(db_cues)
    return build_markers2(cues, loops, color=color, bpm_lock=bpm_lock)
