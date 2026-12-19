"""Purchased-but-missing finder: import a list of tracks you bought (Beatport or anywhere else) and compare it to the library.

The list can be a CSV (for example a Tune My Music export), a tab-separated file, or plain text with one
"Artist - Title (Mix)" per line. Nothing here talks to any store or needs an account.
"""
import csv
import io
import pathlib
import re
import time

from . import db

TITLE_KEYS = ("title", "track", "trackname", "tracktitle", "name", "song", "songname")
ARTIST_KEYS = ("artist", "artists", "artistname", "artistnames", "trackartist")
MIX_KEYS = ("mix", "mixname", "version")
EXTRA_KEYS = dict(isrc=("isrc",), album=("album", "albumname", "release", "releasename"), label=("label",),
                  bpm=("bpm", "tempo"), key=("key", "musickey"), date=("date", "purchased", "purchasedate", "added", "dateadded"))
ORIGINAL = {"", "original", "originalmix", "originalversion"}
FEAT_RE = re.compile(r"\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring)\s+[^\)\]]*[\)\]]", re.I)
TAIL_RE = re.compile(r"\s*[\(\[]([^\(\)\[\]]*)[\)\]]\s*$")


def _n(s):
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def split_mix(title):
    """'Name (Original Mix)' -> ('Name', 'Original Mix'). Featured-artist tags stay out of both parts."""
    t = FEAT_RE.sub("", title or "").strip()
    m = TAIL_RE.search(t)
    if m and re.search(r"mix|edit|remix|dub|version|vip|bootleg|instrumental|rework|extended|original", m.group(1), re.I):
        return t[:m.start()].strip(), m.group(1).strip()
    return t, ""


def _mixkey(mix):
    k = _n(mix)
    return "" if k in ORIGINAL else k


def artist_set(s):
    parts = re.split(r"\s*(?:,|&|;|/|\bx\b|\band\b|\bvs\.?\b|\bfeat\.?\b|\bft\.?\b|\bfeaturing\b|\bwith\b)\s*", s or "", flags=re.I)
    return {_n(p) for p in parts if _n(p)}


def _artists_agree(a, b):
    if not a or not b:
        return None          # unknown on one side
    if a & b:
        return True
    ja, jb = "".join(sorted(a)), "".join(sorted(b))
    return ja in jb or jb in ja


# ------------------------------------------------------------------ parsing
def _header_map(cols):
    norm = [_n(c) for c in cols]

    def find(keys):
        for k in keys:
            if k in norm:
                return norm.index(k)
        return None
    m = dict(title=find(TITLE_KEYS), artist=find(ARTIST_KEYS), mix=find(MIX_KEYS))
    for f, keys in EXTRA_KEYS.items():
        m[f] = find(keys)
    return m


def _row(title, artist="", mix="", **extra):
    title = (title or "").strip()
    if not title:
        return None
    base, tmix = split_mix(title)
    mix = (mix or tmix or "").strip()
    return dict(title=base or title, artist=(artist or "").strip(), mix=mix, **{k: (v or "").strip() for k, v in extra.items()})


def parse_list(text):
    """Returns (rows, format_name). Each row: title, artist, mix, isrc, album, label, bpm, key, date."""
    text = (text or "").lstrip("﻿").strip("\n")
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return [], "empty"
    first = lines[0]
    delim = "\t" if first.count("\t") >= 1 else ("," if first.count(",") >= 1 else ";" if first.count(";") >= 1 else None)
    if delim:
        try:
            cols = next(csv.reader([first], delimiter=delim))
            hm = _header_map(cols)
            if hm["title"] is not None:
                rows = []
                for rec in csv.reader(io.StringIO("\n".join(lines[1:])), delimiter=delim):
                    get = lambda i: rec[i] if i is not None and i < len(rec) else ""
                    r = _row(get(hm["title"]), get(hm["artist"]), get(hm["mix"]),
                             **{f: get(hm[f]) for f in EXTRA_KEYS})
                    if r:
                        rows.append(r)
                return rows, "csv"
        except csv.Error:
            pass
    rows = []
    for l in lines:
        l = re.sub(r"^\s*\d+[\.\)]\s+", "", l.strip())
        l = re.sub(r"\s*[\[\(]\s*\d{2,3}(?:\.\d+)?\s*bpm\s*[\]\)]\s*$", "", l, flags=re.I)
        bits = re.split(r"\s+[-–—]\s+", l, maxsplit=1)
        r = _row(bits[1], bits[0]) if len(bits) == 2 else _row(l)
        if r:
            rows.append(r)
    return rows, "text"


