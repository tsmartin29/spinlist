"""Synthetic Serato libraries and tagged audio for tests/serato_import_test.py (no Serato install exists on this Mac).

A test WRITER that follows the public format notes (Holzhaus serato-tags; serato-tools field names), independent of the reader in
cratedeck/serato_tags.py / serato_db.py: database V2, crates, smart crates, and Serato Markers2 / Markers_ / BeatGrid / Autotags inside
MP3 (ID3v2.4), AIFF and WAV (ID3 chunk), M4A (----:com.serato.dj atoms) and FLAC (SERATO_* Vorbis comments), plus a minimal Ogg file.
Audio: a short kick pattern made with numpy, encoded with Apple's afconvert (AAC), lame (MP3) and ffmpeg (FLAC); test-only tools."""
import base64
import pathlib
import shutil
import struct
import subprocess

import numpy as np


# ------------------------------------------------------------------ TLV (database V2, crates, smart crates)
def tlv(tag, value):
    t = tag.encode("latin-1")
    if isinstance(value, list):
        raw = b"".join(tlv(k, v) for k, v in value)
    elif isinstance(value, bool):
        raw = b"\x01" if value else b"\x00"
    elif isinstance(value, int):
        raw = struct.pack(">I", value) if tag[0] == "u" else struct.pack(">H", value) if tag[0] == "s" else bytes([value])
    elif isinstance(value, bytes):
        raw = value
    else:
        raw = str(value).encode("utf-16-be")
    return t + struct.pack(">I", len(raw)) + raw


def database(tracks):
    """tracks: list of dicts of field tag -> value (pfil, tsng, uadd, ...)."""
    out = tlv("vrsn", "2.0/Serato Scratch LIVE Database")
    for t in tracks:
        out += tlv("otrk", list(t.items()))
    return out


def crate(paths):
    out = tlv("vrsn", "1.0/Serato ScratchLive Crate")
    out += tlv("osrt", [("tvcn", "song"), ("brev", False)])
    out += tlv("ovct", [("tvcn", "song"), ("tvcw", "0")])
    for p in paths:
        out += tlv("otrk", [("ptrk", p)])
    return out


def smart_crate(rules, match_all=True):
    """rules: list of (field id, condition, value)."""
    out = tlv("vrsn", "1.0/Serato ScratchLive Smart Crate") + tlv("rart", 1 if match_all else 0) + tlv("rlut", 1)
    for f, cond, v in rules:
        r = [("trft", cond), ("urkt", f)]
        r.append(("urpt", int(v)) if isinstance(v, int) else ("trpt", v))
        out += tlv("rurt", r)
    return out


# ------------------------------------------------------------------ payloads
def _b64_lines(raw, width=72):
    s = base64.b64encode(raw).decode().rstrip("=")
    return "\n".join(s[i:i + width] for i in range(0, len(s), width)).encode()


def markers2(cues=(), loops=(), color=0xFFFFFF, bpm_lock=False, flips=0):
    """cues: (index, ms, rgb, name); loops: (index, start, end, rgb, name, locked)."""
    body = b"\x01\x01"
    def entry(name, data):
        return name.encode() + b"\0" + struct.pack(">I", len(data)) + data
    body += entry("COLOR", b"\0" + color.to_bytes(3, "big"))
    for idx, ms, rgb, name in cues:
        body += entry("CUE", b"\0" + bytes([idx]) + struct.pack(">I", ms) + b"\0" + rgb.to_bytes(3, "big") + b"\0\0" + name.encode() + b"\0")
    for idx, s, e, rgb, name, locked in loops:
        body += entry("LOOP", b"\0" + bytes([idx]) + struct.pack(">II", s, e) + b"\xff\xff\xff\xff" + b"\0" + rgb.to_bytes(3, "big")
                      + b"\0" + bytes([1 if locked else 0]) + name.encode() + b"\0")
    for k in range(flips):
        body += entry("FLIP", b"\0" + bytes([k]) + b"\0" + b"F\0" + b"\0" + struct.pack(">I", 0))
    body += entry("BPMLOCK", bytes([1 if bpm_lock else 0]))
    body += b"\0"
    payload = b"\x01\x01" + _b64_lines(body)
    return payload + b"\0" * max(0, 470 - len(payload))


