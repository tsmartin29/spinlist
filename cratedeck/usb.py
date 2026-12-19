"""USB discovery, preflight ("USB Doctor") and post-export verification."""
import os
import pathlib
import plistlib
import re
import shutil
import subprocess
import time

from . import db, exporter, msgs
from .msgs import Msg

FORBIDDEN = re.compile(r'[<>:"|?*\x00-\x1f]')
MAX_PATH = 250          # CDJ firmware truncates/fails on very long paths; keep well under 255
MAX_SEGMENT = 200

# Junk cleaning (macOS "._" files and .DS_Store) only ever happens inside the folders SpinList writes on a stick. Folders in
# PROTECTED_DIRS are also skipped when counting junk for the USB Doctor (3 Oct 2026).
MANAGED_DIRS = ("PIONEER", "Contents")
PROTECTED_DIRS = {"Sample Packs Backup (copy of USB stick)", "Ableton User Library", "DJ MASTER"}
# A stick with one of these folders at its root holds someone's sample library (possibly the only copy).
# SpinList never exports to it (3 Oct 2026: DJ exports go to another stick).
NO_WRITE_MARKERS = ("Ableton User Library",)


def protected_volume(target):
    """A plain reason if SpinList must never write to this drive, else ''."""
    root = pathlib.Path(target)
    for m in NO_WRITE_MARKERS:
        if (root / m).exists():
            return Msg(f"This drive holds a sample library (the \"{m}\" folder), so SpinList won't export to it and your "
                       "samples stay safe. Choose another USB for your DJ music.", "usb.protected", folder=m)
    return ""


def volumes():
    """Mounted external volumes with filesystem info."""
    out = []
    for p in sorted(pathlib.Path("/Volumes").iterdir()):
        if not p.is_dir() or p.is_symlink() or p.name.startswith((".", "com.apple")):
            continue
        try:
            st = shutil.disk_usage(p)
        except OSError:
            continue
        info = {}
        try:
            r = subprocess.run(["diskutil", "info", "-plist", str(p)], capture_output=True, timeout=8)
            info = plistlib.loads(r.stdout) if r.returncode == 0 else {}
        except Exception:
            pass
        if info.get("Internal") and not info.get("Removable") and not info.get("Ejectable", False) \
                and info.get("BusProtocol") not in ("USB",):
            continue
        fs = (info.get("FilesystemName") or info.get("FilesystemType") or "").lower()
        out.append(dict(
            name=p.name, path=str(p), fs=fs, total=st.total, free=st.free, used=st.used,
            protocol=info.get("BusProtocol"), removable=bool(info.get("Removable") or info.get("Ejectable")),
            has_pioneer=(p / "PIONEER").is_dir(), has_master=(p / "DJ MASTER").is_dir(),
            uuid=info.get("VolumeUUID"), writable=bool(info.get("WritableVolume", True)),
            fstype=(info.get("FilesystemType") or "").lower(), whole_disk=info.get("ParentWholeDisk") or ""))
    return out


def _partition_scheme(whole_disk):
    try:
        r = subprocess.run(["diskutil", "info", "-plist", whole_disk], capture_output=True, timeout=8)
        return (plistlib.loads(r.stdout).get("Content") or "") if r.returncode == 0 else ""
    except Exception:
        return ""