# ------------------------------------------------------------------ storage
def ensure_table(con):
    con.execute("""create table if not exists purchases(
        id integer primary key, artist text, title text, mix text, isrc text, album text, label text,
        bpm text, key text, date text, source text, added real, unique(artist, title, mix, isrc))""")


def import_text(con, text, source=""):
    ensure_table(con)
    rows, fmt = parse_list(text)
    new = 0
    for r in rows:
        cur = con.execute(
            "insert or ignore into purchases(artist,title,mix,isrc,album,label,bpm,key,date,source,added) values(?,?,?,?,?,?,?,?,?,?,?)",
            (r["artist"], r["title"], r["mix"], r.get("isrc", ""), r.get("album", ""), r.get("label", ""),
             r.get("bpm", ""), r.get("key", ""), r.get("date", ""), source, time.time()))
        new += cur.rowcount
    con.commit()
    return dict(format=fmt, read=len(rows), added=new, duplicates_in_list=len(rows) - new)


def clear(con):
    ensure_table(con)
    n = con.execute("delete from purchases").rowcount
    con.commit()
    return n


# ------------------------------------------------------------------ matching
def compare(con):
    """Every saved purchase with a status: owned | other_mix | file_missing | missing."""
    ensure_table(con)
    lib = []
    by_isrc, by_title = {}, {}
    for r in con.execute("select id,title,artist,mix_name,isrc,missing,path from tracks where coalesce(trashed,0)=0"):
        base, tmix = split_mix(r["title"])
        rec = dict(id=r["id"], artist=artist_set(r["artist"]), base=_n(base), mix=_mixkey(r["mix_name"] or tmix),
                   missing=bool(r["missing"]), title=r["title"], name=r["artist"])
        lib.append(rec)
        if r["isrc"]:
            by_isrc.setdefault(_n(r["isrc"]), []).append(rec)
        by_title.setdefault(rec["base"], []).append(rec)
    out = []
    for p in con.execute("select * from purchases order by artist collate nocase, title collate nocase"):
        p = dict(p)
        status, hit = "missing", None
        cands = by_isrc.get(_n(p["isrc"])) if p["isrc"] else None
        if cands:
            status, hit = "owned", cands[0]
        else:
            base, mk, ar = _n(p["title"]), _mixkey(p["mix"]), artist_set(p["artist"])
            same_mix, other_mix = [], []
            for c in by_title.get(base, []):
                agree = _artists_agree(ar, c["artist"])
                if agree is False:
                    continue
                (same_mix if c["mix"] == mk else other_mix).append((agree is None, c))
            if same_mix:
                status, hit = "owned", sorted(same_mix, key=lambda x: (x[1]["missing"], x[0]))[0][1]
            elif other_mix:
                status, hit = "other_mix", other_mix[0][1]
        if hit and hit["missing"] and status == "owned":
            status = "file_missing"
        p["status"] = status
        p["match"] = f'{hit["name"]} - {hit["title"]}' if hit else ""
        p["track_id"] = hit["id"] if hit else None
        out.append(p)
    counts = {k: sum(1 for p in out if p["status"] == k) for k in ("owned", "other_mix", "file_missing", "missing")}
    return dict(items=out, counts=counts, total=len(out))


def label(p):
    return f'{p["artist"]} - {p["title"]}' + (f' ({p["mix"]})' if p["mix"] else "")


def export(con, statuses=("missing",), fmt="csv"):
    items = [p for p in compare(con)["items"] if p["status"] in statuses]
    if fmt == "txt":
        body = "\n".join(label(p) for p in items) + "\n"
    else:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Artist", "Title", "Mix", "ISRC", "Album", "Label", "Status", "Closest match in library"])
        for p in items:
            w.writerow([p["artist"], p["title"], p["mix"], p["isrc"], p["album"], p["label"], p["status"], p["match"]])
        body = buf.getvalue()
    dest = pathlib.Path("~/Downloads").expanduser()
    dest.mkdir(exist_ok=True)
    path = dest / f"SpinList-missing-purchases.{'txt' if fmt == 'txt' else 'csv'}"
    path.write_text(body, encoding="utf-8")
    return dict(path=str(path), count=len(items), text=body)
