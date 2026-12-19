"""Smart playlists, harmonic mixing suggestions and set sequencing."""
import json
import re

from . import db, keys, msgs
from .msgs import Msg

TEXT = {"title", "artist", "album", "genre", "label", "comment", "remixer", "mix_name", "key", "path", "tag"}
NUM = {"bpm", "rating", "year", "duration", "play_count", "energy", "color", "bitrate", "size", "track_no"}
DATE = {"date_added"}


def _match_rule(t, r, tags):
    f, op, v = r["field"], r["op"], r.get("value")
    if f == "tag":
        have = tags.get(t["id"], set())
        return (str(v).lower() in have) if op in ("is", "has", "contains") else (str(v).lower() not in have)
    if f == "analyzed":
        return bool(t["analyzed"]) == bool(v)
    if f == "has_cues":
        return bool(t.get("cue_count", 0)) == bool(v)
    x = t.get(f)
    if f in NUM:
        try:
            x = float(x or 0)
            v = float(v)
            v2 = float(r.get("value2", v))
        except (TypeError, ValueError):
            return False
        return {"=": x == v, "!=": x != v, ">": x > v, ">=": x >= v, "<": x < v, "<=": x <= v,
                "between": v <= x <= v2}.get(op, False)
    x = (str(x) if x is not None else "").lower()
    v = str(v or "").lower()
    if f in DATE:
        return {"=": x == v, ">": x > v, ">=": x >= v, "<": x < v, "<=": x <= v}.get(op, False)
    if op == "contains":
        return v in x
    if op == "not_contains":
        return v not in x
    if op == "is":
        return x == v
    if op == "is_not":
        return x != v
    if op == "starts":
        return x.startswith(v)
    if op == "regex":
        try:
            return re.search(v, x) is not None
        except re.error:
            return False
    if op == "compatible":       # harmonic: key compatible with v
        return t.get("key") in keys.compatible(v)
    return False


def evaluate(con, smart_json):
    spec = json.loads(smart_json) if isinstance(smart_json, str) else smart_json
    rules = spec.get("rules", [])
    mode = spec.get("match", "all")
    tags = {}
    for r in con.execute("select track_id, lower(tag) tag from tags"):
        tags.setdefault(r["track_id"], set()).add(r["tag"])
    cues = {r["track_id"]: r["n"] for r in con.execute("select track_id, count(*) n from cues group by track_id")}
    out = []
    for row in con.execute("select * from tracks where missing=0"):
        t = dict(row)
        t["cue_count"] = cues.get(t["id"], 0)
        res = [_match_rule(t, r, tags) for r in rules]
        if not rules or (all(res) if mode == "all" else any(res)):
            out.append(t)
    key = spec.get("sort", "date_added")
    out.sort(key=lambda t: (t.get(key) is None, t.get(key)), reverse=spec.get("desc", True))
    lim = spec.get("limit")
    return [t["id"] for t in (out[:lim] if lim else out)]


def playlist_track_ids(con, pl):
    if pl["smart"]:
        try:
            return evaluate(con, pl["smart"])
        except Exception:
            return []
    return [r[0] for r in con.execute("select track_id from playlist_tracks where playlist_id=? order by pos", (pl["id"],))]


# ------------------------------------------------------------------ mixing
def key_distance(a, b):
    ca, cb = keys.to_camelot(a), keys.to_camelot(b)
    if not ca or not cb:
        return 3
    na, nb = int(ca[:-1]), int(cb[:-1])
    steps = min((na - nb) % 12, (nb - na) % 12)
    if ca[-1] == cb[-1]:
        return steps
    return steps + 1 if steps <= 1 else steps + 2


def bpm_gap(a, b):
    """Percent pitch change needed to match a -> b, allowing half/double time."""
    if not a or not b:
        return 8.0
    best = 999.0
    for m in (1.0, 2.0, 0.5):
        best = min(best, abs(b * m - a) / a * 100.0)
    return best


def transition_cost(a, b, want_energy=0):
    kd = key_distance(a["key"], b["key"])
    bg = bpm_gap(a["bpm"], b["bpm"])
    en = (b.get("energy") or 5) - (a.get("energy") or 5)
    cost = kd * 1.4 + bg * 0.9 + abs(en - want_energy) * 0.35
    if a.get("genre") and a.get("genre") == b.get("genre"):
        cost -= 0.6
    return cost


