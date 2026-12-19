"""Finding music files that moved: the places to look, a name index of what is there, and the match rule, 21 Oct 2026.

When tracks show as missing, SpinList first looks by itself in the person's Music, Downloads and Desktop folders and on every mounted
drive (/Volumes/* on a Mac, drive letters on Windows), matching by file name + size (duration breaks a tie), inside a time and size cap
so a big drive cannot keep the person waiting. Only after that does it ask for a folder (a native folder picker in the window).

Nothing here moves, copies or writes a music file. Names are compared in NFC and lower case, so a name typed on one drive in one Unicode
spelling still matches the same name stored in the other (macOS keeps NFD on some formats, Windows and exFAT usually NFC)."""
import os
import sys
import time
import unicodedata

from .msgs import Msg

# Folders that never hold a person's music and can hold millions of files (checked in lower case).
SKIP_DIRS = {"$recycle.bin", "system volume information", "node_modules", "backups.backupdb", ".trashes", ".spotlight-v100", ".fseventsd",
             "windows", "program files", "program files (x86)", "programdata", "appdata", "recovery", "$winreagent"}
SKIP_SUFFIX = (".app", ".photoslibrary", ".framework", ".xcodeproj", ".bundle")

TOTAL_SECONDS = 90          # the whole automatic search stops here, whatever is left
MIN_ROOT_SECONDS = 10       # every place gets at least this long, so a huge first drive cannot starve the others
MAX_ENTRIES = 2_000_000     # folders + files looked at, over all places


def nfc(s):
    return unicodedata.normalize("NFC", s)


def name_key(name):
    return nfc(name).lower()


def existing(path):
    """`path` if it exists, else the same path spelled in the other Unicode form (NFC / NFD) if that exists, else None."""
    if not path:
        return None
    try:
        if os.path.exists(path):
            return path
        for form in ("NFC", "NFD"):
            alt = unicodedata.normalize(form, path)
            if alt != path and os.path.exists(alt):
                return alt
    except (OSError, ValueError):
        pass
    return None


def auto_roots():
    """[(label, path)] in the order they are searched: the person's own folders first, then every mounted drive."""
    home = os.path.expanduser("~")
    out = [(n, os.path.join(home, n)) for n in ("Music", "Downloads", "Desktop")]
    if sys.platform == "win32":
        import string
        for L in string.ascii_uppercase:
            d = f"{L}:\\"
            try:
                if os.path.isdir(d):
                    out.append((f"{L}:", d))
            except OSError:
                pass
    else:
        vol = "/Volumes"
        try:
            for n in sorted(os.listdir(vol)):
                p = os.path.join(vol, n)
                try:
                    if n.startswith(".") or n.startswith("com.apple.") or os.path.realpath(p) == "/" or not os.path.isdir(p):      # "Macintosh HD" is the start disk
                        continue
                except OSError:
                    continue
                out.append((n, p))
        except OSError:
            pass
    seen, res = set(), []
    for label, p in out:
        try:
            rp = os.path.realpath(p)
        except OSError:
            continue
        if os.path.isdir(rp) and rp not in seen:
            seen.add(rp)
            res.append((label, p))
    return res


def build_index(roots, wanted, progress=None, auto=False):
    """Walk `roots` (paths, or (label, path) pairs) and index only the files whose name is in `wanted` (a set of name_key()s).
    Returns (index {name_key: [paths]}, info {searched: [labels], capped: bool, entries: int}). With auto=True the whole walk is capped
    in time and size, and a place is skipped once every wanted name has been seen at least once in an earlier place."""
    items = [(r, r) if isinstance(r, str) else r for r in roots]
    idx, seen_names = {}, set()
    info = dict(searched=[], capped=False, entries=0)
    t0 = time.time()
    for k, (label, root) in enumerate(items):
        if auto:
            left = TOTAL_SECONDS - (time.time() - t0)
            if left <= 0 or info["entries"] >= MAX_ENTRIES:
                info["capped"] = True
                break
            if wanted and wanted <= seen_names:
                break
            budget = max(MIN_ROOT_SECONDS, left / max(1, len(items) - k))
            stop_at = min(time.time() + budget, t0 + TOTAL_SECONDS)
        else:
            stop_at = None
        info["searched"].append(label)
        if progress:
            progress(info["entries"], 0, Msg(f"Searching {label}", "relink.searching", where=label))
        try:
            for dp, dn, fn in os.walk(os.path.expanduser(root), onerror=lambda e: None):
                dn[:] = [d for d in dn if not d.startswith(".") and d.lower() not in SKIP_DIRS and not d.lower().endswith(SKIP_SUFFIX)]
                for f in fn:
                    if f.startswith("."):
                        continue
                    nk = name_key(f)
                    if nk in wanted:
                        idx.setdefault(nk, []).append(os.path.join(dp, f))
                        seen_names.add(nk)
                info["entries"] += 1 + len(fn)
                if progress and info["entries"] % 400 < len(fn) + 1:
                    progress(info["entries"], 0, Msg(f"Searching {label}", "relink.searching", where=label))
                if stop_at and (time.time() > stop_at or info["entries"] >= MAX_ENTRIES):
                    info["capped"] = True
                    break
        except OSError:
            continue
    return idx, info


def _duration(path):
    try:
        from tinytag import TinyTag
        return float(TinyTag.get(path).duration or 0)
    except Exception:
        return 0.0


def pick(cands, size=0, duration=0, tol=4096, taken=()):
    """The file in `cands` that is this track: same size (within `tol`; no size known = any), not already another track's file; when
    several fit, the one whose length matches (within 1.5 s), else the closest size. None when nothing fits."""
    ok = []
    for c in cands:
        if c in taken:
            continue
        try:
            sz = os.path.getsize(c)
        except OSError:
            continue
        d = abs(sz - size) if size else 0
        if not size or d <= tol:
            ok.append((d, c))
    if not ok:
        return None
    if len(ok) > 1 and duration:
        near = [(d, c) for d, c in ok if abs(_duration(c) - duration) <= 1.5]
        if near:
            ok = near
    return min(ok, key=lambda x: x[0])[1]