def s32(v):
    a, b, c = (v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF
    return bytes([(a >> 5) & 0x7F, ((b >> 6) | (a << 2)) & 0x7F, ((c >> 7) | (b << 1)) & 0x7F, c & 0x7F])


def markers_legacy(cues=(), loops=(), color=0xFFFFFF):
    """ID3 Markers_: 5 cue slots + 9 loop slots of 22 bytes (serato32), then the track colour."""
    out = b"\x02\x05" + struct.pack(">I", 14)
    cmap = {i: (ms, rgb) for i, ms, rgb in cues}
    lmap = {i: (s, e, rgb) for i, s, e, rgb in loops}
    for k in range(14):
        if k < 5 and k in cmap:
            ms, rgb = cmap[k]
            out += b"\0" + s32(ms) + b"\x7f" + b"\x7f\x7f\x7f\x7f" + b"\0\x7f\x7f\x7f\x7f\x7f" + s32(rgb) + b"\x01\x00"
        elif k >= 5 and (k - 5) in lmap:
            s, e, rgb = lmap[k - 5]
            out += b"\0" + s32(s) + b"\0" + s32(e) + b"\0\x7f\x7f\x7f\x7f\x7f" + s32(rgb) + b"\x03\x00"
        else:
            out += b"\x7f" + b"\x7f\x7f\x7f\x7f" + b"\x7f" + b"\x7f\x7f\x7f\x7f" + b"\0\x7f\x7f\x7f\x7f\x7f" + s32(0) + (b"\x01" if k < 5 else b"\x03") + b"\x00"
    return out + s32(color)


def beatgrid(markers):
    """markers: [(pos seconds, beats)] ... then (pos, bpm) as the last."""
    out = b"\x01\x00" + struct.pack(">I", len(markers))
    for k, (pos, v) in enumerate(markers):
        out += struct.pack(">f", pos) + (struct.pack(">f", v) if k == len(markers) - 1 else struct.pack(">I", v))
    return out + b"\x37"


def autotags(bpm, autogain=-3.257, gain=0.0):
    return b"\x01\x01" + f"{bpm:.2f}".encode() + b"\0" + f"{autogain:.3f}".encode() + b"\0" + f"{gain:.3f}".encode() + b"\0"


def wrapped(name, payload):
    """The base64 container form (MP4 atoms, FLAC comments): header + payload, base64 without padding."""
    raw = b"application/octet-stream\0\0" + name.encode() + b"\0" + payload
    return _b64_lines(raw)


# ------------------------------------------------------------------ containers
def _ss(n):
    return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])


def id3v24(geobs, text=None):
    """An ID3v2.4 tag with GEOB frames {description: payload} and text frames {TIT2: ...}."""
    frames = b""
    for fid, v in (text or {}).items():
        body = b"\x03" + v.encode() + b"\0"
        frames += fid.encode() + _ss(len(body)) + b"\0\0" + body
    for desc, data in geobs.items():
        body = b"\x00" + b"application/octet-stream\0" + b"\0" + desc.encode("latin-1") + b"\0" + data
        frames += b"GEOB" + _ss(len(body)) + b"\0\0" + body
    frames += b"\0" * 64
    return b"ID3\x04\x00\x00" + _ss(len(frames)) + frames


def make_wav(path, x, sr=44100):
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
    fmt = struct.pack("<HHIIHH", 1, 1, sr, sr * 2, 2, 16)
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", len(pcm)) + pcm
    pathlib.Path(path).write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


def _ext80(v):
    import math
    e = int(math.floor(math.log2(v)))
    m = int(v / 2 ** e * (1 << 63))
    return struct.pack(">HQ", e + 16383, m)


def add_id3_chunk_wav(src_wav, dst, tag):
    data = pathlib.Path(src_wav).read_bytes()
    chunk = b"id3 " + struct.pack("<I", len(tag)) + tag + (b"\0" if len(tag) & 1 else b"")
    body = data[8:] + chunk
    pathlib.Path(dst).write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


