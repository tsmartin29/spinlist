"""Stems from Your Library: split songs into stems that are ordinary library tracks, locked to their original.

  * A stem is a normal track ("Artist - Title (Vocals)") whose file lives in the stems folder (default ~/Music/SpinList Stems,
    changeable and remembered): <stems folder>/<Artist - Title>/<Artist - Title (Vocals)>.wav (or .aif).
  * It inherits the original's BPM, beat grid (incl. tempo changes: the original's PQTZ / PQT2 chunks are copied byte for byte),
    key, hot cues, memory cues and loops, energy, genre, rating and cover, so on a CDJ it stays locked to the original. Its
    waveforms are its own (made from the stem's audio).
  * The table `stems` links a stem to its original (both ways). The link stays when either is deleted, so Undo brings it back.
  * Splitting the same song again replaces that song's stems of the same kind (same track, new audio).
"""
import os
import pathlib
import re
import shutil
import subprocess
import time

from . import analyze, anlz, compat, db, splitter
from .msgs import Msg

SETTING_DIR = "stems_dir"
DEFAULT_DIR = "~/Music/SpinList Stems"
FORMATS = {"wav": (".wav", 11), "aiff": (".aif", 12)}
WAVE_TAGS = {b"PWAV", b"PWV2", b"PWV3", b"PWV4", b"PWV5", b"PWV6", b"PWV7"}
ORDER = {k: i for i, k in enumerate(splitter.KINDS)}
BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def ensure(con):
    con.execute("create table if not exists stems(track_id integer primary key, parent_id integer not null, kind text not null, "
                "backend text, created real)")
    con.execute("create index if not exists stems_parent on stems(parent_id)")


def stems_dir(con):
    return pathlib.Path(db.get_setting(con, SETTING_DIR, None) or DEFAULT_DIR).expanduser()


def set_stems_dir(con, path):
    p = pathlib.Path(str(path)).expanduser()
    if not p.is_absolute():
        raise ValueError(Msg("Choose a full folder path for your stems.", "stems.err.full_path"))
    used = known_dirs(con)
    db.set_setting(con, SETTING_DIR, str(p))
    db.set_setting(con, "stems_dirs_used", list(dict.fromkeys(used + [str(p)])))
    return str(p)


def known_dirs(con):
    """Every stems folder SpinList has written to (the current one first): only files inside these are ever moved to the Trash."""
    return list(dict.fromkeys([str(stems_dir(con))] + list(db.get_setting(con, "stems_dirs_used", []) or [])))


def _name(t):
    s = f"{t['artist']} - {t['title']}" if t["artist"] else (t["title"] or pathlib.Path(t["path"]).stem)
    return (BAD.sub("_", s).strip(" .") or "Untitled")[:150]


def listing(con):
    """Every stem whose track exists: [{id, parent_id, kind, parent_title}] ordered by original, then kind."""
    ensure(con)
    rows = con.execute("select s.track_id, s.parent_id, s.kind, s.backend, p.title pt, p.artist pa from stems s join tracks t on t.id=s.track_id "
                       "left join tracks p on p.id=s.parent_id").fetchall()
    out = [dict(id=r[0], parent_id=r[1], kind=r[2], test=r[3] == "test", parent=(f"{r[5]} - {r[4]}" if r[5] else r[4]) or "(original deleted)") for r in rows]
    out.sort(key=lambda s: (s["parent"].lower(), s["parent_id"], ORDER.get(s["kind"], 9)))
    return out


def stem_ids(con):
    ensure(con)
    return {r[0] for r in con.execute("select track_id from stems")}


def export_groups(con, track_ids):
    """For the stick's "Stems" folder: [(original name, [stem track ids in kind order])] for the stems in this export."""
    ensure(con)
    ids = set(track_ids)
    by = {}
    for s in listing(con):
        if s["id"] in ids:
            by.setdefault((s["parent"], s["parent_id"]), []).append(s["id"])
    return [(name, tids) for (name, _), tids in sorted(by.items(), key=lambda kv: kv[0][0].lower())]


