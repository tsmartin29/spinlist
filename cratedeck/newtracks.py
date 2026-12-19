"""One-click workflows: empty-file cleanup, 'what's new for this stick', energy-based playlist recommendations."""
import datetime
import os
import pathlib
import shutil
import time

from . import analyze, db, exporter, smart
from .importer import AUDIO_EXT
from .msgs import Msg
from .pdb import Pdb, T_PLTREE


# ------------------------------------------------------------------ empty files
def _roots(con):
    roots = set()
    for (p,) in con.execute("select path from tracks where missing=0"):
        parts = pathlib.Path(p).parts
        if len(parts) > 4 and parts[1] == "Volumes":
            roots.add(str(pathlib.Path(*parts[:4])))       # /Volumes/USB/DJ MASTER
    return sorted(roots)


def find_empty(con):
    out = {}
    for r in con.execute("select id,path,title from tracks where trashed=0"):
        try:
            if os.path.exists(r["path"]) and os.path.getsize(r["path"]) == 0:
                out[r["path"]] = dict(path=r["path"], track_id=r["id"], title=r["title"])
        except OSError:
            pass
    for root in _roots(con):
        for dp, dn, fn in os.walk(root):
            dn[:] = [d for d in dn if not d.startswith(".")]
            for f in fn:
                if f.startswith(".") or pathlib.Path(f).suffix.lower() not in AUDIO_EXT:
                    continue
                p = os.path.join(dp, f)
                try:
                    if os.path.getsize(p) == 0 and p not in out:
                        out[p] = dict(path=p, track_id=None, title=f)
                except OSError:
                    pass
    return list(out.values())


def move_to_trash(path):
    """Move to the macOS Trash (per-volume .Trashes for external drives) so nothing is ever permanently lost."""
    p = pathlib.Path(path)
    uid = os.getuid()
    if p.parts[:2] == ("/", "Volumes"):
        trash = pathlib.Path(*p.parts[:3]) / ".Trashes" / str(uid)
    else:
        trash = pathlib.Path("~/.Trash").expanduser()
    trash.mkdir(parents=True, exist_ok=True)
    dst = trash / p.name
    n = 1
    while dst.exists():
        n += 1
        dst = trash / f"{p.stem} {n}{p.suffix}"
    shutil.move(str(p), str(dst))
    return str(dst)


def trash_empty(con, paths=None):
    items = find_empty(con)
    if paths is not None:
        want = set(paths)
        items = [i for i in items if i["path"] in want]
    done, moved = 0, []
    before = con.execute("select count(*) from tracks").fetchone()[0]
    for it in items:
        try:
            if os.path.exists(it["path"]) and os.path.getsize(it["path"]) == 0:     # re-check right before acting
                dst = move_to_trash(it["path"])
                moved.append((it["path"], dst))
                done += 1
            con.execute("delete from tracks where path=?", (it["path"],))
        except OSError:
            pass
    con.commit()
    from . import audit
    return dict(trashed=done, receipt=audit.verify_trash(con, moved, before))


# ------------------------------------------------------------------ what is already on a stick
def stick_state(con, target):
    target = pathlib.Path(target)
    f = target / "PIONEER/rekordbox/export.pdb"
    res = dict(matched={}, unmatched=[], playlists=[], stick_tracks=0, id2lib={})
    exporter.check_database(target)          # gone after an interrupted export: never read that as an empty stick
    if not f.exists():
        return res
    p = Pdb(str(f))
    idx, by_size = {}, {}
    for r in con.execute("select id,path,size,title,duration from tracks where missing=0 and trashed=0"):
        d = dict(r)
        idx.setdefault((pathlib.Path(r["path"]).name.lower(), r["size"]), []).append(d)
        by_size.setdefault(r["size"], []).append(d)
    try:                                       # songs written as WAV by Max Compatibility (compat.py) match their library original
        from . import compat
        bypath = {d["path"]: d for ds in by_size.values() for d in ds}
        for k, src in compat.aliases().items():
            if src in bypath:
                idx.setdefault(k, []).append(bypath[src])
    except Exception:
        pass
    st = p.tracks()
    res["stick_tracks"] = len(st)
    id2lib = res["id2lib"]
    for t in st:
        cands = idx.get((t["filename"].lower(), t["file_size"]), [])
        if not cands:
            # Rekordbox truncates long filenames on export; fall back to identical byte size + similar title/length
            tl = (t["title"] or "").lower()
            cands = [c for c in by_size.get(t["file_size"], [])
                     if abs((c["duration"] or 0) - t["duration"]) <= 2 and (tl[:12] in (c["title"] or "").lower() or (c["title"] or "").lower()[:12] in tl)]
        if not cands and t["filename"].lower().endswith(".wav"):
            # a Max Compatibility WAV whose cache entry is gone: same name stem as a non-WAV library song, same length
            stem = t["filename"][:-4].lower()
            tl = (t["title"] or "").lower()[:12]
            cands = [c for ds in by_size.values() for c in ds
                     if pathlib.Path(c["path"]).stem.lower() == stem and abs((c["duration"] or 0) - t["duration"]) <= 2
                     and tl == (c["title"] or "").lower()[:12]]
        if not cands:
            res["unmatched"].append(dict(title=t["title"], path=t["file_path"]))
            continue
        cands.sort(key=lambda c: (not c["path"].startswith(str(target)), c["id"]))
        lib = cands[0]["id"]
        res["matched"].setdefault(lib, dict(dev_path=t["file_path"], anlz=t["analyze_path"]))
        id2lib[t["id"]] = lib
    ents = {}
    for e in p.entries():
        ents.setdefault(e["playlist_id"], []).append(e)
    for n in p.playlists():
        if n["is_folder"]:
            continue
        ids = [id2lib[e["track_id"]] for e in sorted(ents.get(n["id"], []), key=lambda e: e["entry"]) if e["track_id"] in id2lib]
        res["playlists"].append(dict(name=n["name"], ids=ids))
    return res


