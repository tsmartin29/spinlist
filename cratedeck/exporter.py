"""USB exporter: builds a CDJ-ready PIONEER database (export.pdb + exportLibrary.db + ANLZ + artwork).

Safety model: everything is staged first; the previous PIONEER/rekordbox files are moved to a timestamped
backup folder before the new ones are swapped in, so a bad export is one `restore()` away from undone.
"""
import binascii
import hashlib
import io
import json
import random
import struct
import os
import pathlib
import re
import shutil
import sys
import threading
import time
import zlib

from . import anlz, cdjmenu, compat, dates, db, keys, onelib, pdb_write, smart
from .features import CDJ_EXPORT_V2
from . import msgs
from .msgs import Msg

RES = pathlib.Path(__file__).parent / "resources"


def _copy_to_stick(src, dst):
    """Copy a file's bytes onto a stick, without its macOS metadata. shutil.copy2 also copies the BSD file flags: a source that macOS
    keeps compressed (UF_COMPRESSED, 0x20) or tracks for document versions (UF_TRACKED, 0x40) makes FAT32 and exFAT refuse the copy
    (OSError 22, EINVAL), and the export failed. Sticks need only the bytes."""
    shutil.copyfile(src, dst)
BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
ANALYZE_DATE = time.strftime("%Y-%m-%d")
DB_FILES = ("exportExt.pdb", "exportLibrary.db", "export.pdb")        # export.pdb goes in last: it is what a CDJ reads
BROKEN_MARK = "brokendb"     # rekordbox 7 writes this 1-byte file into PIONEER/rekordbox when it judges the library corrupt, and
                             # keeps saying "corrupted" while it is there, whatever the database files now hold
MYTAG_MASTER_DBID = 3246306691   # must equal the u32 in the tag-info row (table 7) of RES/exportExt.pdb (0xC17EB583)
INFO_UPD, ANLZ_UPD, CUE_UPD = 2, 3, 8   # rekordbox's update counters: PDB strings u2/u3/u4 == OneLibrary
                                        # informationUpdateCount / analysisDataUpdateCount / cueUpdateCount
ANALYSED_BITS = 105                     # rekordbox 7 analysed track (master.db Analysed / OneLibrary analysedBits);
                                        # the PDB row's u16 at 0x56 holds the low 6 bits (41)
CONTENT_LINK_OL = 1902336               # OneLibrary contentLink as rekordbox 7.2.18 writes it (PDB bitmask stays 0xC0700)
OLD_FIXED_DBID = 0xC00E9B93           # the DBID early versions hard-coded in track rows; never written again
PCM_TYPES = (11, 12)                    # PDB file_type: WAV, AIFF
BACKUP_NAME = re.compile(r"rekordbox\.backup-(\d{8}-\d{6})(?:-(\d+))?$")
_SHARED = threading.Lock()              # several sticks written at once (multiexport.py): the Mac-side cover cache is built by one at a time


class DatabaseMissing(Exception):
    """The stick's export.pdb is gone but backups of it are on the stick. Reading the stick as empty would write a database
    holding only the new songs and drop everything already on it, so the caller must restore first."""

    def __init__(self, backup):
        self.backup = backup.name
        self.target = str(backup.parent.parent)
        m = BACKUP_NAME.match(backup.name)
        when = time.strftime("%-d %b %Y %H:%M", time.strptime(m.group(1), "%Y%m%d-%H%M%S")) if m else backup.name
        super().__init__(Msg(f"This drive's music database (PIONEER/rekordbox/export.pdb) is missing, probably because an earlier export "
                             f"was interrupted. A backup from {when} is on the drive. Restore it first, so the songs already on the "
                             f"drive are kept.", "export.err.db_missing", when=when))


def _remove_tree(path):
    """shutil.rmtree for exFAT sticks. There macOS keeps a "._name" AppleDouble companion next to a file and deletes or moves it
    together with its main file, so entries listed a moment ago can vanish mid-walk: a missing entry is simply already gone."""
    def gone(func, p, exc):
        e = exc if isinstance(exc, BaseException) else exc[1]
        if not isinstance(e, FileNotFoundError):
            raise e
    kw = {"onexc": gone} if sys.version_info >= (3, 12) else {"onerror": gone}
    for attempt in range(3):
        try:
            shutil.rmtree(path, **kw)
            return
        except OSError:
            if attempt == 2:
                raise


def _flush(path):
    """Make sure a file's bytes are on the stick, not just in the Mac's cache."""
    fd = os.open(path, os.O_RDONLY)
    try:
        import fcntl
        fcntl.fcntl(fd, getattr(fcntl, "F_FULLFSYNC", 51))
    except (ImportError, OSError):
        os.fsync(fd)
    finally:
        os.close(fd)


def _install(src_dir, rb, names, move, done=None):
    """Put `names` from src_dir into rb one at a time, export.pdb last. Each lands with an atomic rename, so whatever reads the
    stick sees a whole file, old or new, never a half-written or missing one. Only these exact names are touched: a "._"
    companion follows its main file on its own. `done` collects the names installed so far (for a rollback)."""
    done = [] if done is None else done
    for name in sorted(names, key=lambda n: n == "export.pdb"):
        src = src_dir / name
        if not move:
            tmp = rb / (".cd_" + name)
            shutil.copyfile(src, tmp)
            _flush(tmp)
            src = tmp
        os.replace(src, rb / name)
        done.append(name)
    return done


def backups(target):
    """Restorable database backups on a stick, newest first (each holds a non-empty export.pdb)."""
    pio = pathlib.Path(target) / "PIONEER"
    out = []
    try:
        cands = list(pio.iterdir())
    except OSError:
        return out
    for b in cands:
        m = BACKUP_NAME.match(b.name)
        try:
            if m and b.is_dir() and (b / "export.pdb").stat().st_size > 0:
                out.append(((m.group(1), int(m.group(2) or 1)), b))
        except OSError:
            pass
    return [b for _, b in sorted(out, reverse=True)]