def format_check(vinfo):
    """What about a drive's format could stop it working in the booth (2026-10-13). Returns (blockers, warnings).
    Every Pioneer/AlphaTheta player reads FAT32 (and FAT16, HFS+); exFAT only the CDJ-3000 generation and newer (the CDJ-2000NXS2
    and older don't); no player reads APFS or NTFS."""
    blockers, warnings = [], []
    if not vinfo:
        return blockers, warnings
    t, name = vinfo.get("fstype") or "", vinfo.get("fs") or ""
    fix = "Reformat it in Disk Utility as MS-DOS (FAT32), which every player reads, or exFAT (CDJ-3000 and newer)."
    if t == "apfs" or "apfs" in name:
        blockers.append(Msg("This drive is formatted as APFS, which no DJ player can read. " + fix, "usb.format.apfs"))
    elif t == "ntfs" or "ntfs" in name:
        blockers.append(Msg("This drive is formatted as NTFS, which no DJ player can read (and a Mac can't write to). " + fix, "usb.format.ntfs"))
    elif t and t not in ("exfat", "msdos", "hfs"):
        blockers.append(Msg(f"This drive is formatted as {name or t}, which DJ players can't read. " + fix, "usb.format.other", fs=name or t))
    elif not vinfo.get("writable", True):
        blockers.append(Msg("This drive is read-only, so SpinList can't write to it.", "usb.format.read_only"))
    if t == "exfat" or (not t and "exfat" in name):
        warnings.append(Msg("exFAT drive: CDJ-3000s and newer players read it, but a CDJ-2000NXS2 or older won't. "
                            "If the booth might have older players, use a USB formatted MS-DOS (FAT32).", "usb.warn.exfat"))
    elif t == "msdos" and vinfo.get("whole_disk") and _partition_scheme(vinfo["whole_disk"]) == "GUID_partition_scheme":
        warnings.append(Msg("This USB uses a GUID partition map. Some older players only see drives with a Master Boot Record map: "
                            "if a player doesn't show it, reformat it in Disk Utility with Scheme: Master Boot Record.", "usb.warn.guid"))
    return blockers, warnings


def playlists_dropped(con, target, playlist_ids):
    """Playlists on the stick now that an export of `playlist_ids` would no longer list (an export writes the stick's whole
    database from what is ticked; their files stay on the stick and Undo brings them back)."""
    f = pathlib.Path(target) / "PIONEER/rekordbox/export.pdb"
    if not f.exists():
        return []
    try:
        from .pdb import Pdb
        on_stick = [n["name"] for n in Pdb(str(f)).playlists() if not n["is_folder"]]
    except Exception:
        return []
    from .usbadd import _expand_playlists
    ids, _ = _expand_playlists(con, playlist_ids or [])
    ticked = {r[0] for r in con.execute(f"select name from playlists where id in {db.IN_LIST}", (db.as_list(ids),))} if ids else set()
    return list(dict.fromkeys(n for n in on_stick if n not in ticked))