# ------------------------------------------------------------------ making the stem tracks
def _final_audio(src_float_wav, dst, fmt):
    """Float WAV -> 24-bit WAV (plain PCM header) or AIFF at dst, written whole then moved into place."""
    ext, _ = FORMATS[fmt]
    tmp = dst.with_name("." + dst.stem + ".part" + ext)
    if fmt == "wav":
        raw = dst.with_name("." + dst.stem + ".raw.wav")
        r = subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI24", str(src_float_wav), str(raw)], capture_output=True, text=True)
        if r.returncode != 0:
            raise splitter.SplitError(Msg(f"couldn't write the stem: {r.stderr.strip()[:120]}", "stems.err.write", detail=r.stderr.strip()[:120]))
        try:
            compat._canonical_wav(raw, tmp)
        finally:
            raw.unlink(missing_ok=True)
    else:
        r = subprocess.run(["/usr/bin/afconvert", "-f", "AIFF", "-d", "BEI24", str(src_float_wav), str(tmp)], capture_output=True, text=True)
        if r.returncode != 0:
            raise splitter.SplitError(Msg(f"couldn't write the stem: {r.stderr.strip()[:120]}", "stems.err.write", detail=r.stderr.strip()[:120]))
    os.replace(tmp, dst)


def _waveform_worker(path):
    try:
        res = analyze.analyze(str(path))
        return analyze.build_anlz(res, analyze.PLACEHOLDER), analyze.fine_bands(res).tobytes()
    except Exception:
        return {}, None                                      # the stem keeps the original's waveforms rather than fail


def stem_waveforms(paths):
    """Each stem's own analysis files ({ext: bytes}, BND bytes), made one at a time in ONE low-priority worker process."""
    import multiprocessing as mp
    with mp.get_context("spawn").Pool(1, initializer=analyze._low_priority) as pool:
        return pool.map(_waveform_worker, [str(p) for p in paths], chunksize=1)


def _make_anlz(parent_dir, own, bnd, out_dir):
    """The original's analysis (grid, tempo map, structure) with the stem's own waveforms spliced in."""
    out_dir = pathlib.Path(out_dir)
    tmp = out_dir.with_name(out_dir.name + ".building")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(parent_dir, tmp)
    for ext, data in own.items():
        f = tmp / f"ANLZ0000.{ext}"
        if not f.is_file():
            continue
        mine = {tag: raw for tag, raw in anlz.split(data)[1] if tag in WAVE_TAGS}
        header, chunks = anlz.split(f.read_bytes())
        f.write_bytes(anlz.build(header, [mine.get(tag, raw) if tag in WAVE_TAGS else raw for tag, raw in chunks]))
    if bnd is not None:
        (tmp / "ANLZ0000.BND").write_bytes(bnd)
    shutil.rmtree(out_dir, ignore_errors=True)
    os.replace(tmp, out_dir)


def _cover_of(con, parent):
    if parent["artwork"]:
        return parent["artwork"]
    try:
        from . import artwork, exporter
        raw = exporter.extract_artwork(parent["path"])
        return artwork.store(raw) if raw else None
    except Exception:
        return None


def _saving(kind):
    # LABELS is {"vocals": "Vocals", "drums": "Drums", "bass": "Bass", "other": "Melody", "instrumental": "Instrumental"}
    return {"vocals": Msg("Saving the vocals stem", "stems.saving.vocals"), "drums": Msg("Saving the drums stem", "stems.saving.drums"),
            "bass": Msg("Saving the bass stem", "stems.saving.bass"), "other": Msg("Saving the melody stem", "stems.saving.other"),
            "instrumental": Msg("Saving the instrumental stem", "stems.saving.instrumental")}[kind]