def check_database(target):
    """Raise DatabaseMissing when export.pdb is gone but a backup of it is on the stick. A stick with neither is a fresh stick."""
    if (pathlib.Path(target) / "PIONEER/rekordbox/export.pdb").exists():
        return
    bs = backups(target)
    if bs:
        raise DatabaseMissing(bs[0])


def safe_name(s, fallback):
    s = BAD_CHARS.sub("_", (s or "").strip()).rstrip(". ")
    return (s[:120] or fallback)


def usb_path_for(t, mode, volume, used):
    """Device-relative path (starting with '/') of a track's audio on the target volume."""
    p = pathlib.Path(t["path"])
    if mode == "inplace":
        try:
            return "/" + str(p.relative_to(volume)).replace(os.sep, "/")
        except ValueError:
            pass
    base = f"/Contents/{safe_name(t['artist'], 'Unknown Artist')}/{safe_name(t['album'], 'Unknown Album')}/{safe_name(p.name, 'track' + p.suffix)}"
    cand, n = base, 1
    while cand.lower() in used and used[cand.lower()] != t["path"]:
        n += 1
        cand = f"{pathlib.PurePosixPath(base).with_suffix('')}_{n}{p.suffix}"
    used[cand.lower()] = t["path"]
    return cand


def anlz_hash(dev_path):
    """(P, folder number) for a stick audio path. CDJs ignore the PDB analyze_path and compute the USBANLZ folder from the
    audio path with this hash (recovered from rekordbox by morizkraemer/fourfour, published in M-Igashi/baken anlz/hash.rs;
    reproduces rekordbox's own P039/00027299 for the reference export)."""
    h = 0
    for (c,) in struct.iter_unpack("<H", dev_path.encode("utf-16-le")):
        h = (h * 0x5BC9 + c) & 0xffffffff
        h = (h * 0x93B5 + c) & 0xffffffff
    r = h % 200003
    p = (r & 1) | ((r >> 1) & 2) | ((r >> 4) & 4) | ((r >> 4) & 8) | ((r >> 5) & 0x10) | ((r >> 8) & 0x20) | ((r >> 10) & 0x40)
    return p, r


def anlz_dir_for(dev_path):
    """The stick folder a player reads a track's analysis from. It depends only on the audio's path on the stick."""
    p, r = anlz_hash(dev_path)
    return f"/PIONEER/USBANLZ/P{p:03X}/{r:08X}"


def art_folder(aid):
    return f"/PIONEER/Artwork/{(aid - 1) // 20 + 1:05d}"


def master_db_id(con):
    """A stable id for this SpinList library, written where rekordbox writes its master.db DBID (PDB track row 0x18,
    OneLibrary masterDbId). Never the fixed value early versions hard-coded (0xC00E9B93), so rekordbox does not
    take SpinList tracks for rows of its own collection."""
    try:
        v = int(db.get_setting(con, "export_master_db_id", None) or 0)
    except Exception:
        v = 0
    if not (0 < v < 1 << 32) or v == OLD_FIXED_DBID:
        v = OLD_FIXED_DBID
        while v == OLD_FIXED_DBID:
            v = random.randrange(1 << 28, 1 << 32)
        try:
            db.set_setting(con, "export_master_db_id", str(v))
        except Exception:
            pass                                # read-only library: still one id for the whole of this export
    return v


def track_bitrate(t):
    """kbps as rekordbox writes it: truncated. For WAV/AIFF it is exact (rate x depth x channels / 1000), so a value the
    importer rounded up (2117 for 2116.8) is truncated again; other formats keep the stored whole number."""
    br = int(t.get("bitrate") or 0)
    sr, bd = int(t.get("sample_rate") or 0), int(t.get("bit_depth") or 0)
    if t.get("file_type") in PCM_TYPES and sr and bd:
        for ch in (2, 1, 4, 6, 8):
            exact = sr * bd * ch / 1000
            if br in (int(exact), int(round(exact))):
                return int(exact)
    return br