def adopt_unmatched(con, target):
    """Tracks that exist only on the stick get imported into the library (tags, cues, Rekordbox analysis) so an export
    never orphans them."""
    from . import anlz as _anlz, importer, keys
    target = pathlib.Path(target)
    f = target / "PIONEER/rekordbox/export.pdb"
    exporter.check_database(target)
    if not f.exists():
        return 0
    st = stick_state(con, target)
    if not st["unmatched"]:
        return 0
    p = Pdb(str(f))
    artists = {a["id"]: a["name"] for a in p.named(2, "artist")}
    keyn = {k["id"]: k["name"] for k in p.named(5, "key")}
    genres = {g["id"]: g["name"] for g in p.named(1, "genre")}
    bypath = {t["file_path"]: t for t in p.tracks()}
    n = 0
    for u in st["unmatched"]:
        t = bypath.get(u["path"])
        fp = target / u["path"].lstrip("/")
        if not t or not fp.exists() or fp.stat().st_size == 0 or con.execute("select 1 from tracks where path=?", (str(fp),)).fetchone():
            continue
        try:
            tags = importer.read_tags(fp)
        except Exception:
            continue
        from . import dates
        if dates.norm(t.get("date_added")):                     # the stick's own Date Added (rekordbox's or SpinList's export of it)
            tags.update(date_added=dates.norm(t["date_added"]), date_added_source="rekordbox")
        tags.update(title=t["title"] or tags["title"], artist=artists.get(t["artist_id"], tags["artist"]),
                    genre=genres.get(t["genre_id"], tags["genre"]), bpm=t["tempo"] / 100.0 or tags["bpm"],
                    key=keys.to_camelot(keyn.get(t["key_id"])) or tags["key"], duration=float(t["duration"]) or tags["duration"])
        cols = ",".join(tags)
        cur = con.execute(f"insert into tracks(path,{cols},created,updated,analyzed) values(?,{','.join('?' * len(tags))},?,?,1)",
                          (str(fp), *tags.values(), time.time(), time.time()))
        tid = cur.lastrowid
        src = target / t["analyze_path"].lstrip("/")
        if src.exists():
            dst = db.HOME / "anlz" / str(tid)
            dst.mkdir(parents=True, exist_ok=True)
            for ext in ("DAT", "EXT", "2EX"):
                sf = src.with_suffix("." + ext)
                if sf.exists():
                    shutil.copy2(sf, dst / f"ANLZ0000.{ext}")
            con.execute("update tracks set anlz=? where id=?", (str(dst), tid))
            e = src.with_suffix(".EXT")
            if e.exists():
                for q in _anlz.parse_cues_ext(e.read_bytes()):
                    kind = "loop" if q["type"] == 2 else ("hot" if q["list"] == "hot" else "memory")
                    con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)",
                                (tid, kind, q["hot_cue"], q["time"], q["loop_time"] if q["loop_time"] is not None else -1,
                                 (q["rgb"][0] << 16 | q["rgb"][1] << 8 | q["rgb"][2]) if any(q["rgb"]) else -1, q["comment"] or ""))
        n += 1
        con.flush()                                   # copying analysis files takes time: do not hold the write lock (db.py)
    con.commit()
    return n