def add_stems(con, parent_id, files, fmt="wav", root=None, backend="test", progress=None, cancelled=None):
    """Turn split results ({kind: float WAV}) into stem tracks of `parent_id`. Returns their ids (existing stems are updated)."""
    ensure(con)
    progress = progress or (lambda *a: None)
    fmt = fmt if fmt in FORMATS else "wav"
    ext, ftype = FORMATS[fmt]
    parent = con.execute("select * from tracks where id=?", (parent_id,)).fetchone()
    if not parent:
        raise splitter.SplitError(Msg("the original song is no longer in the library", "stems.err.original_gone"))
    if not parent["anlz"] or not pathlib.Path(parent["anlz"]).is_dir():
        raise splitter.SplitError(Msg("the original song has no analysis yet", "stems.err.original_unanalyzed"))
    root = pathlib.Path(root) if root else stems_dir(con)
    folder = root / _name(parent)
    folder.mkdir(parents=True, exist_ok=True)
    cover = _cover_of(con, parent)
    cues = con.execute("select kind,num,start_ms,end_ms,color,comment from cues where track_id=?", (parent_id,)).fetchall()
    out = []
    todo = sorted(files.items(), key=lambda kv: ORDER.get(kv[0], 9))
    dsts = []
    for n, (kind, src) in enumerate(todo):
        progress(n, len(todo), _saving(kind))
        dst = folder / f"{_name(parent)} ({splitter.LABELS[kind]}){ext}"
        _final_audio(src, dst, fmt)
        dsts.append(dst)
    def stop_if_cancelled():
        if cancelled and cancelled():
            for d in dsts:                                   # nothing half-made is left behind
                if not con.execute("select 1 from tracks where path=?", (str(d),)).fetchone():
                    d.unlink(missing_ok=True)
            raise splitter.Stopped()
    stop_if_cancelled()
    progress(0, 1, Msg("Drawing the stems' waveforms", "stems.drawing_waves"))
    waves = stem_waveforms(dsts)
    stop_if_cancelled()
    for (kind, _), dst, (own, bnd) in zip(todo, dsts, waves):
        old = con.execute("select s.track_id from stems s join tracks t on t.id=s.track_id where s.parent_id=? and s.kind=?", (parent_id, kind)).fetchone()
        info = compat.wav_info(dst) if fmt == "wav" else (2, splitter.SR, 24, dst.stat().st_size)
        ch, rate, bits, size = info if info else (2, splitter.SR, 24, dst.stat().st_size)
        vals = dict(path=str(dst), title=f"{parent['title'] or _name(parent)} ({splitter.LABELS[kind]})", artist=parent["artist"],
                    remixer=parent["remixer"], composer=parent["composer"], album=parent["album"], album_artist=parent["album_artist"],
                    genre=parent["genre"], label=parent["label"], mix_name=parent["mix_name"], comment=f"Stem of {_name(parent)}",
                    year=parent["year"], bpm=parent["bpm"], key=parent["key"], key_user=parent["key_user"], duration=parent["duration"],
                    bitrate=rate * bits * ch // 1000, sample_rate=rate, bit_depth=bits, file_type=ftype, size=size,
                    mtime=dst.stat().st_mtime, rating=parent["rating"], color=parent["color"], energy=parent["energy"],
                    analyzed=1, analysis_ver=parent["analysis_ver"], feat=parent["feat"], artwork=cover, missing=0, trashed=0, updated=time.time())
        same = con.execute("select id from tracks where path=?", (str(dst),)).fetchone()   # e.g. the stems folder was added as music
        if old or same:
            tid = (old or same)[0]
            con.execute(f"update tracks set {','.join(f'{k}=?' for k in vals)} where id=?", (*vals.values(), tid))
        else:
            from . import dates
            vals.update(zip(("date_added", "date_added_source"), dates.for_new(dst)))
            vals.update(created=time.time())
            cur = con.execute(f"insert into tracks({','.join(vals)}) values({','.join('?' * len(vals))})", list(vals.values()))
            tid = cur.lastrowid
        d = db.HOME / "anlz" / str(tid)
        _make_anlz(parent["anlz"], own, bnd, d)
        con.execute("update tracks set anlz=? where id=?", (str(d), tid))
        con.execute("delete from cues where track_id=?", (tid,))
        con.executemany("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)", [(tid, *c) for c in cues])
        con.execute("insert into stems(track_id,parent_id,kind,backend,created) values(?,?,?,?,?) on conflict(track_id) do update set "
                    "parent_id=excluded.parent_id, kind=excluded.kind, backend=excluded.backend, created=excluded.created",
                    (tid, parent_id, kind, backend, time.time()))
        con.commit()
        out.append(tid)
    return out
