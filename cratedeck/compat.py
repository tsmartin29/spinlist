"""Max Compatibility: songs older players can't read go on the stick as plain WAV.

Every Pioneer/AlphaTheta player back to the CDJ-900/2000 reads MP3, AAC (M4A), WAV and AIFF at 44.1/48 kHz, 16/24-bit. The
CDJ-2000NXS and older can't play FLAC or ALAC, and no player older than the NXS2 plays more than 48 kHz. With Max Compatibility on,
an export writes such a song as a 16/24-bit PCM WAV at 44.1 or 48 kHz instead:

  * FLAC, ALAC (in .m4a) and WAV/AIFF/FLAC above 48 kHz, below 44.1 kHz or not 16/24-bit integer are converted;
    MP3, AAC and ordinary WAV/AIFF are written as they are (every player reads them; converting AAC would only make it bigger).
  * Conversion is macOS's own decoder and sample-rate converter (afconvert / AudioToolbox), never ffmpeg. FLAC and ALAC have no
    encoder delay, and Apple's converter keeps time exactly (tests/parity_export_test.py: a click lands on the same millisecond), so
    the library's beat grid, cues and waveforms fit the WAV unchanged.
  * The WAV header is written in the plain PCM form (format tag 1, 16-byte fmt) older players expect; Apple's own WAVs use the
    WAVE_FORMAT_EXTENSIBLE header and a padding chunk.
  * Conversions are cached in <library>/compat, keyed by the original's path, size and date, so a re-export copies the cached
    WAV instead of converting again. The original file is only read, never changed.
  * The export's database rows (export.pdb and exportLibrary.db) and the ANLZ PPTH path name the WAV on the stick.
"""
import hashlib
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import threading
import time

from . import db
from .msgs import Msg

CACHE_MAX_BYTES = int(os.environ.get("SPINLIST_COMPAT_CACHE_GB", "60")) * 1_000_000_000   # oldest-used conversions go first
SETTING = "export_max_compat"
OK_RATES = (44100, 48000)
_LOCK = threading.RLock()
FT_WAV = 11


def enabled(con):
    try:
        return bool(db.get_setting(con, SETTING, False))
    except Exception:
        return False


def set_enabled(con, on):
    db.set_setting(con, SETTING, bool(on))
    return bool(on)


def _dir():
    d = db.HOME / "compat"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load():
    try:
        d = json.loads((_dir() / "index.json").read_text())
        if isinstance(d, dict) and d.get("v") == 1:
            d.setdefault("probe", {})
            d.setdefault("conv", {})
            return d
    except (OSError, ValueError):
        pass
    return dict(v=1, probe={}, conv={})


def _save(idx):
    try:
        tmp = _dir() / "index.json.tmp"
        tmp.write_text(json.dumps(idx, separators=(",", ":")))
        os.replace(tmp, _dir() / "index.json")
    except OSError:
        pass                     # without the index the next export probes and converts again; nothing else changes


def _stamp(path):
    st = os.stat(path)
    return [st.st_size, st.st_mtime_ns]


# ------------------------------------------------------------------ what a file is
def _afinfo(path):
    """(codec, channels, rate, bits, is_float) from macOS afinfo. bits = source bit depth (lossless) or sample size (PCM)."""
    r = subprocess.run(["/usr/bin/afinfo", str(path)], capture_output=True, text=True, timeout=60)
    out = r.stdout
    codec, ch, rate, bits, flt = "", 0, 0, 0, False
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("Data format:"):
            # e.g. "Data format:     2 ch,  96000 Hz, flac (0x00000003) from 24-bit source, 4608 frames/packet"
            #      "Data format:     2 ch,  44100 Hz, lpcm (0x0000000C) 16-bit little-endian signed integer"
            #      "Data format:     2 ch,  48000 Hz, lpcm (0x00000009) 32-bit little-endian float"
            f = line.split(":", 1)[1].split(",")
            try:
                ch = int(f[0].split()[0])
                rate = int(float(f[1].split()[0]))
            except (ValueError, IndexError):
                pass
            rest = ",".join(f[2:]).strip()
            codec = rest.split()[0].rstrip(",") if rest else ""
            m = re.match(r"(U?Int|Float)(\d+)$", codec)       # plain PCM files: "Int16, interleaved" / "Float32, interleaved"
            if m:
                codec, bits, flt = "lpcm", int(m.group(2)), m.group(1) == "Float"
                break
            for w in rest.replace(",", " ").split():
                if w.endswith("-bit"):
                    try:
                        bits = int(w[:-4])
                    except ValueError:
                        pass
            flt = "float" in rest
            break
    if not codec:
        raise RuntimeError(f"macOS can't read this audio file ({pathlib.Path(path).name})")
    return codec, ch, rate, bits, flt


