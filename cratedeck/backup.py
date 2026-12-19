"""Library snapshots: automatic safety net before risky operations, with one-click restore."""
import os
import pathlib
import sqlite3
import time

from . import db
from . import msgs
from .msgs import Msg

KEEP = 25


def _dir():
    d = db.HOME / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def snapshot(reason):
    """Consistent copy of the live library (SQLite online backup API: safe while the app is running)."""
    name = f"{time.strftime('%Y%m%d-%H%M%S')}-{reason}.db"
    dst = _dir() / name
    src = sqlite3.connect(str(db.HOME / "library.db"))
    out = sqlite3.connect(str(dst))
    try:
        src.backup(out)
    finally:
        out.close()
        src.close()
    for old in sorted(_dir().glob("*.db"))[:-KEEP]:
        try:
            old.unlink()
        except OSError:
            pass
    return name


REASONS = {"before-import": Msg("before import", "snapshot.before_import"), "before-merge": Msg("before merge", "snapshot.before_merge"),
           "before-empty-cleanup": Msg("before empty cleanup", "snapshot.before_empty_cleanup"), "before-restore": Msg("before restore", "snapshot.before_restore"),
           "before-full-restore": Msg("before full restore", "snapshot.before_full_restore"), "before-cue-shift": Msg("before cue shift", "snapshot.before_cue_shift"),
           "before-date-added-fix": Msg("before date added fix", "snapshot.before_date_added_fix"), "before-remove-tracks": Msg("before remove tracks", "snapshot.before_remove_tracks"),
           "before-pull-back": Msg("before pull back", "snapshot.before_pull_back"), "before-serato-import": Msg("before serato import", "snapshot.before_serato_import"),
           "before-grid-upgrade": Msg("before grid upgrade", "snapshot.before_grid_upgrade")}


def list_snapshots():
    out = []
    for f in sorted(_dir().glob("*.db"), reverse=True):
        stamp, _, reason = f.stem.partition("-")[2].partition("-") if False else (f.stem[:15], "", f.stem[16:])
        try:
            c = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
            n = c.execute("select count(*) from tracks").fetchone()[0]
            p = c.execute("select count(*) from playlists").fetchone()[0]
            c.close()
        except Exception:
            n = p = None
        rm = REASONS.get(reason)           # `reason` stays the raw file-name token as before; reason_code/reason_params let the window word it
        out.append(dict(name=f.name, reason=reason, **({"reason_code": rm.code, "reason_params": dict(rm.params)} if rm is not None else {}), when=time.strftime("%Y-%m-%d %H:%M:%S", time.strptime(stamp, "%Y%m%d-%H%M%S")),
                        tracks=n, playlists=p, size=f.stat().st_size))
    return out


def restore(name):
    """Replace the live library with a snapshot. A safety snapshot of the current state is taken first."""
    f = _dir() / pathlib.Path(name).name
    if not f.exists():
        raise FileNotFoundError(name)
    before = snapshot("before-restore")
    src = sqlite3.connect(str(f))
    dst = sqlite3.connect(str(db.HOME / "library.db"))
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    return dict(restored=name, safety_snapshot=before)


# ------------------------------------------------------------------ complete backup + restore (1.1.0)
# One .zip holds everything SpinList knows about your music, but not the music itself:
#   library.db   tracks + metadata, playlists and folders, cues and loops, tags, ratings, play history, settings
#   anlz/        analysis: beat grids, waveforms (incl. CDJ 3-Band), cue data, one folder per song
#   artcache/    cover thumbnails made for the stick;  covers/  pictures set as artwork in SpinList (artwork.py)
#   ui.json      the app's own preferences (look, waveform colours, columns...) sent by the window
# Restore puts back everything or only chosen parts. Before anything is replaced, the library is snapshotted (Library
# snapshots) and every analysis/artwork folder that a restore overwrites is moved aside to <library>/restore-safety.
import json as _json
import shutil as _shutil
import tempfile as _tempfile
import zipfile as _zip

FORMAT = "spinlist-backup"
PARTS = ("library", "analysis", "artwork", "settings")
LIB_TABLES = ("tracks", "cues", "playlists", "playlist_tracks", "tags", "plays", "usb_manifest", "usb_profiles", "audit_log")
SETTINGS_KEY = "full_backup_dir"


def default_dir(con=None):
    d = None
    if con is not None:
        try:
            d = db.get_setting(con, SETTINGS_KEY, None)
        except Exception:
            d = None
    return pathlib.Path(d or "~/Music/SpinList Backups").expanduser()