def build_model(con, track_rows, playlist_ids, mode, volume, device_name="SpinList", artwork=False, progress=None, keep_paths=None, keep_anlz=None,
                stem_groups=None):
    """Assemble PDB + OneLibrary models. Returns (pdb_model, onelib_model, plan) where plan lists file work."""
    used = {}
    mdb = master_db_id(con)
    # ANLZ slots: (hashed folder, "ANLZ000N"). A track already on the stick whose analysis sits in the folder its unchanged path
    # hashes to keeps exactly that file (rekordbox's own ANLZ0000/ANLZ0001 included); everyone else takes the lowest free number
    # in export order, as rekordbox does when two paths hash to the same folder.
    taken, used_cids = {}, set()
    for tid, kp in (keep_anlz or {}).items():
        dev0 = (keep_paths or {}).get(tid)
        kp = pathlib.PurePosixPath(kp)
        if dev0 and str(kp.parent).lower() == anlz_dir_for(dev0).lower():
            taken[(str(kp.parent).lower(), kp.stem.upper())] = tid
    artists, albums, genres, labels, keyset = {}, {}, {}, {}, {}

    def idof(d, name):
        if not name:
            return 0
        if name not in d:
            d[name] = len(d) + 1
        return d[name]

    tracks, contents, plan, images = [], [], [], []
    art_by_hash, art_blobs = {}, {}
    art_index = _load_art_index() if artwork else {}
    tid_map = {}
    for n, t in enumerate(track_rows, 1):
        tid_map[t["id"]] = n
        keep_paths, keep_anlz = keep_paths or {}, keep_anlz or {}
        if t["id"] in keep_paths:
            dev = keep_paths[t["id"]]
            used[dev.lower()] = t["path"]
        else:
            dev = usb_path_for(t, mode, volume, used)
        a_id, r_id, c_id = idof(artists, t["artist"]), idof(artists, t["remixer"]), idof(artists, t["composer"])
        al_id = idof(albums, (t["album"], a_id)) if t["album"] else 0
        g_id, l_id = idof(genres, t["genre"]), idof(labels, t["label"])
        cam = keys.to_camelot(t["key"]) or ""
        k_id = idof(keyset, cam)
        art_id = 0
        if artwork:
            src_art = t.get("_orig_path") or t["path"]            # a Max Compatibility WAV has no tags: the cover is the original's
            if t.get("artwork"):                                   # set in SpinList (artwork.py): a picture of the person's, or none
                key, raw = user_cover(t["artwork"])
            else:
                key, raw = cover(src_art if os.path.exists(src_art) else volume + dev, art_index)   # original's drive unplugged: the stick's copy
            if key:
                if key not in art_by_hash:
                    art_by_hash[key] = len(art_by_hash) + 1
                    art_blobs[art_by_hash[key]] = (key, raw)
                art_id = art_by_hash[key]
            if progress and n % 50 == 0:
                progress(n, len(track_rows), Msg("Reading artwork", "export.reading_artwork"))
        kept_anl = keep_anlz.get(t["id"])          # the stick's own analysis: re-used, but moved to the folder the player computes
        anl = anlz_dir_for(dev)
        stem = next((st for (d_, st), tid in taken.items() if tid == t["id"] and d_ == anl.lower()), None)
        if stem is None:
            n_slot = 0
            while (anl.lower(), f"ANLZ{n_slot:04d}") in taken:
                n_slot += 1
            stem = f"ANLZ{n_slot:04d}"
            taken[(anl.lower(), stem)] = t["id"]
        content_id = zlib.crc32(dev.encode()) & 0x7fffffff or 1     # rekordbox: PDB 0x14 == OneLibrary masterContentId
        while content_id in used_cids:
            content_id = content_id % 0x7fffffff + 1
        used_cids.add(content_id)
        bitrate = track_bitrate(t)
        row = dict(
            id=n, artwork_id=art_id, sample_rate=t["sample_rate"], file_size=t["size"], key_id=k_id, artist_id=a_id, album_id=al_id,
            genre_id=g_id, label_id=l_id, remixer_id=r_id, composer_id=c_id, bitrate=bitrate,
            track_number=t["track_no"], tempo=int(round(round((t["bpm"] or 0) * 2) / 2 * 100)) if CDJ_EXPORT_V2 else int(round((t["bpm"] or 0) * 100)), disc=t["disc_no"],
            play_count=t["play_count"], year=t["year"], sample_depth=t["bit_depth"],
            duration=int(t["duration"] or 0), color_id=t["color"], rating=t["rating"], file_type=t["file_type"],   # rekordbox truncates
            h14=content_id, h18=mdb & 0xffff, h1a=mdb >> 16, isrc=(t["isrc"] or "") if len(t["isrc"] or "") == 12 else "",
            u2=str(INFO_UPD), u3=str(ANLZ_UPD), u4=str(CUE_UPD), kuvo_public="ON", autoload_hotcues="ON",
            date_added=dates.ensure(con, t),                       # the stored Date Added, never the export date (dates.py)
            release_date="", mix_name=t["mix_name"] or "", analyze_path=f"{anl}/{stem}.DAT",
            analyze_date=ANALYZE_DATE, comment=t["comment"] or "", title=t["title"] or "",
            filename=pathlib.Path(dev).name, file_path=dev)
        tracks.append(row)
        plan.append(dict(track_id=t["id"], n=n, dev_path=dev, src=t["path"], anlz_dir=anl, anlz_stem=stem, anlz_src=t["anlz"],
                         keep_anlz=bool(kept_anl), stick_anlz=kept_anl, size=t["size"], artwork_id=art_id))
        contents.append(dict(
            content_id=n, title=t["title"], titleForSearch=None, subtitle=t["mix_name"] or "",
            bpmx100=row["tempo"], length=row["duration"], trackNo=t["track_no"], discNo=t["disc_no"],
            artist_id_artist=a_id or None, artist_id_remixer=r_id or None, artist_id_originalArtist=None,
            artist_id_composer=c_id or None, artist_id_lyricist=0, album_id=al_id or None, genre_id=g_id or None,
            label_id=l_id or None, key_id=k_id or None, color_id=t["color"], image_id=art_id or None,
            djComment=t["comment"] or "", rating=t["rating"], releaseYear=t["year"], releaseDate="",
            dateCreated=row["date_added"], dateAdded=row["date_added"], path=dev, fileName=row["filename"],
            fileSize=t["size"], fileType=t["file_type"], bitrate=bitrate, bitDepth=t["bit_depth"],
            samplingRate=t["sample_rate"], isrc=row["isrc"], djPlayCount=t["play_count"], isHotCueAutoLoadOn=1,
            isKuvoDeliverStatusOn=1, kuvoDeliveryComment="", masterDbId=mdb, masterContentId=content_id,   # == PDB 0x18 / 0x14
            analysisDataFilePath=row["analyze_path"], analysedBits=ANALYSED_BITS, contentLink=CONTENT_LINK_OL, hasModified=0,
            cueUpdateCount=CUE_UPD, analysisDataUpdateCount=ANLZ_UPD, informationUpdateCount=INFO_UPD))
    # playlists
    pls = [dict(r) for r in con.execute(
        f"select * from playlists where id in {db.IN_LIST} order by seq, id", (db.as_list(playlist_ids),))] if playlist_ids else []
    pl_nodes, pl_entries, ol_pl, ol_plc = [], [], [], []
    pmap = {p["id"]: i + 1 for i, p in enumerate(pls)}
    for p in pls:
        pid = pmap[p["id"]]
        parent = pmap.get(p["parent_id"], 0)
        pl_nodes.append(dict(parent_id=parent, sort=p["seq"] or pid, id=pid, is_folder=bool(p["is_folder"]), name=p["name"]))
        ol_pl.append(dict(playlist_id=pid, sequenceNo=p["seq"] or pid, name=p["name"], image_id=None,
                          attribute=1 if p["is_folder"] else 0, playlist_id_parent=parent))
        if p["is_folder"]:
            continue
        pos = 0
        for track_id in smart.playlist_track_ids(con, p):
            if track_id in tid_map:
                pos += 1
                pl_entries.append(dict(entry=pos, track_id=tid_map[track_id], playlist_id=pid))
                ol_plc.append(dict(playlist_id=pid, content_id=tid_map[track_id], sequenceNo=pos))
    # Stems (stems.py): a "Stems" folder with one playlist per original song, holding the stems in this export
    if stem_groups:
        fid = len(pls) + 1
        base_seq = max([p["seq"] or 0 for p in pls] + [0]) + 1
        pl_nodes.append(dict(parent_id=0, sort=base_seq, id=fid, is_folder=True, name="Stems"))
        ol_pl.append(dict(playlist_id=fid, sequenceNo=base_seq, name="Stems", image_id=None, attribute=1, playlist_id_parent=0))
        for k, (name, tids) in enumerate(stem_groups, 1):
            pid = fid + k
            pl_nodes.append(dict(parent_id=fid, sort=k, id=pid, is_folder=False, name=name))
            ol_pl.append(dict(playlist_id=pid, sequenceNo=k, name=name, image_id=None, attribute=0, playlist_id_parent=fid))
            pos = 0
            for track_id in tids:
                if track_id in tid_map:
                    pos += 1
                    pl_entries.append(dict(entry=pos, track_id=tid_map[track_id], playlist_id=pid))
                    ol_plc.append(dict(playlist_id=pid, content_id=tid_map[track_id], sequenceNo=pos))
    mk = lambda d: [dict(id=i, name=n) for n, i in d.items()]
    pdb_model = dict(
        tracks=tracks, genres=mk(genres), artists=mk(artists),
        albums=[dict(id=i, artist_id=k[1], name=k[0]) for k, i in albums.items()],
        labels=mk(labels), keys=[dict(id=i, name=n) for n, i in keyset.items() if n],
        playlists=pl_nodes, entries=pl_entries, export_date=ANALYZE_DATE,
        artwork=[dict(id=a, path=f"{art_folder(a)}/a{a}.jpg") for a in sorted(art_blobs)])
    ol_model = dict(
        contents=contents, artists=[dict(artist_id=i, name=n, nameForSearch=None) for n, i in artists.items()],
        albums=[dict(album_id=i, name=k[0], artist_id=k[1] or None, image_id=None, isComplation=0, nameForSearch=None)
                for k, i in albums.items()],
        genres=[dict(genre_id=i, name=n) for n, i in genres.items()],
        labels=[dict(label_id=i, name=n) for n, i in labels.items()],
        keys=[dict(key_id=i, name=n) for n, i in keyset.items() if n],
        images=[dict(image_id=a, path=f"{art_folder(a)}/b{a}.jpg") for a in sorted(art_blobs)],
        playlists=ol_pl, playlist_content=ol_plc,
        property=dict(deviceName="", createdDate=ANALYZE_DATE, backGroundColorType=0,     # both as rekordbox 7 writes them
                      myTagMasterDBID=MYTAG_MASTER_DBID))
    if artwork:
        _save_art_index(art_index)
    plan_meta = dict(art_blobs=art_blobs)
    for it in plan:
        it["_meta"] = plan_meta
    return pdb_model, ol_model, plan