def preflight(con, target, track_ids=None, playlist_ids=None, mode="copy", replaces_db=False, max_compat=None):
    """Return {'blockers': [...], 'warnings': [...], 'stats': {...}} without touching the drive.
    replaces_db: this is a full export (Send to USB), which rewrites the stick's database from what is ticked.
    max_compat: songs older players can't read go on as WAV (compat.py); None = the library setting."""
    target = pathlib.Path(target)
    blockers, warnings = [], []
    dropped = playlists_dropped(con, target, playlist_ids) if replaces_db else []
    if dropped:
        shown = ", ".join(f"“{n}”" for n in dropped[:6])
        names = shown + (f" and {len(dropped) - 6} more" if len(dropped) > 6 else "")
        text = (f"{len(dropped):,} playlist{'s' if len(dropped) > 1 else ''} already on the USB ({names}) "
                f"{'aren’t' if len(dropped) > 1 else 'isn’t'} ticked, so the player won't list {'them' if len(dropped) > 1 else 'it'} after this export. "
                f"Tick {'them' if len(dropped) > 1 else 'it'} to keep {'them' if len(dropped) > 1 else 'it'}, or drag songs onto the drive in the sidebar to add without removing anything. "
                "The files stay on the USB, and Undo brings the old database back.")
        warnings.append(Msg(text, "usb.warn.playlists_dropped_more", n=len(dropped), names=shown, more=len(dropped) - 6) if len(dropped) > 6
                        else Msg(text, "usb.warn.playlists_dropped", n=len(dropped), names=shown))
    why = protected_volume(target)                         # first, so it shows even before anything is selected
    if why:
        blockers.append(why)
    vinfo = next((v for v in volumes() if v["path"] == str(target)), {})
    fb, fw = format_check(vinfo)
    blockers += fb
    warnings += fw
    if playlist_ids:
        track_ids = list(dict.fromkeys(list(track_ids or []) + exporter.playlist_track_ids_all(con, playlist_ids)))
    idl = db.as_list(track_ids or [])
    rows = [dict(r) for r in con.execute(f"select * from tracks where id in {db.IN_LIST} order by id", (idl,))]
    if not rows:
        blockers.append(Msg("Nothing selected to export.", "usb.block.nothing_selected"))
        return _with_msgs(dict(blockers=blockers, warnings=warnings, stats={}, issues=[], dropped=dropped))
    issues = []
    need_copy = 0
    used = {}
    stats = dict(tracks=len(rows), missing=0, unanalyzed=0, no_bpm=0, no_key=0, long_paths=0, bad_names=0, need_bytes=0)
    for t in rows:
        src = pathlib.Path(t["path"])
        if t["missing"] or not src.exists():
            stats["missing"] += 1
            issues.append(dict(level="blocker", track_id=t["id"], **msgs.fields("msg", Msg(f"Missing file: {t['path']}", "usb.issue.missing", path=t["path"]))))
            continue
        if src.stat().st_size == 0:
            stats["empty"] = stats.get("empty", 0) + 1
            issues.append(dict(level="blocker", track_id=t["id"], **msgs.fields("msg", Msg(f"Zero-byte file: {src.name}", "usb.issue.zero_byte", name=src.name))))
            continue
        dev = exporter.usb_path_for(t, mode, str(target), used)
        if len(dev) > MAX_PATH:
            stats["long_paths"] += 1
            issues.append(dict(level="warning", track_id=t["id"], **msgs.fields("msg", Msg(f"Path is {len(dev):,} chars (CDJ limit is ~255): {dev[:80]}…", "usb.issue.long_path", n=len(dev), path=dev[:80]))))
        if any(len(s) > MAX_SEGMENT for s in dev.split("/")):
            issues.append(dict(level="warning", track_id=t["id"], **msgs.fields("msg", Msg(f"A folder/file name is too long: {src.name}", "usb.issue.name_too_long", name=src.name))))
        if FORBIDDEN.search(dev):
            stats["bad_names"] += 1
            issues.append(dict(level="warning", track_id=t["id"], **msgs.fields("msg", Msg(f"Characters CDJs/exFAT dislike in path: {dev[:80]}", "usb.issue.bad_chars", path=dev[:80]))))
        if not t["anlz"]:
            stats["unanalyzed"] += 1
            issues.append(dict(level="warning", track_id=t["id"], **msgs.fields("msg", Msg(f"Not analyzed (no waveform/beat grid on CDJ): {src.name}", "usb.issue.not_analyzed", name=src.name))))
        if not t["bpm"]:
            stats["no_bpm"] += 1
        if not t["key"]:
            stats["no_key"] += 1
        dst = pathlib.Path(str(target) + dev)
        if mode == "copy" and not (dst.exists() and dst.stat().st_size == src.stat().st_size):
            stats["need_bytes"] += src.stat().st_size
    from . import compat
    if compat.enabled(con) if max_compat is None else max_compat:
        ok_rows = [t for t in rows if not t["missing"] and os.path.isfile(t["path"])]
        n_conv, extra, cached = compat.estimate(ok_rows)
        stats.update(convert=n_conv, convert_cached=cached)
        if n_conv:
            stats["need_bytes"] = max(0, stats["need_bytes"] + extra)
            text = (f"Max Compatibility: {n_conv} song{'s' if n_conv > 1 else ''} (FLAC, ALAC or high-resolution) will go on the USB as WAV"
                    f"{f' ({cached:,} already converted)' if cached else ''}. Your library files are not changed.")
            warnings.append(Msg(text, "usb.warn.max_compat_cached", n=n_conv, count=n_conv, n2=cached) if cached
                            else Msg(text, "usb.warn.max_compat", n=n_conv, count=n_conv))
    else:
        n_new = sum(1 for t in rows if compat.quick_needs(t))
        if n_new:
            stats["incompatible"] = n_new
            warnings.append(Msg(f"{n_new:,} song{'s are' if n_new > 1 else ' is'} FLAC or high-resolution, which a CDJ-2000NXS or older can't play. "
                                "Turn on Max Compatibility to put them on the USB as WAV.", "usb.warn.incompatible", n=n_new))
    du = shutil.disk_usage(target)
    reserve = min(256 * 1024 * 1024, du.total // 10)          # room for the database, analysis and artwork (a tenth of a small stick)
    if mode == "copy" and stats["need_bytes"] and stats["need_bytes"] > vinfo.get("free", du.free) - reserve:
        size = lambda b: f"{b / 1e9:,.1f} GB" if b >= 1e9 else f"{max(1, round(b / 1e6)):,} MB"
        blockers.append(Msg(f"Not enough free space: the new songs need {size(stats['need_bytes'] + reserve)} with room for their analysis, "
                            f"and the drive has {size(du.free)} free.", "usb.block.no_space", need=size(stats["need_bytes"] + reserve), free=size(du.free),
                            need_bytes=stats["need_bytes"] + reserve, free_bytes=du.free))
    if stats["missing"]:
        blockers.append(Msg(f"{stats['missing']:,} selected tracks are missing on disk (they'd show as unplayable on the CDJ).", "usb.block.missing_tracks", n=stats["missing"]))
    if stats.get("empty"):
        blockers.append(Msg(f"{stats['empty']:,} selected {'tracks are empty (0-byte) files' if stats['empty'] > 1 else 'track is an empty (0-byte) file'} and would be unplayable on the CDJ. "
                            "Library health > Delete empty files removes them.", "usb.block.empty_files", n=stats["empty"]))
    if not os.access(target, os.W_OK):
        blockers.append(Msg("Drive is read-only.", "usb.block.read_only"))
    junk = managed_junk(target)
    if junk["appledouble"]:
        warnings.append(Msg(f"{junk['appledouble']:,} macOS '._' junk files in the USB's PIONEER/Contents folders (safe to remove; can confuse some players).",
                            "usb.warn.junk", n=junk["appledouble"]))
    if stats["unanalyzed"]:
        warnings.append(Msg(f"{stats['unanalyzed']:,} tracks have no analysis yet: run Analyze first for waveforms and beat grids.", "usb.warn.unanalyzed", n=stats["unanalyzed"]))
    if stats["long_paths"]:
        warnings.append(Msg(f"{stats['long_paths']:,} tracks have very long paths.", "usb.warn.long_paths", n=stats["long_paths"]))
    dup = con.execute(
        f"select count(*) from (select lower(artist||title) k from tracks where id in {db.IN_LIST} group by k having count(*)>1)",
        (idl,)).fetchone()[0]
    if dup:
        warnings.append(Msg(f"{dup} possible duplicate tracks in this selection.", "usb.warn.duplicates", n=dup))
    return _with_msgs(dict(blockers=blockers, warnings=warnings, stats=stats, issues=issues[:500], junk=junk, volume=vinfo, dropped=dropped))


def _with_msgs(d):
    """Add blockers_msgs / warnings_msgs (the codes of the messages in those lists) to a preflight result."""
    msgs.put_list(d, "blockers", d["blockers"])
    msgs.put_list(d, "warnings", d["warnings"])
    return d


def find_junk(root, limit=200000):
    root = pathlib.Path(root)
    ad, ds, spot, n = 0, 0, 0, 0
    paths = []
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in (".Spotlight-V100", ".fseventsd", ".Trashes", "System Volume Information") and d not in PROTECTED_DIRS]
        for f in fn:
            n += 1
            if f.startswith("._"):
                ad += 1
                paths.append(os.path.join(dp, f))
            elif f == ".DS_Store":
                ds += 1
                paths.append(os.path.join(dp, f))
        if n > limit:
            break
    return dict(appledouble=ad, ds_store=ds, paths=paths[:2000])