def new_tracks(con, target, since_days=None):
    """Tracks worth adding to this stick. Excludes: anything already there (by file), the same song already there
    under another file, unreadable/empty files, and near-duplicate copies within the new set (best copy kept)."""
    import re
    st = stick_state(con, target)
    on = set(st["matched"])
    norm = lambda s: re.sub(r"[^a-z0-9]+", "", (s or "").lower())
    cutoff = (datetime.date.today() - datetime.timedelta(days=since_days)).isoformat() if since_days else None
    have = set()
    if on:
        for r in con.execute(f"select artist,title from tracks where id in {db.IN_LIST}", (db.as_list(on),)):
            have.add((norm(r["artist"]), norm(r["title"])))
    skipped = dict(same_song_on_stick=0, unreadable=0, duplicate_in_new=0)
    cands = []
    for r in con.execute("select id,artist,title,path,date_added,analyzed,bpm,bitrate,file_type from tracks where missing=0 and trashed=0 and size>0"):
        if r["id"] in on:
            continue
        if cutoff and (r["date_added"] or "") < cutoff:
            continue
        try:
            if os.path.getsize(r["path"]) == 0:            # verify against the disk right now, not the last import
                skipped["unreadable"] += 1
                continue
        except OSError:
            skipped["unreadable"] += 1
            continue
        key = (norm(r["artist"]), norm(r["title"]))
        if key in have and key != ("", ""):
            skipped["same_song_on_stick"] += 1
            continue
        cands.append((key, dict(r)))
    best = {}
    for key, r in cands:
        if key == ("", ""):
            best[("", r["id"])] = r
            continue
        cur = best.get(key)
        score = lambda x: (x["analyzed"] or 0) * 2000 + (1000 if x["file_type"] in (5, 11, 12) else 0) + (x["bitrate"] or 0) / 10
        if cur is None or score(r) > score(cur):
            if cur is not None:
                skipped["duplicate_in_new"] += 1
            best[key] = r
        else:
            skipped["duplicate_in_new"] += 1
    st["skipped"] = skipped
    return [r["id"] for r in best.values()], st


# ------------------------------------------------------------------ playlist recommendations by energy
TIERS = [("Warm-up", 1, 3), ("Groove", 4, 5), ("Build", 6, 7), ("Peak", 8, 10)]


def recommend(con, ids, min_size=8, target_size=80):
    """Propose playlists from track ids: energy tier, then equal-sized tempo bands (so each playlist has a distinct
    tempo window), each ordered for smooth mixing. Aims for a handful of playlists per tier, not dozens."""
    if not ids:
        return []
    rows = [dict(r) for r in con.execute(f"select * from tracks where id in {db.IN_LIST}", (db.as_list(ids),))]
    rows = [r for r in rows if r["bpm"]]
    out, used = [], set()
    for tier, lo, hi in TIERS:
        pool = sorted([r for r in rows if lo <= (r["energy"] or 5) <= hi], key=lambda r: r["bpm"])
        if len(pool) < min_size:
            continue
        k = max(1, round(len(pool) / target_size))
        size = len(pool) / k
        bands = [pool[int(i * size):int((i + 1) * size)] for i in range(k)]
        # bands that land on the same tempo window are re-split by musical key so every playlist is distinct
        groups = {}
        for band in bands:
            if band:
                groups.setdefault((round(min(r["bpm"] for r in band)), round(max(r["bpm"] for r in band))), []).extend(band)
        keyn = lambda r: (int(r["key"][:-1]) * 2 + (r["key"][-1] == "B")) if r.get("key") else 99
        for (lo_b, hi_b), members in sorted(groups.items()):
            parts = [members]
            if len(members) > target_size * 1.4:
                m = round(len(members) / target_size)
                members = sorted(members, key=keyn)
                sz = len(members) / m
                parts = [members[int(i * sz):int((i + 1) * sz)] for i in range(m)]
            for part in parts:
                if len(part) < min_size:
                    continue
                genres = {}
                for r in part:
                    genres[r["genre"] or ""] = genres.get(r["genre"] or "", 0) + 1
                g, gn = max(genres.items(), key=lambda kv: kv[1])
                name = f"{tier} · {lo_b}" + (f"–{hi_b}" if hi_b != lo_b else "") + " BPM"
                if len(parts) > 1:
                    ks = sorted({r["key"] for r in part if r.get("key")}, key=lambda k: (int(k[:-1]), k[-1]))
                    name += f" · keys {ks[0]}–{ks[-1]}" if ks else ""
                elif g and gn / len(part) >= 0.6:
                    name += f" · {g}"
                order = smart.sequence(con, [r["id"] for r in part], curve="rise" if tier in ("Warm-up", "Build") else "flat")
                used.update(order)
                out.append(dict(name=name, tier=tier, ids=order, count=len(order),
                                energy=round(sum(r["energy"] or 5 for r in part) / len(part), 1), bpm=[lo_b, hi_b],
                                minutes=round(sum(r["duration"] for r in part) / 60)))
    leftovers = [r["id"] for r in rows if r["id"] not in used]
    if len(leftovers) >= min_size:
        out.append(dict(name="Odds & ends", tier="Misc", ids=smart.sequence(con, leftovers[:120]), count=min(len(leftovers), 120),
                        energy=0, bpm=[0, 0], minutes=0))
    out.sort(key=lambda p: (["Warm-up", "Groove", "Build", "Peak", "Misc"].index(p["tier"]), p["bpm"][0]))
    return out