def playlist_track_ids_all(con, playlist_ids):
    out = []
    for pid in playlist_ids:
        p = con.execute("select * from playlists where id=?", (pid,)).fetchone()
        if p and not p["is_folder"]:
            out += smart.playlist_track_ids(con, dict(p))
    return list(dict.fromkeys(out))


def cues_for(con, tid):
    return [dict(r) for r in con.execute("select * from cues where track_id=? order by kind, num, start_ms", (tid,))]


def make_anlz_files(con, item, colorway=None, drop_3band=False):
    """Return {ext: bytes} for a plan item: stored analysis with path re-pointed and cue lists regenerated."""
    out = {}
    src = item["anlz_src"]
    if not src and item.get("stick_anlz") and item.get("_vol"):
        # No analysis in the library: the stick's own files are the analysis. Where they already are the file the player reads
        # (hashed folder, same ANLZ000N) they are left exactly as they are; otherwise (e.g. SpinList 1.0.3's id-numbered folders)
        # they are copied byte for byte into the hashed folder, only the PPTH path re-pointed, cues and colours untouched.
        kp = pathlib.PurePosixPath(item["stick_anlz"])
        if str(kp.parent).lower() == item["anlz_dir"].lower() and kp.stem.upper() == item["anlz_stem"]:
            return out
        for ext in ("DAT", "EXT", "2EX"):
            f = pathlib.Path(item["_vol"] + str(kp.parent)) / f"{kp.stem}.{ext}"
            if f.is_file():
                header, chunks = anlz.split(f.read_bytes())
                out[ext] = anlz.build(header, [anlz.ppth_chunk(item["dev_path"]) if tag == b"PPTH" else raw for tag, raw in chunks])
        return out
    if not src:
        return out
    cues = cues_for(con, item["track_id"])
    hot = [c for c in cues if c["kind"] == "hot"]
    mem = [c for c in cues if c["kind"] in ("memory", "loop") and c["kind"] == "memory"]
    loops = [c for c in cues if c["kind"] == "loop"]
    mem_all = mem + loops
    for ext in ("DAT", "EXT", "2EX"):
        if ext == "2EX" and colorway and drop_3band:       # no 3-band data, so a player has only the RGB waveform to draw
            continue
        f = pathlib.Path(src) / f"ANLZ0000.{ext}"            # the library's stored analysis (always ANLZ0000)
        if not f.exists():
            continue
        data = f.read_bytes()
        header, chunks = anlz.split(data)
        new = []
        seen_pcob = seen_pco2 = 0
        for tag, raw in chunks:
            if tag == b"PPTH":
                raw = anlz.ppth_chunk(item["dev_path"])
            elif tag == b"PCOB" and ext == "DAT":
                raw = anlz.build_pcob("hot" if seen_pcob == 0 else "memory", hot if seen_pcob == 0 else mem_all)
                seen_pcob += 1
            elif tag == b"PCO2" and ext == "EXT":
                raw = anlz.build_pco2("hot" if seen_pco2 == 0 else "memory", hot if seen_pco2 == 0 else mem_all)
                seen_pco2 += 1
            new.append(raw)
        data = anlz.build(header, new)
        if colorway and ext == "EXT":                      # CDJ waveform colourway: only the colour bits of the PWV5 waveform change
            from . import cdjwave
            data = cdjwave.recolor_ext(data, colorway, src)
        out[ext] = data
    return out