def _tree_files(root):
    root = pathlib.Path(root)
    if not root.is_dir():
        return
    for dp, dn, fn in os.walk(root):
        dn[:] = sorted(d for d in dn if not d.startswith("."))
        for f in sorted(fn):
            if f.startswith(".") or f.endswith(".tmp"):
                continue
            yield pathlib.Path(dp) / f


def full_backup(con, dest_dir=None, ui_prefs=None, version="", progress=None):
    """Write one archive with the library, analysis, artwork and settings. Returns {path, size, counts}."""
    progress = progress or (lambda *a: None)
    dest = pathlib.Path(dest_dir).expanduser() if dest_dir else default_dir(con)
    dest.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H.%M.%S")
    out = dest / f"SpinList Backup {stamp}.zip"
    n = 1
    while out.exists():
        n += 1
        out = dest / f"SpinList Backup {stamp} ({n}).zip"
    tmp = out.with_name("." + out.name + ".part")
    work = pathlib.Path(_tempfile.mkdtemp(prefix="spinlist_backup_"))
    try:
        progress(0, 1, Msg("Saving the library", "backup.saving_library"))
        snap = work / "library.db"
        src = sqlite3.connect(str(db.HOME / "library.db"))
        dst = sqlite3.connect(str(snap))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        c = sqlite3.connect(str(snap))
        counts = {t: c.execute(f"select count(*) from {t}").fetchone()[0] for t in ("tracks", "playlists", "cues", "tags", "settings")}
        counts["folders"] = c.execute("select count(*) from playlists where is_folder=1").fetchone()[0]
        c.close()
        anlz_files = list(_tree_files(db.HOME / "anlz"))
        art_files = [("artcache", f) for f in _tree_files(db.HOME / "artcache")] + [("covers", f) for f in _tree_files(db.HOME / "covers")]
        counts.update(analysis_files=len(anlz_files), analysis_songs=len({f.parent for f in anlz_files}), artwork_files=len(art_files))
        manifest = dict(format=FORMAT, v=1, made=time.strftime("%Y-%m-%d %H:%M:%S"), app_version=version, home=str(db.HOME),
                        parts=list(PARTS), counts=counts, ui_prefs=bool(ui_prefs))
        total = len(anlz_files) + len(art_files) + 2
        with _zip.ZipFile(tmp, "w", _zip.ZIP_DEFLATED, allowZip64=True, compresslevel=1) as z:
            z.writestr("manifest.json", _json.dumps(manifest, indent=1))
            z.write(snap, "library.db", compress_type=_zip.ZIP_DEFLATED)
            z.writestr("ui.json", _json.dumps(ui_prefs or {}))
            done = 2
            for f in anlz_files:
                z.write(f, "anlz/" + f.relative_to(db.HOME / "anlz").as_posix())
                done += 1
                if done % 200 == 0:
                    progress(done, total, Msg("Saving analysis and waveforms", "backup.saving_analysis"))
            for top, f in art_files:
                z.write(f, f"{top}/" + f.relative_to(db.HOME / top).as_posix(), compress_type=_zip.ZIP_STORED)
                done += 1
                if done % 200 == 0:
                    progress(done, total, Msg("Saving artwork", "backup.saving_artwork"))
        progress(total, total, Msg("Checking the backup", "backup.checking"))
        with _zip.ZipFile(tmp) as z:                             # read every entry back (CRC) before calling it a backup
            bad = z.testzip()
            if bad:
                raise OSError(Msg(f"the backup didn't read back ({bad}); nothing was saved", "backup.err.read_back", name=str(bad)))
            if len(z.namelist()) != len(anlz_files) + len(art_files) + 3:
                raise OSError(Msg("the backup is missing files; nothing was saved", "backup.err.missing_files"))
        os.replace(tmp, out)
    finally:
        _shutil.rmtree(work, ignore_errors=True)
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
    return dict(path=str(out), size=out.stat().st_size, counts=counts, made=manifest["made"])


def list_full_backups(con=None, folder=None):
    d = pathlib.Path(folder).expanduser() if folder else default_dir(con)
    out = []
    if d.is_dir():
        for f in sorted(d.glob("*.zip"), key=lambda f: f.stat().st_mtime, reverse=True):
            try:
                out.append(inspect(f))
            except Exception:
                continue
    return dict(folder=str(d), backups=out)