def make_aiff(dst, x, tag, sr=44100):
    pcm = (np.clip(x, -1, 1) * 32767).astype(">i2").tobytes()
    comm = b"COMM" + struct.pack(">I", 18) + struct.pack(">hIh", 1, len(x), 16) + _ext80(sr)
    ssnd = b"SSND" + struct.pack(">I", len(pcm) + 8) + struct.pack(">II", 0, 0) + pcm
    id3 = b"ID3 " + struct.pack(">I", len(tag)) + tag + (b"\0" if len(tag) & 1 else b"")
    body = b"AIFF" + comm + ssnd + id3
    pathlib.Path(dst).write_bytes(b"FORM" + struct.pack(">I", len(body)) + body)


def make_mp3(src_wav, dst, tag, info_frame=True):
    tmp = pathlib.Path(dst).with_suffix(".raw.mp3")
    subprocess.run(["lame", "--quiet", "-b", "192"] + ([] if info_frame else ["-t"]) + [str(src_wav), str(tmp)], check=True)
    data = tmp.read_bytes()
    tmp.unlink()
    if data[:3] == b"ID3":
        n = ((data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]) + 10
        data = data[n:]
    pathlib.Path(dst).write_bytes(tag + data)


# ---- MP4: rebuild with a new udta/meta/ilst of ---- atoms, moov moved after mdat (chunk offsets fixed)
def _atom(typ, body):
    return struct.pack(">I", 8 + len(body)) + typ + body


def _atoms(data, start=0, end=None):
    end = len(data) if end is None else end
    i = start
    while i + 8 <= end:
        n, t = struct.unpack_from(">I4s", data, i)
        if n == 0:
            n = end - i
        yield t, i, n
        i += n


def _freeform(name, value_b64):
    mean = _atom(b"mean", b"\0\0\0\0" + b"com.serato.dj")
    nm = _atom(b"name", b"\0\0\0\0" + name.encode())
    dat = _atom(b"data", struct.pack(">II", 1, 0) + value_b64)
    return _atom(b"----", mean + nm + dat)


def _shift_offsets(moov, delta):
    """Add delta to every stco / co64 entry inside a moov atom (bytes, header included)."""
    b = bytearray(moov)
    def walk(s, e):
        for t, i, n in _atoms(b, s, e):
            if t in (b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"udta"):
                walk(i + 8, i + n)
            elif t == b"stco":
                cnt = struct.unpack_from(">I", b, i + 12)[0]
                for k in range(cnt):
                    o = i + 16 + 4 * k
                    struct.pack_into(">I", b, o, struct.unpack_from(">I", b, o)[0] + delta)
            elif t == b"co64":
                cnt = struct.unpack_from(">I", b, i + 12)[0]
                for k in range(cnt):
                    o = i + 16 + 8 * k
                    struct.pack_into(">Q", b, o, struct.unpack_from(">Q", b, o)[0] + delta)
    walk(0, len(b))
    return bytes(b)


def make_m4a(src_wav, dst, atoms, codec="aac"):
    """atoms: {name: payload} written as ----:com.serato.dj:<name> (base64 of the wrapped payload)."""
    tmp = pathlib.Path(dst).with_suffix(".raw.m4a")
    subprocess.run(["afconvert", "-f", "m4af", "-d", "aac" if codec == "aac" else "alac", str(src_wav), str(tmp)], check=True,
                   capture_output=True)
    data = tmp.read_bytes()
    tmp.unlink()
    top = list(_atoms(data))
    moov = next(data[i:i + n] for t, i, n in top if t == b"moov")
    mdat_old = next(i for t, i, n in top if t == b"mdat")
    # new moov: old children minus udta, plus our udta
    kids = b"".join(moov[i:i + n] for t, i, n in _atoms(moov, 8) if t != b"udta")
    names = {"markersv2": "Serato Markers2", "markers": "Serato Markers_", "beatgrid": "Serato BeatGrid", "autgain": "Serato Autotags"}
    ilst = _atom(b"ilst", b"".join(_freeform(k, wrapped(names[k], v)) for k, v in atoms.items()))
    hdlr = _atom(b"hdlr", b"\0\0\0\0" + b"\0\0\0\0" + b"mdir" + b"appl" + b"\0" * 9)
    meta = _atom(b"meta", b"\0\0\0\0" + hdlr + ilst)
    new_moov = _atom(b"moov", kids + _atom(b"udta", meta))
    rest = b"".join(data[i:i + n] for t, i, n in top if t != b"moov")
    mdat_new = 0
    off = 0
    for t, i, n in top:
        if t == b"moov":
            continue
        if t == b"mdat":
            mdat_new = off
        off += n
    pathlib.Path(dst).write_bytes(rest + _shift_offsets(new_moov, mdat_new - mdat_old))