def suggest(con, tid, n=20, exclude=()):
    cur = dict(con.execute("select * from tracks where id=?", (tid,)).fetchone())
    rows = [dict(r) for r in con.execute("select * from tracks where id!=? and missing=0 and bpm>0", (tid,))]
    ex = set(exclude)
    out = []
    for r in rows:
        if r["id"] in ex:
            continue
        c = transition_cost(cur, r)
        kd = key_distance(cur["key"], r["key"])
        why = []
        if kd == 0:
            why.append(Msg("same key", "suggest.same_key"))
        elif kd == 1:
            why.append(Msg("adjacent key", "suggest.adjacent_key"))
        if bpm_gap(cur["bpm"], r["bpm"]) < 2:
            why.append(Msg("BPM match", "suggest.bpm_match"))
        out.append((c, r, why))
    out.sort(key=lambda x: x[0])
    return [msgs.put_list(dict(id=r["id"], title=r["title"], artist=r["artist"], bpm=r["bpm"], key=r["key"], energy=r["energy"],
                               score=round(c, 2), why=[str(w) for w in why]), "why", why) for c, r, why in out[:n]]


def sequence(con, ids, start=None, curve="rise"):
    """Order tracks for smooth mixing: greedy walk with a target energy curve (rise | wave | flat)."""
    rows = {r["id"]: dict(r) for r in con.execute(f"select * from tracks where id in {db.IN_LIST}", (db.as_list(ids),))}
    left = [i for i in ids if i in rows]
    if not left:
        return []
    cur = start if start in left else min(left, key=lambda i: (rows[i]["energy"] or 5, rows[i]["bpm"] or 0))
    order = [cur]
    left.remove(cur)
    total = len(ids)
    while left:
        pos = len(order) / max(total - 1, 1)
        want = {"rise": 0.6 if pos < 0.85 else -1.0, "flat": 0.0,
                "wave": (0.7 if (len(order) // 4) % 2 == 0 else -0.7)}.get(curve, 0)
        nxt = min(left, key=lambda i: transition_cost(rows[cur], rows[i], want))
        order.append(nxt)
        left.remove(nxt)
        cur = nxt
    return order


def duplicates(con):
    """Strict duplicates: same artist + same FULL title (version tags like (Extended Mix)/(P2) count) and lengths within 2 s."""
    rows = [dict(r) for r in con.execute("select id,title,artist,duration,size,path,bitrate,file_type,missing from tracks")]
    norm = lambda s: re.sub(r"[^a-z0-9]+", "", (s or "").lower())
    buckets = {}
    for r in rows:
        buckets.setdefault((norm(r["artist"]), norm(r["title"])), []).append(r)
    out = []
    for g in buckets.values():
        if len(g) < 2:
            continue
        g.sort(key=lambda r: r["duration"])
        cur = [g[0]]
        for r in g[1:]:
            if r["duration"] - cur[-1]["duration"] <= 2.0:
                cur.append(r)
            else:
                if len(cur) > 1:
                    out.append(cur)
                cur = [r]
        if len(cur) > 1:
            out.append(cur)
    return out


# ------------------------------------------------------------------ set builder
def transition_label(a, b):
    """Human summary of a -> b: key move, tempo change, verdict (good|ok|clash)."""
    kd = key_distance(a["key"], b["key"])
    bg = bpm_gap(a["bpm"], b["bpm"])
    move = ""
    if a["key"] and b["key"]:
        if a["key"] == b["key"]:
            move = Msg("same key", "setbuilder.same_key")
        else:
            sh = keys.energy_shift(a["key"], b["key"])
            move = {1: Msg("+1 energy boost", "setbuilder.boost"), -1: Msg("-1 cool down", "setbuilder.cool")}.get(
                sh, Msg("relative", "setbuilder.relative") if kd == 1 and int(a["key"][:-1]) == int(b["key"][:-1]) else "")
    verdict = "good" if kd <= 1 and bg <= 4 else "ok" if kd <= 2 and bg <= 7 else "clash"
    out = dict(verdict=verdict, key=str(move), key_dist=kd, bpm_gap=round(bg, 1))
    if move:
        out.update(msgs.fields("key", move))
    return out


def build_set(con, minutes, source_ids=None, seeds=(), curve="arc", bpm_lo=None, bpm_hi=None, genres=None,
              min_energy=0, max_artist_repeat=1, half_double=False):
    """Build a set of ~`minutes` minutes: greedy walk over harmonic/BPM/energy cost following an energy arc."""
    q = "select * from tracks where missing=0 and bpm>0 and duration>90"
    rows = [dict(r) for r in con.execute(q)]
    if source_ids:
        s = set(source_ids)
        rows = [r for r in rows if r["id"] in s]
    if bpm_lo or bpm_hi:
        lo_, hi_ = bpm_lo or 0, bpm_hi or 999
        mults = (1.0, 2.0, 0.5) if half_double else (1.0,)
        rows = [r for r in rows if any(lo_ <= r["bpm"] * m <= hi_ for m in mults)]
    if genres:
        gs = {g.lower() for g in genres}
        rows = [r for r in rows if (r["genre"] or "").lower() in gs]
    if min_energy:
        rows = [r for r in rows if (r["energy"] or 5) >= min_energy]
    if not rows:
        return []
    pool = {r["id"]: r for r in rows}
    target = minutes * 60.0
    order, total = [], 0.0
    cur = None
    for sid in seeds:
        if sid in pool:
            order.append(sid)
            total += pool.pop(sid)["duration"]
            cur = order[-1]
    seed_rows = {i: dict(r) for i, r in ((r["id"], r) for r in [dict(x) for x in con.execute(
        f"select * from tracks where id in {db.IN_LIST}", (db.as_list(order),))])} if order else {}
    last = seed_rows.get(cur) if cur else None
    artists = {}

    def want(frac):
        # target energy on a 1..10 scale
        if curve == "flat":
            return 6.5
        if curve == "warmup":
            return 3.5 + 3.5 * min(frac * 1.4, 1)
        if curve == "peak":
            return 6 + 3.5 * min(frac * 1.6, 1)
        return 4 + 5 * (1 - abs(2 * frac - 1.25) if frac < .9 else .3) if curve == "arc" else 6   # arc: rise, peak ~62%, land

    while pool and total < target:
        frac = total / target
        w = want(frac)
        best, bc = None, 1e9
        for r in pool.values():
            e = r["energy"] or 5
            c = abs(e - w) * 0.9
            if last:
                c += transition_cost(last, r)
            if artists.get(r["artist"], 0) >= max_artist_repeat and r["artist"]:
                c += 6
            if c < bc:
                best, bc = r, c
        order.append(best["id"])
        total += best["duration"]
        artists[best["artist"]] = artists.get(best["artist"], 0) + 1
        last = best
        pool.pop(best["id"])
    return order


# ------------------------------------------------------------------ library health / duplicates
def _quality(r):
    lossless = r["file_type"] in (5, 11, 12)
    return (1 if lossless else 0) * 1000 + (r["bitrate"] or 0) / 10.0


def resolve_duplicates(con, dry=True):
    """Pick a keeper per duplicate group; merge playlists/cues/rating from the losers; drop losers from the library
    (audio files are never touched)."""
    groups = duplicates(con)
    plan, reclaim = [], 0
    for g in groups:
        ids = [x["id"] for x in g]
        info = {}
        for r in con.execute(f"select * from tracks where id in {db.IN_LIST}", (db.as_list(ids),)):
            d = dict(r)
            d["cues"] = con.execute("select count(*) from cues where track_id=?", (d["id"],)).fetchone()[0]
            d["pls"] = con.execute("select count(*) from playlist_tracks where track_id=?", (d["id"],)).fetchone()[0]
            info[d["id"]] = d

        def score(d):
            return ((0 if d["missing"] else 1) * 5000 + (d["analyzed"] or 0) * 800 + d["cues"] * 40 + d["pls"] * 30
                    + _quality(d) + (200 if d["path"].startswith("/Volumes/") else 0) - len(d["path"]) * 0.01)
        keeper = max(info.values(), key=score)
        losers = [d for d in info.values() if d["id"] != keeper["id"]]
        plan.append(dict(keeper=keeper["id"], title=keeper["title"], artist=keeper["artist"], losers=[d["id"] for d in losers]))
        reclaim += sum(d["size"] or 0 for d in losers)
        if not dry:
            from . import dates
            dates.earliest(con, keeper["id"], [d["id"] for d in losers])      # the kept copy takes the earliest Date Added
            for d in losers:
                for (pid,) in con.execute("select playlist_id from playlist_tracks where track_id=?", (d["id"],)).fetchall():
                    # replace loser with keeper at the same position when keeper isn't already in that playlist
                    if not con.execute("select 1 from playlist_tracks where playlist_id=? and track_id=?", (pid, keeper["id"])).fetchone():
                        con.execute("update playlist_tracks set track_id=? where playlist_id=? and track_id=?", (keeper["id"], pid, d["id"]))
                if not info[keeper["id"]]["cues"] and d["cues"]:
                    con.execute("update cues set track_id=? where track_id=?", (keeper["id"], d["id"]))
                    info[keeper["id"]]["cues"] = d["cues"]
                con.execute("update tracks set rating=max(rating,?), play_count=play_count+? where id=?",
                            (d["rating"], d["play_count"], keeper["id"]))
                con.execute("delete from tracks where id=?", (d["id"],))
    if not dry:
        con.commit()
    return dict(groups=len(plan), removed=sum(len(p["losers"]) for p in plan), reclaim=reclaim, sample=plan[:25])


def health(con):
    T = [dict(r) for r in con.execute("select id,missing,analyzed,bpm,key,energy,path,size,artist,title,duration,file_type from tracks")]
    live = [t for t in T if not t["missing"]]
    cued = {r[0] for r in con.execute("select distinct track_id from cues")}
    inpl = {r[0] for r in con.execute("select distinct track_id from playlist_tracks")}
    d = resolve_duplicates(con, dry=True)
    items = [
        dict(id="empty", label=Msg("Empty (0-byte) files", "health.empty.label"), n=sum(1 for t in live if (t["size"] or 0) == 0), sev="high", fix="empty",
             why=Msg("Files with no audio in them: they load as blanks or errors on a CDJ. They're moved to the Trash, never permanently deleted.", "health.empty.why")),
        dict(id="missing", label=Msg("Missing files", "health.missing.label"), n=len(T) - len(live), sev="high", fix="relink",
             why=Msg("Tracks whose audio file moved or was deleted: these show as unplayable in the booth.", "health.missing.why")),
        dict(id="dupes", label=Msg("Duplicate tracks", "health.dupes.label"), n=d["removed"], sev="med", fix="dedupe",
             why=Msg(f"Same song several times ({d['groups']:,} groups). Merging keeps the best copy and its cues/playlists; files are never deleted.", "health.dupes.why", n=d["groups"]), extra=d["reclaim"]),
        dict(id="unanalyzed", label=Msg("Not analyzed (no BPM/grid/waveform)", "health.unanalyzed.label"), n=sum(1 for t in live if not t["analyzed"] or not t["bpm"]), sev="high", fix="analyze",
             why=Msg("No waveform or beat grid on the CDJ, and no sync.", "health.unanalyzed.why")),
        dict(id="noenergy", label=Msg("No energy rating", "health.noenergy.label"), n=sum(1 for t in live if not t["energy"]), sev="low", fix="energy",
             why=Msg("Needed for energy-aware suggestions, the set builder and auto-sequencing.", "health.noenergy.why")),
        dict(id="nokey", label=Msg("No key", "health.nokey.label"), n=sum(1 for t in live if not t["key"]), sev="med", fix="analyze", why=Msg("Harmonic mixing needs a key.", "health.nokey.why")),
        dict(id="nocues", label=Msg("Tracks in playlists with no cue points", "health.nocues.label"), n=sum(1 for t in live if t["id"] in inpl and t["id"] not in cued), sev="low", fix=None,
             why=Msg("Cue points let you jump straight to the drop, mid-set.", "health.nocues.why")),
        dict(id="orphans", label=Msg("Tracks in no playlist", "health.orphans.label"), n=sum(1 for t in live if t["id"] not in inpl), sev="info", fix=None, why=Msg("Not a problem, just unorganised.", "health.orphans.why")),
        dict(id="scattered", label=Msg("Files outside your master library", "health.scattered.label"), n=sum(1 for t in live if not t["path"].startswith("/Volumes/")), sev="info", fix=None,
             why=Msg("Living in Downloads/Desktop/cloud folders: easy to lose or cloud-evict before a gig.", "health.scattered.why")),
    ]
    for it in items:                                 # the label / why texts also as codes (label_code, why_code, ...)
        it.update(msgs.fields("label", it["label"]))
        it.update(msgs.fields("why", it["why"]))
    penalty = {"high": 1.0, "med": 0.5, "low": 0.15}
    score = 100.0
    for it in items:
        if it["sev"] in penalty and live:
            score -= min(35.0, it["n"] / max(len(T), 1) * 100 * penalty[it["sev"]])
    return dict(score=max(0, round(score)), total=len(T), items=items)


# ------------------------------------------------------------------ energy ranking
def rank_energy(con):
    """Turn raw features into a 1-10 energy rating that uses the whole scale: percentile-rank each feature across the
    library, blend (loudness 35%, drum density 25%, brightness 15%, bass weight 10%, tempo 15%), then take deciles."""
    import numpy as np
    rows = [(r["id"], json.loads(r["feat"])) for r in con.execute("select id, feat from tracks where feat is not null and missing=0")]
    if len(rows) < 10:
        return 0
    ids = [i for i, _ in rows]
    def pct(key, sign=1):
        v = np.array([f.get(key, 0) for _, f in rows], dtype=float) * sign
        order = v.argsort().argsort()
        return order / max(len(v) - 1, 1)
    score = (0.35 * pct("loud") + 0.25 * pct("onset") + 0.15 * pct("centroid") + 0.10 * pct("bass") + 0.15 * pct("bpm"))
    rk = score.argsort().argsort() / max(len(score) - 1, 1)
    en = np.clip(np.floor(rk * 10) + 1, 1, 10).astype(int)
    con.executemany("update tracks set energy=? where id=?", [(int(e), i) for e, i in zip(en, ids)])
    con.commit()
    return len(ids)