def inspect(path):
    """The manifest of a backup archive (what it holds), after checking it is one."""
    path = pathlib.Path(path).expanduser()
    with _zip.ZipFile(path) as z:
        try:
            m = _json.loads(z.read("manifest.json"))
        except KeyError:
            raise ValueError(Msg("That file isn't a SpinList backup.", "backup.err.not_backup"))
        if m.get("format") != FORMAT:
            raise ValueError(Msg("That file isn't a SpinList backup.", "backup.err.not_backup"))
        names = z.namelist()
    m["has"] = dict(library="library.db" in names, analysis=any(n.startswith("anlz/") for n in names),
                    artwork=any(n.startswith(("artcache/", "covers/")) for n in names), settings="library.db" in names)
    m.update(path=str(path), name=path.name, size=path.stat().st_size)
    return m


def _safe_member(name, prefix):
    p = pathlib.PurePosixPath(name)
    return name.startswith(prefix) and not p.is_absolute() and ".." not in p.parts and len(p.parts) >= 2


def _restore_tree(z, prefix, live, safety, progress, label):
    """Put the archive's folders under `prefix` back into `live`. A folder that already exists is moved to `safety` first;
    folders the archive doesn't have are kept."""
    members = [i for i in z.infolist() if not i.is_dir() and _safe_member(i.filename, prefix)]
    tops = sorted({pathlib.PurePosixPath(i.filename).parts[1] for i in members})
    stage = live.parent / f".{live.name}.restoring"
    _shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    try:
        for k, i in enumerate(members):
            rel = pathlib.PurePosixPath(i.filename).relative_to(prefix.rstrip("/"))
            f = stage.joinpath(*rel.parts)
            f.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as src, open(f, "wb") as dst:
                _shutil.copyfileobj(src, dst, 1 << 20)
            if k % 200 == 0:
                progress(k, len(members), label)
        live.mkdir(parents=True, exist_ok=True)
        moved = 0
        for top in tops:
            cur, new = live / top, stage / top
            if cur.exists():
                safety.mkdir(parents=True, exist_ok=True)
                _shutil.move(str(cur), str(safety / top))
                moved += 1
            os.replace(new, cur) if new.is_dir() else _shutil.move(str(new), str(cur))
        return dict(files=len(members), entries=len(tops), replaced=moved)
    finally:
        _shutil.rmtree(stage, ignore_errors=True)