def managed_junk(root):
    """Junk counted only where SpinList cleans it (PIONEER/, Contents/), so "Remove junk" really makes the count go away."""
    root = pathlib.Path(root)
    out = dict(appledouble=0, ds_store=0, paths=[])
    for sub in MANAGED_DIRS:
        if (root / sub).is_dir():
            j = find_junk(root / sub)
            out["appledouble"] += j["appledouble"]; out["ds_store"] += j["ds_store"]; out["paths"] += j["paths"]
    return out


def clean_junk(root):
    # Only inside the folders SpinList itself writes (PIONEER, Contents): the rest of a stick is the person's own files
    # (sample packs, backups) and SpinList never deletes anything there, junk or not.
    n = 0
    root = pathlib.Path(root)
    paths = []
    for sub in MANAGED_DIRS:
        if (root / sub).is_dir():
            paths += find_junk(root / sub)["paths"]
    for p in paths:
        try:
            os.remove(p)
            n += 1
        except OSError:
            pass
    return n


def verify_export(con, target, plan_or_ids=None, deep=False, progress=None):
    """Post-export check: every DB row's file exists, size matches, PDB/ANLZ readable; deep = full read of every file
    (catches flaky flash/bad sectors: the classic 'track won't load in the booth' cause)."""
    from .pdb import Pdb
    target = pathlib.Path(target)
    problems = []
    p = Pdb(str(target / "PIONEER/rekordbox/export.pdb"))
    tracks = p.tracks()
    for i, t in enumerate(tracks):
        f = pathlib.Path(str(target) + t["file_path"])
        if not f.exists():
            problems.append(dict(kind="missing", path=t["file_path"]))
            continue
        if f.stat().st_size != t["file_size"]:
            problems.append(dict(kind="size", path=t["file_path"], have=f.stat().st_size, want=t["file_size"]))
        a = pathlib.Path(str(target) + t["analyze_path"])
        if not a.exists():
            problems.append(dict(kind="no_analysis", path=t["analyze_path"]))
        if deep:
            try:
                with open(f, "rb") as fh:
                    while fh.read(8 * 1024 * 1024):
                        pass
            except OSError as e:
                problems.append(dict(kind="read_error", path=t["file_path"], error=str(e)))
        if progress and i % 25 == 0:
            progress(i, len(tracks), Msg("verify", "export.verify_step"))
    return dict(checked=len(tracks), problems=problems, ok=not problems)