def extract_artwork(path):
    """Return raw embedded cover bytes or None (tinytag, MIT)."""
    try:
        from tinytag import TinyTag
        img = TinyTag.get(str(path), image=True).images.any
        return img.data if img and img.data else None
    except Exception:
        return None


# Covers (1.0.6: adding one song re-did the artwork of every song on the stick). A song's cover is read from its file and
# shrunk to the four thumbnails once; after that SpinList remembers it here, so an export only reads songs that are new or changed
# and only writes thumbnails the stick does not already hold.
ART_CACHE = db.HOME / "artcache"
THUMBS = (("a{}.jpg", 80), ("a{}_m.jpg", 240), ("b{}.jpg", 80), ("b{}_m.jpg", 240))


def _load_art_index():
    """{audio path: [size, mtime_ns, cover key or ""]} from earlier exports."""
    try:
        return json.loads((ART_CACHE / "index.json").read_text())
    except (OSError, ValueError):
        return {}


def _save_art_index(idx):
    try:
        ART_CACHE.mkdir(parents=True, exist_ok=True)
        tmp = ART_CACHE / "index.json.tmp"
        tmp.write_text(json.dumps(idx))
        os.replace(tmp, ART_CACHE / "index.json")
    except OSError:
        pass                                    # no cache: the next export reads the covers again, nothing else changes


def _thumbs_cached(key):
    d = ART_CACHE / key
    return all((d / name.format(0)).is_file() for name, _ in THUMBS)


def cover(path, idx):
    """(cover key, raw bytes or None). The key names the picture (same picture, same key); raw is None when the thumbnails are
    already made. ("", None) for a song without a cover."""
    path = str(path)
    try:
        st = os.stat(path)
        stamp = [st.st_size, st.st_mtime_ns]
    except OSError:
        stamp = None
    known = idx.get(path)
    if stamp and known and known[:2] == stamp and (not known[2] or _thumbs_cached(known[2])):
        return known[2], None
    raw = extract_artwork(path)
    key = f"{zlib.crc32(raw) ^ len(raw) << 32:x}" if raw else ""
    if stamp:
        idx[path] = stamp + [key]
    return key, raw


def user_cover(value):
    """(cover key, raw or None) for a track's own artwork setting: "user:<hash>" = a picture set in SpinList (artwork.py),
    "none" = no cover on the stick."""
    if not value or not value.startswith("user:"):
        return "", None
    key = "u" + value[5:]
    if _thumbs_cached(key):
        return key, None
    f = db.HOME / "covers" / f"{value[5:]}.jpg"
    try:
        return key, f.read_bytes()
    except OSError:
        return "", None


def _thumbnails(key, raw):
    """The four JPEG thumbnails of a cover, made once and kept in ART_CACHE/key."""
    d = ART_CACHE / key if key else None
    if d is not None and _thumbs_cached(key):
        return [(d / name.format(0)).read_bytes() for name, _ in THUMBS]
    if raw is None:
        raise FileNotFoundError(f"cover {key} is not cached")
    from PIL import Image
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    out = []
    for name, size in THUMBS:
        buf = io.BytesIO()
        im.resize((size, size)).save(buf, "JPEG", quality=88)
        out.append(buf.getvalue())
    if d is not None:
        try:
            d.mkdir(parents=True, exist_ok=True)
            for (name, _), data in zip(THUMBS, out):
                (d / name.format(0)).write_bytes(data)
        except OSError:
            pass
    return out


def _thumbs_or_none(key, raw):
    try:
        return _thumbnails(key, raw)
    except Exception:
        return None                             # write_artwork tries again and reports the problem


# What SpinList last wrote to this stick: {path: [digest, size, mtime]}. A file whose size and date still match its entry holds
# the bytes SpinList wrote, so an export compares against the digest instead of reading the file back off the stick (2026-10-13,
# exporting one song went through every song's analysis; on a slow stick that read-back is most of the export).
# The index only ever saves a read: no entry, or a file changed since, and the file is read and compared as before.
WRITTEN_INDEX = "PIONEER/.spinlist_written.json"