def create_playlists(con, specs, folder=None):
    folder = folder or f"Auto · {datetime.date.today().isoformat()}"
    row = con.execute("select id from playlists where name=? and is_folder=1", (folder,)).fetchone()
    fid = row["id"] if row else con.execute(
        "insert into playlists(parent_id,name,is_folder,seq) values(0,?,1,(select coalesce(max(seq),0)+1 from playlists))", (folder,)).lastrowid
    made = []
    for sp in specs:
        pid = con.execute("insert into playlists(parent_id,name,is_folder,seq) values(?,?,0,(select coalesce(max(seq),0)+1 from playlists))",
                          (fid, sp["name"])).lastrowid
        for i, t in enumerate(dict.fromkeys(sp["ids"])):
            con.execute("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", (pid, t, i))
        made.append(pid)
    con.commit()
    return made, fid


def smart_export(con, target, specs, since_days=None, mode="inplace", progress=None, device_name=None, copy_audio=True, colorway=None, drop_3band=False):
    """One click: analyze what's new, rank energy, create recommended playlists, export stick contents + new tracks."""
    import json
    prog = progress or (lambda *a: None)
    adopted = adopt_unmatched(con, target)
    new_ids, st = new_tracks(con, target, since_days)
    chosen = list(dict.fromkeys(i for sp in specs for i in sp["ids"]))
    chosen = [i for i in chosen if i in set(new_ids)] if specs else new_ids
    # 1. analysis for new tracks that have none
    need = [r[0] for r in con.execute(f"select id from tracks where id in {db.IN_LIST} and (anlz is null or anlz='')", (db.as_list(chosen),))] if chosen else []
    for k, tid in enumerate(need):
        prog(k, len(need), Msg("Analyzing new tracks", "export.analyzing_new"))
        try:
            analyze.analyze_and_store(con, tid, db.HOME)
        except Exception:
            pass
    if need:
        smart.rank_energy(con)
    # 2. playlists: recommended ones + the stick's existing ones (matched by name to the library)
    made, folder = create_playlists(con, specs) if specs else ([], None)
    keep_pls = []
    for sp in st["playlists"]:
        row = con.execute("select id from playlists where name=? and is_folder=0 and parent_id!=? order by id limit 1", (sp["name"], folder or -1)).fetchone()
        if row:
            keep_pls.append(row["id"])
        elif sp["ids"]:
            pid = con.execute("insert into playlists(parent_id,name,is_folder,seq) values(0,?,0,(select coalesce(max(seq),0)+1 from playlists))", (sp["name"],)).lastrowid
            for i, t in enumerate(sp["ids"]):
                con.execute("insert or ignore into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", (pid, t, i))
            keep_pls.append(pid)
    con.commit()
    playlist_ids = list(dict.fromkeys(keep_pls + made + ([folder] if folder else [])))
    track_ids = list(dict.fromkeys(list(st["matched"]) + chosen))
    keep_paths = {i: v["dev_path"] for i, v in st["matched"].items()}
    keep_anlz = {i: v["anlz"] for i, v in st["matched"].items() if v.get("anlz")}
    res = exporter.export(con, target, track_ids=track_ids, playlist_ids=playlist_ids, mode=mode, progress=prog,
                          device_name=device_name, keep_paths=keep_paths, keep_anlz=keep_anlz, copy_audio=copy_audio, colorway=colorway, drop_3band=drop_3band)
    res["verify"] = __import__("cratedeck.usb", fromlist=["usb"]).verify_export(con, target, deep=False) if copy_audio else None
    res.update(adopted=adopted, new_tracks=len(chosen), kept=len(st["matched"]), unmatched_on_stick=len(st["unmatched"]), playlists_created=len(made))
    return res