def blockers(path):
    """Processes holding files open on a volume (name + pid)."""
    try:
        r = subprocess.run(["lsof", "-F", "pcn", "--", str(path)], capture_output=True, text=True, timeout=20)
    except Exception:
        return []
    out, cur = {}, None
    for line in r.stdout.splitlines():
        if line.startswith("p"):
            cur = int(line[1:])
            out.setdefault(cur, dict(pid=cur, name="", files=0))
        elif line.startswith("c") and cur:
            out[cur]["name"] = line[1:]
        elif line.startswith("n") and cur:
            out[cur]["files"] += 1
    return [b for b in out.values() if b["pid"] != os.getpid()]


def eject(path, force=False):
    """Flush, unmount and eject. Returns dict(ok, message, blockers)."""
    path = str(path)
    if not path.startswith("/Volumes/"):
        return dict(msgs.fields("message", Msg("Only external volumes can be ejected.", "usb.eject.only_external")), ok=False, blockers=[])
    if not os.path.exists(path):
        return dict(msgs.fields("message", Msg("Already ejected.", "usb.eject.already")), ok=True, blockers=[])
    try:
        os.sync()
    except Exception:
        pass
    cmd = ["diskutil", "unmount", "force", path] if force else ["diskutil", "eject", path]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if force and r.returncode == 0:
        r = subprocess.run(["diskutil", "eject", path], capture_output=True, text=True, timeout=120)
    ok = r.returncode == 0 or not os.path.exists(path)
    msg = (r.stdout + r.stderr).strip()
    return dict(ok=ok, message=msg, blockers=[] if ok else blockers(path))


# ------------------------------------------------------------------ browsing a stick
_USAGE = {}