def _load_written(vol):
    try:
        d = json.loads(pathlib.Path(vol + "/" + WRITTEN_INDEX).read_text())
        if isinstance(d, dict) and d.get("v") == 1 and isinstance(d.get("files"), dict):
            return d["files"]
    except (OSError, ValueError):
        pass
    return {}


def _save_written(vol, files):
    f = pathlib.Path(vol + "/" + WRITTEN_INDEX)
    data = json.dumps(dict(v=1, files=files), separators=(",", ":"), sort_keys=True)
    try:
        if f.is_file() and f.read_text() == data:
            return
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f.name + ".tmp")
        tmp.write_text(data)
        os.replace(tmp, f)
    except OSError:
        pass                                    # the next export just reads the files back again


def _same_date(was, now):
    """The date SpinList saw after writing, or the same date as a FAT/exFAT stick keeps it once remounted (10 ms / 2 s steps)."""
    return now == was or (now % 10_000_000 == 0 and abs(now - was) <= 2_000_000_000)


def _digest(data):
    return hashlib.blake2b(data, digest_size=16).hexdigest()


def _same_on_stick(f, data, idx, seen):
    """True when stick file `f` already holds exactly `data`; read back only when the index can't vouch for it."""
    rel = str(f)[len(seen["_vol"]):].lower()
    try:
        st = f.stat()
    except OSError:
        return False
    if st.st_size != len(data):
        return False
    h = _digest(data)
    e = idx.get(rel)
    if e and e[0] == h and e[1] == st.st_size and _same_date(e[2], st.st_mtime_ns):
        seen[rel] = e
        return True
    try:
        same = f.read_bytes() == data
    except OSError:
        return False
    if same:
        seen[rel] = [h, st.st_size, st.st_mtime_ns]
    return same


def _wrote(f, data, seen):
    try:
        seen[str(f)[len(seen["_vol"]):].lower()] = [_digest(data), len(data), f.stat().st_mtime_ns]
    except OSError:
        pass


def write_artwork(vol_root, aid, raw, key=None, idx=None, seen=None):
    """Put cover `aid`'s thumbnails on the stick. A file already holding exactly these bytes is left alone."""
    idx, seen = idx if idx is not None else {}, seen if seen is not None else {"_vol": vol_root}
    folder = pathlib.Path(vol_root + art_folder(aid))
    folder.mkdir(parents=True, exist_ok=True)
    for (name, _), data in zip(THUMBS, _thumbnails(key, raw)):
        f = folder / name.format(aid)
        if _same_on_stick(f, data, idx, seen):
            continue
        f.write_bytes(data)
        _wrote(f, data, seen)