def full_restore(con, path, parts=None, progress=None):
    """Restore `parts` (any of PARTS; None = everything) from a backup archive. Returns what was restored, with a receipt."""
    from . import audit
    progress = progress or (lambda *a: None)
    parts = [p for p in (parts or PARTS) if p in PARTS]
    if not parts:
        raise ValueError(Msg("Choose what to restore.", "backup.err.choose_restore"))
    m = inspect(path)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safety = db.HOME / "restore-safety" / stamp
    for old in sorted((db.HOME / "restore-safety").glob("*"))[:-2] if (db.HOME / "restore-safety").is_dir() else []:
        _shutil.rmtree(old, ignore_errors=True)         # keep the last two restores' safety copies
    out = dict(parts=parts, backup=m["name"], made=m.get("made"))
    out["snapshot"] = snapshot("before-full-restore")
    work = pathlib.Path(_tempfile.mkdtemp(prefix="spinlist_restore_"))
    checks = []
    try:
        with _zip.ZipFile(path) as z:
            if "library" in parts or "settings" in parts:
                progress(0, 1, Msg("Reading the backed-up library", "backup.reading_library"))
                with z.open("library.db") as src, open(work / "library.db", "wb") as dst:
                    _shutil.copyfileobj(src, dst, 1 << 20)
                chk = sqlite3.connect(str(work / "library.db"))
                ok = chk.execute("pragma integrity_check").fetchone()[0] == "ok"
                chk.close()
                if not ok:
                    raise ValueError(Msg("The library inside this backup is damaged; nothing was restored.", "backup.err.damaged"))
                con.commit()
                con.execute("pragma foreign_keys=off")
                con.execute("attach database ? as bak", (str(work / "library.db"),))
                try:
                    tables = (LIB_TABLES if "library" in parts else ()) + (("settings",) if "settings" in parts else ())
                    with con:
                        for t in tables:
                            have = [r[1] for r in con.execute(f"pragma main.table_info({t})")]
                            got = [r[1] for r in con.execute(f"pragma bak.table_info({t})")]
                            cols = [c for c in have if c in got]
                            if not cols:
                                continue
                            con.execute(f"delete from main.{t}")
                            cl = ",".join(cols)
                            con.execute(f"insert into main.{t}({cl}) select {cl} from bak.{t}")
                        if "library" in parts and m.get("home") and m["home"] != str(db.HOME):
                            old, new = m["home"].rstrip("/") + "/", str(db.HOME).rstrip("/") + "/"
                            con.execute("update tracks set anlz = ? || substr(anlz, ?) where anlz like ? || '%'", (new, len(old) + 1, old))
                    n_bak = con.execute("select count(*) from bak.tracks").fetchone()[0]
                finally:
                    con.execute("detach database bak")
                    con.execute("pragma foreign_keys=on")
                if "library" in parts:
                    n = con.execute("select count(*) from tracks").fetchone()[0]
                    out["tracks"] = n
                    out["playlists"] = con.execute("select count(*) from playlists").fetchone()[0]
                    checks.append(audit._c(Msg("Library restored", "backup.chk.library"), n == n_bak,
                                           Msg(f"{n:,} tracks, {out['playlists']:,} playlists and folders, with their cues and tags.", "backup.chk.library.detail", n=n, n2=out["playlists"])))
                    fk = con.execute("pragma foreign_key_check").fetchall()
                    checks.append(audit._c(Msg("Nothing points at a missing track or playlist", "backup.chk.refs"), not fk,
                                           Msg(f"{len(fk):,} loose rows", "backup.chk.refs.bad", n=len(fk)) if fk else Msg("Every cue, tag and playlist entry has its track.", "backup.chk.refs.ok")))
                if "settings" in parts:
                    try:
                        out["ui_prefs"] = _json.loads(z.read("ui.json"))
                    except KeyError:
                        out["ui_prefs"] = {}
                    checks.append(audit._c(Msg("Settings restored", "backup.chk.settings"), True, Msg("Player menu, DJ name, export options and the app's own preferences.", "backup.chk.settings.detail")))
            if "analysis" in parts:
                r = _restore_tree(z, "anlz/", db.HOME / "anlz", safety / "anlz", progress, Msg("Restoring analysis and waveforms", "backup.restoring_analysis"))
                out["analysis"] = r
                checks.append(audit._c(Msg("Analysis and waveforms restored", "backup.chk.analysis"), True, Msg(f"{r['entries']:,} songs' analysis ({r['files']:,} files).", "backup.chk.analysis.detail", n=r["entries"], n2=r["files"])))
            if "artwork" in parts:
                r = _restore_tree(z, "artcache/", db.HOME / "artcache", safety / "artcache", progress, Msg("Restoring artwork", "backup.restoring_artwork"))
                r2 = _restore_tree(z, "covers/", db.HOME / "covers", safety / "covers", progress, Msg("Restoring artwork", "backup.restoring_artwork"))
                out["artwork"] = dict(files=r["files"] + r2["files"], entries=r["entries"], own=r2["entries"])
                checks.append(audit._c(Msg("Artwork restored", "backup.chk.artwork"), True, Msg(f"{r['entries']:,} cover thumbnails, {r2['entries']:,} pictures you set yourself.", "backup.chk.artwork.detail", n=r["entries"], n2=r2["entries"])))
    finally:
        _shutil.rmtree(work, ignore_errors=True)
    missing_anlz = sum(1 for (a,) in con.execute("select anlz from tracks where anlz is not null and anlz<>''") if not os.path.isdir(a))
    checks.append(audit._c(Msg("Every song's analysis folder is there", "backup.chk.anlz_folders"), missing_anlz == 0,
                           Msg(f"{missing_anlz:,} song(s) point at analysis that isn't on this Mac: analyze them again.", "backup.chk.anlz_folders.bad", n=missing_anlz) if missing_anlz
                           else Msg("All present.", "backup.chk.anlz_folders.ok")))
    checks.append(audit._c(Msg("Undo is ready", "audit.undo_ready"), True,
                           Msg(f"The library before this restore is in Library snapshots ({out['snapshot']}); replaced analysis/artwork folders are in {safety}.",
                               "backup.chk.undo_ready.safety", snapshot=str(out["snapshot"]), path=str(safety)) if safety.exists()
                           else Msg(f"The library before this restore is in Library snapshots ({out['snapshot']}).", "backup.chk.undo_ready", snapshot=str(out["snapshot"]))))
    out["safety"] = str(safety) if safety.exists() else None
    out["missing_analysis"] = missing_anlz
    out["receipt"] = audit._finish(con, "full-restore", Msg("Restore from backup", "backup.restore_title"), checks, dict(parts=parts, backup=m["name"]))
    return out