def target_format(codec, rate, bits, flt):
    """(needs conversion, out rate, out bits, reason) for a decoded format."""
    out_rate = rate if rate in OK_RATES else (44100 if rate % 11025 == 0 or rate < 44100 else 48000)
    out_bits = bits if bits in (16, 24) and not flt else (16 if bits and bits < 16 else 24)
    if codec in ("aac", "mp3", ".mp3", "aach", "aacp"):             # every player reads MP3 and AAC
        return False, rate, bits, ""
    if codec == "flac":
        return True, out_rate, out_bits, "FLAC"
    if codec == "alac":
        return True, out_rate, out_bits, "ALAC"
    if codec == "lpcm":
        if rate not in OK_RATES:
            return True, out_rate, out_bits, f"{rate / 1000:g} kHz"
        if flt or bits not in (16, 24):
            return True, out_rate, out_bits, f"{bits}-bit{' float' if flt else ''}"
        return False, rate, bits, ""
    return True, out_rate, out_bits, codec.upper()                   # anything else macOS decodes: plain WAV is the safe form


def probe(path, idx=None):
    """{need, rate, bits, ch, reason} for one file, cached by path + size + date."""
    path = str(path)
    own = idx is None
    with _LOCK:
        idx = _load() if own else idx
        st = _stamp(path)
        known = idx["probe"].get(path)
        if known and known.get("st") == st:
            return known
        codec, ch, rate, bits, flt = _afinfo(path)
        need, orate, obits, why = target_format(codec, rate, bits, flt)
        e = dict(st=st, need=need, rate=orate, bits=obits, ch=ch or 2, reason=why, codec=codec)
        idx["probe"][path] = e
        if own:
            _save(idx)
        return e


def quick_needs(row):
    """Without reading the file: True for a FLAC, False for MP3/WAV/AIFF at a player rate, None when only a probe can tell
    (M4A may be AAC or ALAC; WAV/AIFF/FLAC outside 44.1/48 kHz 16/24-bit)."""
    ft, sr, bd = row.get("file_type"), row.get("sample_rate") or 0, row.get("bit_depth") or 0
    if ft == 5:
        return True
    if ft == 1:
        return False
    if ft in (11, 12):
        return False if sr in OK_RATES and bd in (16, 24) else None
    return None


# ------------------------------------------------------------------ converting
def _key(path, st, rate, bits):
    return hashlib.blake2b(f"{path}|{st[0]}|{st[1]}|{rate}|{bits}".encode(), digest_size=12).hexdigest()


def _canonical_wav(src, dst):
    """Rewrite a WAV (Apple writes WAVE_FORMAT_EXTENSIBLE + a FLLR pad chunk) as the plain PCM form every player reads:
    RIFF, a 16-byte 'fmt ' chunk with format tag 1, then 'data'. The samples are copied unchanged."""
    with open(src, "rb") as f:
        head = f.read(12)
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            raise RuntimeError("converter did not write a WAV file")
        fmt = data_off = data_len = None
        while True:
            h = f.read(8)
            if len(h) < 8:
                break
            cid, size = h[:4], struct.unpack("<I", h[4:])[0]
            if cid == b"fmt ":
                raw = f.read(size)
                fmt = struct.unpack("<HHIIHH", raw[:16])
                if size & 1:
                    f.seek(1, 1)
            elif cid == b"data":
                data_off, data_len = f.tell(), size
                break
            else:
                f.seek(size + (size & 1), 1)
        if not fmt or data_off is None:
            raise RuntimeError("converter wrote a WAV without audio")
        _, ch, rate, _, _, bits = fmt
        align = ch * bits // 8
        data_len -= data_len % align
        with open(dst, "wb") as o:
            o.write(b"RIFF" + struct.pack("<I", 36 + data_len) + b"WAVE")
            o.write(b"fmt " + struct.pack("<IHHIIHH", 16, 1, ch, rate, rate * align, align, bits))
            o.write(b"data" + struct.pack("<I", data_len))
            f.seek(data_off)
            left = data_len
            while left:
                b = f.read(min(left, 4 << 20))
                if not b:
                    raise RuntimeError("converted audio is shorter than its header says")
                o.write(b)
                left -= len(b)
    return ch, rate, bits, 44 + data_len