def contents(con, target):
    """What the CDJ sees: tracks and playlists from export.pdb, each matched against the SpinList library."""
    from . import newtracks
    from .pdb import Pdb
    target = pathlib.Path(target)
    f = target / "PIONEER/rekordbox/export.pdb"
    if not f.exists():
        return dict(tracks=[], playlists=[], has_db=False)
    p = Pdb(str(f))
    st = newtracks.stick_state(con, target)
    art = {a["id"]: a["name"] for a in p.named(2, "artist")}
    alb = {a["id"]: a["name"] for a in p.named(3, "album")}
    gen = {a["id"]: a["name"] for a in p.named(1, "genre")}
    key = {a["id"]: a["name"] for a in p.named(5, "key")}
    tracks = []
    for t in p.tracks():
        fp = pathlib.Path(str(target) + t["file_path"])
        tracks.append(dict(
            id=t["id"], title=t["title"], artist=art.get(t["artist_id"], ""), album=alb.get(t["album_id"], ""),
            genre=gen.get(t["genre_id"], ""), key=key.get(t["key_id"], ""), bpm=t["tempo"] / 100.0, duration=t["duration"],
            path=t["file_path"], size=t["file_size"], year=t["year"], rating=t["rating"],
            in_library=st["id2lib"].get(t["id"]), file_ok=fp.exists() and fp.stat().st_size == t["file_size"],
            analysis_ok=(pathlib.Path(str(target) + t["analyze_path"])).exists()))
    ents = {}
    for e in p.entries():
        ents.setdefault(e["playlist_id"], []).append(e)
    pls = [dict(id=n["id"], name=n["name"], parent=n["parent_id"], folder=n["is_folder"],
                tracks=[e["track_id"] for e in sorted(ents.get(n["id"], []), key=lambda e: e["entry"])])
           for n in p.playlists()]
    junk = managed_junk(target)
    return dict(tracks=tracks, playlists=pls, has_db=True, has_onelib=(target / "PIONEER/rekordbox/exportLibrary.db").exists(),
                problems=sum(1 for t in tracks if not t["file_ok"]), stick_only=sum(1 for t in tracks if t["in_library"] is None),
                junk=junk["appledouble"] + junk["ds_store"])


def list_dir(target, rel):
    root = pathlib.Path(target).resolve()
    d = (root / rel.lstrip("/")).resolve()
    if root != d and root not in d.parents:
        raise ValueError("outside the drive")
    out = []
    for e in sorted(os.scandir(d), key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower())):
        if e.name.startswith("._") or e.name in (".Spotlight-V100", ".fseventsd", ".Trashes", "System Volume Information"):
            continue
        try:
            st = e.stat()
            isd = e.is_dir(follow_symlinks=False)
            out.append(dict(name=e.name, dir=isd, size=0 if isd else st.st_size, mtime=st.st_mtime,
                            items=(len(os.listdir(e.path)) if isd else None)))
        except OSError:
            pass
    return dict(path="/" + str(d.relative_to(root)).replace(".", "") if d != root else "/", entries=out)


def usage(target):
    """Storage by top-level folder (cached for a minute; walks the drive once)."""
    import time
    t = _USAGE.get(target)
    if t and time.time() - t[0] < 60:
        return t[1]
    root = pathlib.Path(target)
    parts = {}
    for e in os.scandir(root):
        if e.name.startswith(".") or e.name in ("System Volume Information",):
            continue
        tot = n = 0
        if e.is_dir(follow_symlinks=False):
            for dp, dn, fn in os.walk(e.path):
                for f in fn:
                    try:
                        tot += os.path.getsize(os.path.join(dp, f))
                        n += 1
                    except OSError:
                        pass
        else:
            try:
                tot, n = e.stat().st_size, 1
            except OSError:
                pass
        parts[e.name] = dict(name=e.name, bytes=tot, files=n)
    du = shutil.disk_usage(root)
    res = dict(folders=sorted(parts.values(), key=lambda x: -x["bytes"]), total=du.total, free=du.free)
    _USAGE[target] = (time.time(), res)
    return res
