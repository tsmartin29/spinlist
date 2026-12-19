"""Where Serato's 0:00 is, per file, against the CDJ's (SpinList 1.1, 19 Oct 2026).
CONFIRMED against real Serato DJ Lite 5.0 (19 Oct 2026) for AAC / M4A and AIFF: on the same click track Serato's grid sits at the same
place in both (-1.03 ms from the click, measured after the shift, the same to 0.01 ms), so the AAC shift of "lead" (+47.891 ms) is right.
Still UNCONFIRMED against Serato: MP3 (all three kinds), FLAC, WAV, ALAC (Serato wrote no tags for them before the test had to stop).

SpinList keeps every cue and grid on the CDJ / rekordbox timeline (analyze.lead_in): the whole decoded stream, encoder priming
included, without the LAME / Xing info frame. Serato's cue and grid positions are in its own milliseconds. shift_ms(path) is what to
ADD to a Serato position to get the CDJ position.

Best public evidence (19 Oct 2026):
  * WAV / AIFF / FLAC: no priming, every decoder agrees: 0.
  * MP3: Mixxx's Serato import moves Serato's positions 26 ms (44.1 kHz) / 24 ms (48 kHz) later for its MAD / FFmpeg decoders. That
    is exactly one MP3 frame (1,152 samples) at both rates: the LAME / Xing info frame, which MAD plays as a frame of silence. So
    Serato skips that frame, like rekordbox and the CDJ, and keeps the priming: 0. Files without an info frame have no such frame
    for either side: 0. (Mixxx applies the same 26 ms to every MP3, so a no-info-frame file could still differ; the real test checks
    each case separately.)
  * AAC / M4A: Serato on the Mac decodes AAC with Apple's decoder, which removes the encoder priming (about 48 ms); the CDJ keeps it.
    So the file's priming (analyze.lead_in, as afinfo reports it) is added. ALAC has no priming: 0.
The case is stored per track (serato_tracks.timeline_case), so if the real-Serato test shows a different number, changing SHIFT
here and re-importing moves the cues and grids that the DJ hasn't edited in SpinList.
"""
import pathlib
import struct

CONFIRMED = False                      # True only when every case below has been checked against real Serato
CONFIRMED_CASES = {"aac", "lossless"}  # lossless: AIFF only so far
SHIFT = {                 # ms to add, per case; "lead" = the file's own encoder priming (analyze.lead_in)
    "lossless": 0.0,
    "mp3_lame": 0.0,      # LAME info frame with a valid CRC
    "mp3_lame_badcrc": 0.0,
    "mp3_xing": 0.0,      # Xing / Info frame without a LAME tag (or a Lavf / Lavc one)
    "mp3_vbri": 0.0,
    "mp3_plain": 0.0,     # no info frame
    "aac": "lead",
    "other": 0.0,
}

_BITRATES = {  # (mpeg1?, layer3) kbps
    True: [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0],
    False: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0],
}
_RATES = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def _crc16(data):
    """CRC-16/ARC, as LAME computes its tag CRC over the info frame up to the CRC itself."""
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def mp3_info(path):
    """dict(case, sample_rate, enc_delay, enc_padding, encoder) from the first MP3 frame (and its info frame, if any)."""
    with open(path, "rb") as f:
        head = f.read(10)
        off = 0
        if head[:3] == b"ID3":
            off = 10 + ((head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]) + (10 if head[5] & 0x10 else 0)
        f.seek(off)
        buf = f.read(64 * 1024)
    i = 0
    while i + 4 <= len(buf):
        if buf[i] == 0xFF and (buf[i + 1] & 0xE0) == 0xE0:
            h = struct.unpack_from(">I", buf, i)[0]
            ver = (h >> 19) & 3
            layer = (h >> 17) & 3
            br = (h >> 12) & 15
            sr = (h >> 10) & 3
            if ver != 1 and layer == 1 and br not in (0, 15) and sr != 3:
                break
        i += 1
    else:
        return dict(case="mp3_plain", sample_rate=None, enc_delay=None, enc_padding=None, encoder="")
    mpeg1 = ver == 3
    mono = ((h >> 6) & 3) == 3
    rate = _RATES[ver][sr]
    side = (17 if mono else 32) if mpeg1 else (9 if mono else 17)
    x = i + 4 + side
    out = dict(case="mp3_plain", sample_rate=rate, enc_delay=None, enc_padding=None, encoder="")
    tag = buf[x:x + 4]
    if tag in (b"Xing", b"Info"):
        flags = struct.unpack_from(">I", buf, x + 4)[0]
        p = x + 8 + (4 if flags & 1 else 0) + (4 if flags & 2 else 0) + (100 if flags & 4 else 0) + (4 if flags & 8 else 0)
        enc = buf[p:p + 9]
        out["encoder"] = enc.decode("latin-1", "ignore").strip("\0 ")
        if enc[:4] == b"LAME" or (enc[:2] == b"L3" and enc[2:3] == b"."):
            d = buf[p + 21:p + 24]
            if len(d) == 3:
                out["enc_delay"] = (d[0] << 4) | (d[1] >> 4)
                out["enc_padding"] = ((d[1] & 0x0F) << 8) | d[2]
            crc = struct.unpack_from(">H", buf, p + 34)[0] if p + 36 <= len(buf) else None
            ok = crc is not None and _crc16(buf[i:p + 34]) == crc          # everything before the CRC (190 bytes for MPEG-1 stereo)
            out["case"] = "mp3_lame" if ok else "mp3_lame_badcrc"
        else:
            out["case"] = "mp3_xing"
    elif buf[i + 36:i + 40] == b"VBRI":
        out["case"] = "mp3_vbri"
    return out


def case_of(path):
    ext = pathlib.Path(str(path)).suffix.lower()
    if ext in (".wav", ".wave", ".aif", ".aiff", ".aifc", ".flac"):
        return "lossless"
    if ext == ".mp3":
        try:
            return mp3_info(path)["case"]
        except OSError:
            return "mp3_plain"
    if ext in (".m4a", ".mp4", ".aac", ".m4b"):
        return "aac"
    return "other"


def shift_for(case, path):
    v = SHIFT.get(case, 0.0)
    if v == "lead":
        try:
            from . import analyze
            return round(analyze.lead_in(path) * 1000.0, 3)
        except Exception:
            return 0.0
    return float(v)


def shift_ms(path):
    """Milliseconds to add to Serato's positions in this file to put them on the CDJ timeline (0 when the file can't be read)."""
    return shift_for(case_of(path), path)