def wav_info(path):
    """(channels, rate, bits, size) of a plain WAV, or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(64)
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE" or head[12:16] != b"fmt ":
            return None
        _, ch, rate, _, _, bits = struct.unpack("<HHIIHH", head[20:36])
        return ch, rate, bits, os.path.getsize(path)
    except (OSError, struct.error):
        return None


def convert(path, idx=None, progress_note=None):
    """The cached WAV for `path` (converted now if needed). Returns the cache entry dict, or None if the file needs nothing."""
    path = str(path)
    own = idx is None
    with _LOCK:
        idx = _load() if own else idx
        p = probe(path, idx)
        if not p["need"]:
            return None
        st = p["st"]
        key = _key(path, st, p["rate"], p["bits"])
        e = idx["conv"].get(key)
        out_dir = _dir() / key[:2] / key
        if e:
            f = out_dir / e["name"]
            if f.is_file() and f.stat().st_size == e["size"]:
                e["used"] = time.time()
                if own:
                    _save(idx)
                return dict(e, wav=str(f))
        out_dir.mkdir(parents=True, exist_ok=True)
        name = pathlib.Path(path).stem[:150] + ".wav"
        raw = out_dir / ".convert.tmp.wav"
        final_tmp = out_dir / ".final.tmp.wav"
        try:
            fmt = f"LEI{p['bits']}@{p['rate']}"
            r = subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", fmt, "-r", "127", "--src-complexity", "bats", path, str(raw)],
                               capture_output=True, text=True, timeout=1800)
            if r.returncode != 0 or not raw.is_file():
                raise RuntimeError(f"macOS couldn't convert {pathlib.Path(path).name}: {(r.stderr or r.stdout).strip()[:160]}")
            ch, rate, bits, size = _canonical_wav(raw, final_tmp)
            os.replace(final_tmp, out_dir / name)
        finally:
            for t in (raw, final_tmp):
                try:
                    t.unlink()
                except FileNotFoundError:
                    pass
        for old in out_dir.iterdir():                       # one file per entry
            if old.name != name and not old.name.startswith("."):
                try:
                    old.unlink()
                except OSError:
                    pass
        e = dict(src=path, st=st, name=name, size=size, ch=ch, rate=rate, bits=bits, reason=p["reason"], made=time.time(), used=time.time())
        idx["conv"][key] = e
        _evict(idx, keep={key})
        if own:
            _save(idx)
        return dict(e, wav=str(out_dir / name), fresh=True)


def _evict(idx, keep=()):
    total = sum(e.get("size", 0) for e in idx["conv"].values())
    if total <= CACHE_MAX_BYTES:
        return
    for k, e in sorted(idx["conv"].items(), key=lambda kv: kv[1].get("used", 0)):
        if total <= CACHE_MAX_BYTES:
            break
        if k in keep:
            continue
        shutil.rmtree(_dir() / k[:2] / k, ignore_errors=True)
        total -= e.get("size", 0)
        idx["conv"].pop(k, None)


def cache_usage():
    idx = _load()
    return dict(files=len(idx["conv"]), bytes=sum(e.get("size", 0) for e in idx["conv"].values()), limit=CACHE_MAX_BYTES)


def clear_cache():
    with _LOCK:
        idx = _load()
        n = len(idx["conv"])
        for k in list(idx["conv"]):
            shutil.rmtree(_dir() / k[:2] / k, ignore_errors=True)
        idx["conv"] = {}
        _save(idx)
        return n


# ------------------------------------------------------------------ export integration
def _as_wav_row(row, ch, rate, bits, size, path):
    r = dict(row)
    r.update(_orig_path=row["path"], path=path, size=size, file_type=FT_WAV, sample_rate=rate, bit_depth=bits,
             bitrate=rate * bits * ch // 1000)
    return r


def prepare(rows, enabled_, keep_paths=None, volume=None, progress=None):
    """Rows for the export: with Max Compatibility on, the songs older players can't read point at their cached WAV.

    keep_paths ({track id: path on the stick}) is adjusted in place: with the option on, a song the stick holds as FLAC/ALAC/etc.
    is written again as WAV (the old file is no longer in the database); with it off, a song the stick already holds as a
    converted WAV keeps that WAV (its rows describe the WAV, not the library original). Returns (rows, info)."""
    keep_paths = keep_paths if keep_paths is not None else {}
    info = dict(converted=0, cached=0, kept_wav=0, failed=[], bytes=0)
    out = []
    with _LOCK:
        idx = _load()
        todo = []
        for r in rows:
            kp = keep_paths.get(r["id"])
            orig_ext = pathlib.Path(r["path"]).suffix.lower()
            if kp and pathlib.PurePosixPath(kp).suffix.lower() == ".wav" and orig_ext != ".wav" and volume:
                wi = wav_info(volume + kp)                 # the stick already holds this song as a converted WAV: describe that file
                if wi:
                    out.append(_as_wav_row(r, wi[0], wi[1], wi[2], wi[3], volume + kp))    # source = the stick's own WAV: never re-copied
                    info["kept_wav"] += 1
                    continue
            if not enabled_:
                out.append(r)
                continue
            need = quick_needs(r)
            if need is False or not os.path.isfile(r["path"]):
                out.append(r)
                continue
            todo.append((len(out), r))
            out.append(r)
        for n, (i, r) in enumerate(todo):
            if progress:
                progress(n, len(todo), Msg("Max Compatibility: preparing WAV copies for older players", "compat.preparing"))
            try:
                e = convert(r["path"], idx)
            except Exception as ex:
                info["failed"].append(f"{pathlib.Path(r['path']).name}: {ex}")
                continue
            if not e:
                continue
            if e.get("fresh"):
                info["converted"] += 1
            else:
                info["cached"] += 1
            info["bytes"] += e["size"]
            out[i] = _as_wav_row(r, e["ch"], e["rate"], e["bits"], e["size"], e["wav"])
            kp = keep_paths.get(r["id"])
            if kp and pathlib.PurePosixPath(kp).suffix.lower() != ".wav":
                keep_paths.pop(r["id"], None)            # the stick's FLAC/ALAC copy is replaced by the WAV
        _save(idx)
    return out, info


def aliases():
    """{(wav file name lower, wav size): original path} for every cached conversion, so a stick written with Max Compatibility
    is still matched to the library (newtracks.stick_state)."""
    out = {}
    for e in _load()["conv"].values():
        out[(e["name"].lower(), e["size"])] = e["src"]
    return out


def estimate(rows):
    """For the preflight: (songs that would be converted, extra bytes on the stick, how many are cached already)."""
    n, extra, cached = 0, 0, 0
    idx = _load()
    for r in rows:
        need = quick_needs(r)
        if need is False or not r.get("path") or not os.path.isfile(r["path"]):
            continue
        try:
            p = probe(r["path"], idx)
        except Exception:
            continue
        if not p["need"]:
            continue
        n += 1
        e = idx["conv"].get(_key(r["path"], p["st"], p["rate"], p["bits"]))
        cached += 1 if e else 0
        wav = e["size"] if e else int((r.get("duration") or 0) * p["rate"] * p["ch"] * p["bits"] / 8) + 44
        extra += wav - (r.get("size") or 0)
    with _LOCK:
        cur = _load()
        cur["probe"].update(idx["probe"])
        _save(cur)
    return n, extra, cached