def make_flac(src_wav, dst, comments):
    """comments: {NAME: base64 text}."""
    tmp = pathlib.Path(dst).with_suffix(".raw.flac")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src_wav), "-c:a", "flac", str(tmp)], check=True)
    data = tmp.read_bytes()
    tmp.unlink()
    assert data[:4] == b"fLaC"
    i, blocks = 4, []
    while True:
        h = data[i:i + 4]
        last, typ, n = h[0] & 0x80, h[0] & 0x7F, int.from_bytes(h[1:4], "big")
        if typ != 4:
            blocks.append((typ, data[i + 4:i + 4 + n]))
        i += 4 + n
        if last:
            break
    audio = data[i:]
    vendor = b"spinlist-test"
    vc = struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", len(comments))
    for k, v in comments.items():
        kv = k.encode() + b"=" + v
        vc += struct.pack("<I", len(kv)) + kv
    blocks.insert(1, (4, vc))
    out = b"fLaC"
    for k, (typ, body) in enumerate(blocks):
        out += bytes([(0x80 if k == len(blocks) - 1 else 0) | typ]) + len(body).to_bytes(3, "big") + body
    pathlib.Path(dst).write_bytes(out + audio)


def _ogg_page(serial, seq, packet, flags=0):
    segs = []
    n = len(packet)
    while n >= 255:
        segs.append(255); n -= 255
    segs.append(n)
    return (b"OggS" + bytes([0, flags]) + struct.pack("<qIII", 0, serial, seq, 0) + bytes([len(segs)]) + bytes(segs) + packet)


def make_ogg(dst, comments):
    """Header pages only (identification + comment packets): enough for the tag reader."""
    ident = b"\x01vorbis" + struct.pack("<IBIiiiB", 0, 2, 44100, 0, 192000, 0, 0xB8) + b"\x01"
    vendor = b"spinlist-test"
    vc = b"\x03vorbis" + struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", len(comments))
    for k, v in comments.items():
        kv = k.encode() + b"=" + v
        vc += struct.pack("<I", len(kv)) + kv
    vc += b"\x01"
    pathlib.Path(dst).write_bytes(_ogg_page(7, 0, ident, 2) + _ogg_page(7, 1, vc))


# ------------------------------------------------------------------ audio
def kicks(beat_times_s, dur_s, sr=44100):
    """A kick (55 Hz decaying sine with a click) on each beat time."""
    x = np.zeros(int(dur_s * sr), np.float32)
    t = np.arange(int(0.18 * sr)) / sr
    k = (np.sin(2 * np.pi * (55 + 120 * np.exp(-t * 40)) * t) * np.exp(-t * 18)).astype(np.float32) * 0.9
    k[:40] += np.linspace(0.6, 0, 40)
    for b in beat_times_s:
        i = int(round(b * sr))
        if 0 <= i < len(x):
            n = min(len(k), len(x) - i)
            x[i:i + n] += k[:n]
    hat = np.random.default_rng(3).normal(0, 0.05, int(0.03 * sr)).astype(np.float32) * np.exp(-np.arange(int(0.03 * sr)) / sr * 120)
    for a, b in zip(beat_times_s[:-1], beat_times_s[1:]):
        i = int(round((a + b) / 2 * sr))
        if i + len(hat) < len(x):
            x[i:i + len(hat)] += hat
    return x


def steady(bpm, first, dur):
    p = 60.0 / bpm
    return [first + k * p for k in range(int((dur - first) / p) + 1)]


def tools_ok():
    return all(shutil.which(t) for t in ("afconvert", "lame", "ffmpeg"))