def export(con, target, track_ids=None, playlist_ids=None, mode="copy", copy_audio=True, artwork=True,
           progress=None, device_name=None, dry_run=False, keep_paths=None, keep_anlz=None, colorway=None, drop_3band=False,
           max_compat=None):
    """Export to volume root `target`. mode: 'copy' (Contents/Artist/Album) | 'inplace' (reference files where they are).
    max_compat: write songs older players can't read (FLAC, ALAC, > 48 kHz...) as WAV (compat.py); None = the library setting."""
    target = pathlib.Path(target)
    if not target.is_dir():
        raise FileNotFoundError(target)
    from .usb import protected_volume                       # last line of defence, whatever the caller checked
    why = protected_volume(target)
    if why:
        raise PermissionError(why)
    if playlist_ids:
        extra = playlist_track_ids_all(con, playlist_ids)
        track_ids = list(dict.fromkeys(list(track_ids or []) + extra))
    if not track_ids:
        raise ValueError(Msg("nothing to export", "export.err.nothing_to_export"))
    rows = [dict(r) for r in con.execute(f"select * from tracks where id in {db.IN_LIST} and missing=0 order by id", (db.as_list(track_ids),))]
    if playlist_ids is None:
        playlist_ids = []
    vol = str(target)
    keep_paths = dict(keep_paths) if keep_paths else {}
    rows, conv = compat.prepare(rows, compat.enabled(con) if max_compat is None else bool(max_compat), keep_paths, vol, progress)
    try:
        from . import stems as _stems
        stem_groups = _stems.export_groups(con, [r["id"] for r in rows])
    except Exception:
        stem_groups = []
    with _SHARED:
        pdb_model, ol_model, plan = build_model(con, rows, playlist_ids, mode, vol, device_name or target.name, artwork=artwork, progress=progress,
                                                  keep_paths=keep_paths, keep_anlz=keep_anlz, stem_groups=stem_groups)
    menu, words = cdjmenu.get(con), cdjmenu.get_labels(con)  # the DJ's own player menu, if they set one (else Rekordbox's fixed rows)
    if CDJ_EXPORT_V2:
        pdb_model["menu_rows"], ol_model["menu_rows"] = cdjmenu.pdb_rows(menu, words), cdjmenu.onelib_rows(menu, words)
    result = dict(tracks=len(rows), copied=0, skipped=0, anlz=0, warnings=[], compat=conv)
    result["warnings"] += [Msg(f"not converted for older players, written as it is: {w}", "export.warn.not_converted", detail=w) for w in conv["failed"]]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    pio = target / "PIONEER"
    rb = pio / "rekordbox"
    staging = target / ".cratedeck_staging"
    _remove_tree(staging)
    (staging / "rekordbox").mkdir(parents=True, exist_ok=True)
    # 1. database files -> staging
    (staging / "rekordbox" / "export.pdb").write_bytes(pdb_write.assemble_pdb(pdb_model))
    _copy_to_stick(RES / "exportExt.pdb", staging / "rekordbox" / "exportExt.pdb")
    onelib.write_onelib(staging / "rekordbox" / "exportLibrary.db", ol_model)
    if dry_run:
        result["staging"] = str(staging)
        return msgs.put_list(result, "warnings", result["warnings"])
    # 2. audio (incremental)
    for i, it in enumerate(plan):
        if progress:
            progress(i, len(plan), Msg("Copying songs", "export.copying"))
        dst = pathlib.Path(vol + it["dev_path"])
        src = pathlib.Path(it["src"])
        if mode == "inplace" and src == dst:
            result["skipped"] += 1
            continue
        if copy_audio:
            if dst.exists() and (not src.exists() or dst.stat().st_size == src.stat().st_size):
                result["skipped"] += 1           # already on the stick (its library original may be on a drive that isn't plugged in)
            elif not src.exists():
                if it["track_id"] in (keep_paths or {}):
                    result["warnings"].append(Msg(f"{dst.name} is missing from the USB and its original ({src}) isn't available", "export.warn.missing_original",
                                                  name=dst.name, path=str(src)))
                    continue
                raise FileNotFoundError(Msg(f"{src.name} can't be copied: the file isn't there ({src}). Connect the drive it's on and "
                                            "export again. Nothing on the USB was changed.", "export.err.cant_copy", name=src.name, path=str(src)))
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp = dst.with_name(".cd_" + dst.name)
                shutil.copyfile(src, tmp)
                os.replace(tmp, dst)
                result["copied"] += 1
    # 3. analysis files
    written_idx, seen = (_load_written(vol) if CDJ_EXPORT_V2 else {}), {"_vol": vol}   # 1.0.7: no index, every file read back
    for i, it in enumerate(plan):
        if progress and i % 25 == 0:
            progress(i, len(plan), Msg("Updating analysis", "export.updating_analysis"))
        it["_vol"] = vol
        files = make_anlz_files(con, it, colorway, drop_3band)
        if not files:
            if it.get("keep_anlz"):
                result["anlz"] += 1          # the stick's own analysis for this track stays as it is
                continue
            result["warnings"].append(Msg(f"no analysis for {pathlib.Path(it['dev_path']).name} (CDJ will show no waveform/grid)", "export.warn.no_analysis",
                                          name=pathlib.Path(it["dev_path"]).name))
            continue
        d = pathlib.Path(vol + it["anlz_dir"])
        d.mkdir(parents=True, exist_ok=True)
        stem = it["anlz_stem"]                     # ANLZ0000, or ANLZ0001.. when another track hashes to the same folder
        # Only a file whose bytes change is written (2026-10-08: an export of a few songs rewrote every song's analysis on
        # the stick; lost in 1.0.5, back in 1.0.6). A file already holding exactly these bytes is left alone, with its macOS sidecar.
        keep = {f"{stem}.{ext}" for ext in files}
        changed = set()
        for ext, data in files.items():
            f = d / f"{stem}.{ext}"
            if not _same_on_stick(f, data, written_idx, seen):
                changed.add(f.name)
        # The folder may hold another track's analysis from an earlier export (folders are reused): any ANLZ file this export does
        # not write (e.g. a 2EX left by a Rekordbox-analysed track) would be read by the player with this track, so remove it, and
        # the macOS AppleDouble companion of any file that is rewritten (never ours, rewritten by macOS if needed).
        for old in list(d.iterdir()):
            sidecar = old.name.startswith("._")
            base = old.name[2:] if sidecar else old.name
            if base.upper().startswith(stem + ".") and (base not in keep or (sidecar and base in changed)) and old.is_file():
                try:
                    old.unlink()
                except OSError:
                    pass
        for ext, data in files.items():
            if f"{stem}.{ext}" in changed:
                (d / f"{stem}.{ext}").write_bytes(data)
                _wrote(d / f"{stem}.{ext}", data, seen)
        result["anlz"] += 1
        if changed:
            result["anlz_written"] = result.get("anlz_written", 0) + 1
        else:
            result["anlz_unchanged"] = result.get("anlz_unchanged", 0) + 1
    # 3a. a shared (hashed) folder can still hold an older numbered copy of a song exported now under another number (export
    #     order changed, or the song it once collided with is gone): a second file set whose PPTH names this song's path would be
    #     a stale duplicate, so it goes. Files of songs not in this export are never touched.
    slots = {}
    for it in plan:
        slots.setdefault(it["anlz_dir"].lower(), {})[it["anlz_stem"]] = it["dev_path"]
    for folder, stems in slots.items():
        d = pathlib.Path(vol + folder)
        paths = set(stems.values())
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        for f in entries:
            m = re.fullmatch(r"(ANLZ\d{4})\.DAT", f.name, re.I)
            if not m or m.group(1).upper() in stems:
                continue
            try:
                if anlz.get_path(f.read_bytes()) not in paths:
                    continue
            except Exception:
                continue
            for g in entries:
                b = g.name[2:] if g.name.startswith("._") else g.name
                if b.upper().startswith(m.group(1).upper() + ".") and g.is_file():
                    try:
                        g.unlink()
                    except OSError:
                        pass
    # 3b. artwork thumbnails
    if artwork and plan:
        blobs = list(plan[0]["_meta"]["art_blobs"].items())
        # Covers not made yet (the first export after 1.0.6, or new songs) are shrunk on several cores at once: PIL lets go of
        # Python while it decodes and resizes, and the result is the same bytes as one at a time. Made ones come from the Mac's cache.
        todo = [(key, raw) for _, (key, raw) in blobs if raw is not None and not (key and _thumbs_cached(key))]
        if len(todo) > 1:
            from concurrent.futures import ThreadPoolExecutor
            with _SHARED, ThreadPoolExecutor(max_workers=max(1, min(4, (os.cpu_count() or 2)))) as pool:   # <= 4 threads (memguard RULES.md)
                for k, _ in enumerate(pool.map(lambda kr: _thumbs_or_none(*kr), todo)):
                    if progress and k % 25 == 0:
                        progress(k, len(todo), Msg("Making cover thumbnails (first time only)", "export.making_thumbs"))
        for k, (aid, (key, raw)) in enumerate(blobs):
            if progress and k % 50 == 0:
                progress(k, len(blobs), Msg("Writing covers", "export.writing_covers"))
            try:
                write_artwork(vol, aid, raw, key, written_idx, seen)
            except Exception as e:
                result["warnings"].append(Msg(f"artwork {aid}: {e}", "export.warn.artwork", id=aid, error=str(e)))
    seen.pop("_vol")
    if CDJ_EXPORT_V2:
        _save_written(vol, seen)                   # only the files of this export: the index never outgrows the stick
    # 4. settings files if absent
    for name in ("DEVSETTING.DAT", "DJMMYSETTING.DAT", "MYSETTING.DAT", "MYSETTING2.DAT"):
        if not (pio / name).exists():
            (pio).mkdir(exist_ok=True)
            _copy_to_stick(RES / name, pio / name)
    # 5. swap databases: the stick's current database stays in place until the new one is fully written, readable and the old
    #    one is backed up; then each file is renamed into place (export.pdb last), and a failure part-way puts the old ones back
    staged = staging / "rekordbox"
    from .pdb import Pdb
    for name in DB_FILES:
        _flush(staged / name)
    n_staged = len(Pdb(str(staged / "export.pdb")).tracks())
    if n_staged != len(rows):
        raise RuntimeError(Msg(f"the new database reads back {n_staged:,} tracks instead of {len(rows):,}; nothing on the USB was changed",
                               "export.err.readback", n=n_staged, n2=len(rows)))
    rb.mkdir(parents=True, exist_ok=True)
    backup = pio / f"rekordbox.backup-{stamp}"
    n_b = 1
    while backup.exists():                                  # two exports in the same second must never share (or overwrite) a backup
        n_b += 1
        backup = pio / f"rekordbox.backup-{stamp}-{n_b}"
    old = [n for n in DB_FILES + ("RBFLTR.DAT", BROKEN_MARK) if (rb / n).is_file()]
    if old:
        backup.mkdir()
        for n in old:
            _copy_to_stick(rb / n, backup / n)
            _flush(backup / n)
            if (backup / n).stat().st_size != (rb / n).stat().st_size:
                raise OSError(Msg(f"backing up {n} failed (size differs); nothing on the USB was changed", "export.err.backup_failed", name=n))
    done = []
    try:
        _install(staged, rb, DB_FILES, move=True, done=done)
    except BaseException:
        try:
            _install(backup, rb, [n for n in done if n in old], move=False)
        except Exception:
            pass
        raise
    if BROKEN_MARK in old:                      # backed up above; a stale marker makes rekordbox reject the new database too
        try:
            (rb / BROKEN_MARK).unlink()
            if (rb / ("._" + BROKEN_MARK)).is_file():
                (rb / ("._" + BROKEN_MARK)).unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            result["warnings"].append(Msg(f"could not remove rekordbox's {BROKEN_MARK} marker: {e}", "export.warn.marker", marker=BROKEN_MARK, error=str(e)))
    try:
        _remove_tree(staging)
    except OSError:
        pass
    result["backup"] = str(backup) if old else None
    # 6. DJ name the player shows when the stick loads (only if the DJ set one; the stick's own file is kept in the backup folder)
    name = (db.get_setting(con, cdjmenu.NAME_KEY, "") or "") if CDJ_EXPORT_V2 else ""
    if name:
        prof = pio / "djprofile.nxs"
        try:
            cur = prof.read_bytes() if prof.is_file() else None
            data = cdjmenu.build_profile(name, cur)
            if cur != data:
                if cur is not None:
                    backup.mkdir(exist_ok=True)
                    _copy_to_stick(prof, backup / "djprofile.nxs")
                    result["backup"] = str(backup)
                tmp = pio / ".cd_djprofile.nxs"
                tmp.write_bytes(data)
                _flush(tmp)
                os.replace(tmp, prof)
            result["dj_name"] = name
        except OSError as e:
            result["warnings"].append(Msg(f"DJ name not written: {e}", "export.warn.dj_name", error=str(e)))
    con.execute("delete from usb_manifest where volume=?", (vol,))
    con.executemany("insert into usb_manifest(volume,track_id,dev_path,exported_at) values(?,?,?,?)",
                    [(vol, it["track_id"], it["dev_path"], time.time()) for it in plan])
    con.commit()
    return msgs.put_list(result, "warnings", result["warnings"])


def restore(target, backup_name=None):
    """Put a backup's database back (the newest restorable one unless named). Works when PIONEER/rekordbox is gone too."""
    pio = pathlib.Path(target) / "PIONEER"
    if backup_name:
        b = pio / pathlib.Path(backup_name).name
        if not (b / "export.pdb").is_file():
            raise FileNotFoundError(Msg(f"no database backup named {b.name} on this drive", "export.err.no_backup_named", name=b.name))
    else:
        bs = backups(target)
        if not bs:
            raise FileNotFoundError(Msg("There's no earlier SpinList database on this drive to go back to (Undo works from the second export on).", "export.err.no_earlier"))
        b = bs[0]
    rb = pio / "rekordbox"
    rb.mkdir(parents=True, exist_ok=True)
    _install(b, rb, [n for n in DB_FILES + ("RBFLTR.DAT",) if (b / n).is_file()], move=False)
    return str(b)
