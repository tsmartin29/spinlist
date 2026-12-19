"""SpinList local server: JSON API + single-page UI. Binds to 127.0.0.1 only."""
import base64
import json
import mimetypes
import os
import pathlib
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import ext_routes  # routes_*.py modules add their own API (ext_routes.py)
from . import msgs
from .msgs import Msg
from . import workers, analyze, anlz, audit, autocue, cdjmenu, cueshift, energy, gridcheck, gridupgrade, pullback, reanalysis, setlist, usbadd, backup, crashlog, db, edition, exporter, importer, keys, locate, newtracks, purchases, removal, smart, updater, usb

UI = pathlib.Path(__file__).parent / "ui"
JOBS = {}
EMPTY_CACHE = {}
STREAMS = {}          # active preview streams: pid -> (Popen, path)
JOB_LOCK = threading.Lock()
VERSION = "1.3.0"


# ------------------------------------------------------------------ background jobs
def start_job(kind, fn):
    jid = str(int(time.time() * 1000))
    job = dict(id=jid, kind=kind, state="running", done=0, total=0, message="", result=None, started=time.time())
    JOBS[jid] = job

    def prog(i, n, msg=""):
        job.update(done=i, total=n)
        msgs.put(job, "message", msg)            # message + message_code/message_params (a plain-text message clears the previous step's code)

    def run():
        con = db.connect()
        try:
            if kind == "export" and not JOB_LOCK.acquire(blocking=False):
                msgs.put(job, "message", Msg("Waiting for the other export to finish", "job.waiting_export"))
                JOB_LOCK.acquire()
            try:
                job["result"] = fn(con, prog)
            finally:
                if kind == "export":
                    JOB_LOCK.release()
            job["state"] = "done"
        except exporter.DatabaseMissing as e:          # a plain refusal with a way out, not a crash
            job.update(state="error", restore_backup=e.backup, target=e.target)
            msgs.put(job, "message", e)
        except (PermissionError, importer.NoRekordbox) as e:   # a plain reason the person can act on (a drive holding a sample library, no rekordbox)
            job.update(state="error")
            msgs.put(job, "message", e)
        except Exception as e:
            job["state"] = "error"
            if isinstance(e, db.Busy) or db.is_locked(e):          # the library was busy with other work: a plain message and a retry, never a stack trace (db.py)
                job["retry"] = True
                msgs.put(job, "message", e if isinstance(e, db.Busy) else db.Busy())
                crashlog.record("job", e, kind + " (library busy)")
            else:
                msgs.put(job, "message", e, f"{type(e).__name__}: ")
                traceback.print_exc()
                crashlog.record("job", e, kind)
        finally:
            job["ended"] = time.time()
            con.close()

    threading.Thread(target=run, daemon=True).start()
    return jid


# ------------------------------------------------------------------ helpers
LIGHT = ("id,title,artist,album,genre,label,bpm,key,duration,rating,color,year,play_count,energy,date_added,"
         "analyzed,missing,bitrate,file_type,remixer,comment,mix_name")


def library(con):
    cues = {r["track_id"]: r["n"] for r in con.execute("select track_id, count(*) n from cues group by track_id")}
    tags = {}
    for r in con.execute("select track_id, tag from tags"):
        tags.setdefault(r["track_id"], []).append(r["tag"])
    out = []
    for r in con.execute(f"select {LIGHT} from tracks order by id"):
        d = dict(r)
        d["cues"] = cues.get(d["id"], 0)
        if d["id"] in tags:
            d["tags"] = tags[d["id"]]
        out.append(d)
    return out


def playlists(con):
    out = []
    for p in con.execute("select * from playlists order by seq, id"):
        d = dict(p)
        d["tracks"] = smart.playlist_track_ids(con, d) if not d["is_folder"] else []
        out.append(d)
    return out


def track_detail(con, tid):
    r = con.execute("select * from tracks where id=?", (tid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["cue_list"] = exporter.cues_for(con, tid)
    d["tags"] = [x[0] for x in con.execute("select tag from tags where track_id=?", (tid,))]
    d["playlists"] = [dict(x) for x in con.execute(
        "select p.id, p.name from playlists p join playlist_tracks t on t.playlist_id=p.id where t.track_id=?", (tid,))]
    d["wave"] = None
    d["lead_ms"] = round(analyze.lead_in(d["path"]) * 1000, 3) if os.path.exists(d["path"]) else 0.0   # MP3 / AAC: the UI's player starts this much later than the CDJ
    if d.get("anlz"):
        f = pathlib.Path(d["anlz"]) / "ANLZ0000.DAT"
        if f.exists():
            data = f.read_bytes()
            for tag, o, h, t in anlz.iter_chunks(data):
                if tag == b"PWAV":
                    d["wave"] = base64.b64encode(data[o + h:o + t]).decode()
            g = anlz.beat_grid(data)
            if g:
                d["grid"] = dict(first_ms=g[0][2], bpm=g[0][1], beats=len(g), bar_offset=g[0][0])
        ex2 = pathlib.Path(d["anlz"]) / "ANLZ0000.2EX"       # Rekordbox's fine 3-band waveform: 8 bits each for low / mid / high, 150 a second
        if ex2.exists():
            try:
                xd = ex2.read_bytes()
                for tag, o, h, t in anlz.iter_chunks(xd):
                    if tag == b"PWV7":
                        d["wave7"] = base64.b64encode(xd[o + h:o + t]).decode()
            except Exception:
                pass
        bnd = pathlib.Path(d["anlz"]) / "ANLZ0000.BND"       # SpinList's own fine bands for tracks it analyzed itself: peak, low, mid, high (8 bits each)
        if bnd.exists():
            try:
                d["waveb"] = base64.b64encode(bnd.read_bytes()).decode()
            except Exception:
                pass
        ext = pathlib.Path(d["anlz"]) / "ANLZ0000.EXT"       # color detail waveform (150 points a second): low / mid / high bands + height
        if ext.exists():
            try:
                xd = ext.read_bytes()
                for tag, o, h, t in anlz.iter_chunks(xd):
                    if tag == b"PWV5":
                        d["wave5"] = base64.b64encode(xd[o + h:o + t]).decode()
            except Exception:
                pass
    return d


UPDATABLE = {"date_added", "title", "artist", "album", "genre", "label", "remixer", "composer", "comment", "mix_name", "year", "rating",
             "color", "bpm", "key", "energy", "track_no", "album_artist", "isrc"}


def update_track(con, tid, fields):
    f = {k: v for k, v in fields.items() if k in UPDATABLE}
    if "key" in f:
        f["key"] = keys.to_camelot(f["key"]) or f["key"]
        f["key_user"] = 1                  # the user's key wins over analysis from now on
    for k in ("bpm", "energy"):             # the same for a typed BPM / energy (1.1.2): analysis and the energy pass keep them
        if k in f:
            f[k + "_user"] = 1
    if "date_added" in f:                  # typed by the person: never replaced (dates.py)
        from . import dates
        f["date_added"] = dates.norm(f["date_added"])
        if not f["date_added"]:
            f.pop("date_added")
        else:
            f["date_added_source"] = "user"
    if f:
        sets = ",".join(f"{k}=?" for k in f)
        con.execute(f"update tracks set {sets}, updated=? where id=?", (*f.values(), time.time(), tid))
    if "cue_list" in fields:
        con.execute("delete from cues where track_id=?", (tid,))
        for c in fields["cue_list"]:
            con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)",
                        (tid, c["kind"], c.get("num", 0), int(c["start_ms"]), int(c.get("end_ms", -1) or -1),
                         c.get("color", -1), c.get("comment", "")))
    if "tags" in fields:
        con.execute("delete from tags where track_id=?", (tid,))
        for t in fields["tags"]:
            con.execute("insert or ignore into tags(track_id,tag) values(?,?)", (tid, t.strip()))
    con.commit()


MIME = {".wav": "audio/wav", ".aif": "audio/aiff", ".aiff": "audio/aiff", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
        ".aac": "audio/aac", ".flac": "audio/flac"}


def stream_audio(handler, path, start=0.0):
    """Serve the original file with HTTP Range support: the web view seeks and plays it natively (no transcoding)."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return handler.send_error(404)
    ext = pathlib.Path(path).suffix.lower()
    rng = handler.headers.get("Range")
    lo, hi = 0, size - 1
    status = 200
    if rng and rng.startswith("bytes="):
        a_, _, b_ = rng[6:].partition("-")
        try:
            lo = int(a_) if a_ else max(0, size - int(b_))
            hi = int(b_) if (a_ and b_) else size - 1
        except ValueError:
            lo, hi = 0, size - 1
        hi = min(hi, size - 1)
        status = 206
    handler.send_response(status)
    handler.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Content-Length", str(hi - lo + 1))
    if status == 206:
        handler.send_header("Content-Range", f"bytes {lo}-{hi}/{size}")
    handler.send_header("Cache-Control", "private, max-age=600")             # let the media engine reuse what it already loaded when seeking
    handler.end_headers()
    STREAMS[id(handler)] = (None, path)
    try:
        with open(path, "rb") as f:
            f.seek(lo)
            left = hi - lo + 1
            while left > 0:
                chunk = f.read(min(262144, left))
                if not chunk:
                    break
                handler.wfile.write(chunk)
                left -= len(chunk)
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        STREAMS.pop(id(handler), None)


# ------------------------------------------------------------------ HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "SpinList/" + VERSION

    def log_message(self, *a):
        pass

    def _json(self, obj, status=200):
        data = json.dumps(obj, ensure_ascii=False, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _origin_ok(self):
        # CSRF/DNS-rebinding guard: only accept requests addressed to our own loopback origin.
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False
        origin = self.headers.get("Origin")
        return not origin or urllib.parse.urlparse(origin).hostname in ("127.0.0.1", "localhost")

    def do_GET(self):
        if not self._origin_ok():
            return self.send_error(403)
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        parts = [p for p in u.path.split("/") if p]
        con = db.connect()
        try:
            if not parts:
                return self._file(UI / "index.html")
            if parts[0] == "static":
                return self._file(UI / pathlib.Path(*parts[1:]))
            if parts[:2] == ["api", "library"]:
                return self._json(dict(tracks=library(con), playlists=playlists(con), version=VERSION))
            if parts[:2] == ["api", "track"]:
                d = track_detail(con, int(parts[2]))
                return self._json(d) if d else self.send_error(404)
            if parts[:2] == ["api", "suggest"]:
                return self._json(smart.suggest(con, int(parts[2]), int(q.get("n", 20)), [int(x) for x in q.get("ex", "").split(",") if x]))
            if parts[:2] == ["api", "audio"]:
                r = con.execute("select path from tracks where id=?", (int(parts[2]),)).fetchone()
                if not r or not os.path.exists(r["path"]):
                    return self.send_error(404)
                return stream_audio(self, r["path"], float(q.get("t", 0)))
            if parts[:2] == ["api", "health-report"]:
                h = smart.health(con)
                now = time.time()
                if now - EMPTY_CACHE.get("t", 0) > 90 or "refresh" in q:
                    EMPTY_CACHE.update(t=now, n=len(newtracks.find_empty(con)))
                for it in h["items"]:
                    if it["id"] == "empty":
                        it["n"] = EMPTY_CACHE["n"]
                return self._json(h)
            if parts[:2] == ["api", "diagnostics"]:
                return self._json(dict(text=diagnostics(con)))
            if parts[:2] == ["api", "license"]:
                return self._json(edition.status())
            if parts[:2] == ["api", "crashes"]:
                return self._json(crashlog.list_reports(only_unseen="all" not in q))
            if parts[:2] == ["api", "crash-report"]:
                return self._json(dict(text=crashlog.bundle(), support_email=edition.config().get("support_email", "")))
            if parts[:2] == ["api", "cdj-menu"]:
                from .features import CDJ_EXPORT_V2
                return self._json(cdjmenu.state(con) if CDJ_EXPORT_V2 else dict(disabled=True))
            if parts[:2] == ["api", "update"]:
                return self._json(updater.status(con, VERSION))
            if parts[:2] == ["api", "removals"]:
                return self._json(removal.list_stashes())
            if parts[:2] == ["api", "snapshots"]:
                return self._json(backup.list_snapshots())
            if parts[:2] == ["api", "audit"]:
                return self._json(audit.history(con))
            if parts[:2] == ["api", "usb-contents"]:
                return self._json(usb.contents(con, q["target"]))
            if parts[:2] == ["api", "usb-files"]:
                return self._json(usb.list_dir(q["target"], q.get("path", "/")))
            if parts[:2] == ["api", "usb-usage"]:
                return self._json(usb.usage(q["target"]))
            if parts[:2] == ["api", "empty"]:
                return self._json(newtracks.find_empty(con))
            if parts[:2] == ["api", "purchases"]:
                return self._json(purchases.compare(con))
            if parts[:2] == ["api", "cdj-colorways"]:
                from . import cdjwave
                return self._json(cdjwave.choices())
            if parts[:2] == ["api", "grid-check"]:
                return self._json(gridcheck.results(con))
            if parts[:2] == ["api", "duplicates"]:
                return self._json(smart.duplicates(con))
            if parts[:2] == ["api", "volumes"]:
                return self._json(usb.volumes())
            if parts[:2] == ["api", "grid-upgrade"]:          # 1.2.0: the opt-in "Upgrade grids to the new engine": counts, progress, last result, undo
                return self._json(gridupgrade.status(con))
            if parts[:2] == ["api", "reanalysis"]:            # background re-analysis of older SpinList grids: progress, and the notice when done
                return self._json(reanalysis.status(con))
            if parts[:2] == ["api", "jobs"]:
                j = JOBS.get(parts[2])
                return self._json(j) if j else self.send_error(404)
            if parts[:2] == ["api", "health"]:
                return self._json(dict(ok=True, version=VERSION, decoder=bool(subprocess.run(["which", "afconvert"], capture_output=True).stdout)))
            r = ext_routes.get(con, parts, q)
            return self._json(r) if r is not None else self.send_error(404)
        except Exception as e:
            traceback.print_exc()
            crashlog.record("request", e, f"GET {u.path[:60]}")
            self._json(msgs.fields("error", e), 500)
        finally:
            con.close()

    def _file(self, p):
        p = pathlib.Path(p).resolve()
        if UI.resolve() not in p.parents and p != UI.resolve() / "index.html" or not p.is_file():
            return self.send_error(404)
        data = p.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", (mimetypes.guess_type(str(p))[0] or "application/octet-stream") + "; charset=utf-8" if p.suffix in (".html", ".js", ".css") else (mimetypes.guess_type(str(p))[0] or "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self._mutate("POST")

    def do_PATCH(self):
        self._mutate("PATCH")

    def do_DELETE(self):
        self._mutate("DELETE")

    def do_PUT(self):
        self._mutate("PUT")

    def _mutate(self, method):
        if not self._origin_ok():
            return self.send_error(403)
        parts = [p for p in urllib.parse.urlparse(self.path).path.split("/") if p]
        body = self._body()
        con = db.connect()
        try:
            done = ext_routes.before(con, method, parts, body)
            r = self._route(con, method, parts, body)
            if r is None:
                r = ext_routes.mutate(con, method, parts, body)
            if r is None:
                return self.send_error(404)
            ext_routes.after(done, r)
            return self._json(r)
        except removal.RemovalError as e:
            self._json(msgs.fields("error", e), 400)
        except PermissionError as e:                     # a plain reason the person can act on (e.g. a protected drive)
            self._json(msgs.fields("error", e), 400)
        except exporter.DatabaseMissing as e:            # the stick's database is gone but a backup is on it: offer the restore
            self._json(dict(msgs.fields("error", e), restore_backup=e.backup), 409)
        except Exception as e:
            traceback.print_exc()
            crashlog.record("request", e, f"{method} /{'/'.join(parts)[:60]}")
            self._json(msgs.fields("error", e, f"{type(e).__name__}: "), 500)
        finally:
            con.close()

    # -------------------------------------------------- routes
    def _route(self, con, method, parts, body):
        a = parts[1] if len(parts) > 1 else ""
        if a == "track" and method == "PATCH":
            update_track(con, int(parts[2]), body)
            return track_detail(con, int(parts[2]))
        if a == "grid-upgrade" and parts[2:] == ["start"]:               # only ever started by the person's click
            return gridupgrade.start(db.HOME, busy=_busy)
        if a == "grid-upgrade" and parts[2:] == ["undo"]:
            return gridupgrade.undo(con, db.HOME)
        if a == "grid-upgrade" and parts[2:] == ["dismiss"]:
            return gridupgrade.dismiss_offer(con)
        if a == "grid-upgrade" and parts[2:] == ["seen"]:
            return gridupgrade.mark_seen(con)
        if a == "reanalysis" and parts[2:] == ["seen"]:
            return reanalysis.mark_seen(con)
        if a == "reanalysis" and parts[2:] == ["undo-cues"]:          # put the hand-set MP3/AAC cues moved by 1.0.3 back where they were
            return cueshift.undo(con)
        if a == "crashes" and parts[2:] == ["seen"]:
            return dict(marked=crashlog.mark_seen(body.get("ids")))
        if a == "crashes" and parts[2:] == ["clear"]:
            return dict(cleared=crashlog.clear())
        if a == "cdj-menu":                                      # the player's browse categories / sort options and DJ name (cdjmenu.py)
            try:
                return cdjmenu.save(con, body)
            except ValueError as e:                              # a plain reason (nothing ticked, name too long, ...)
                return msgs.fields("error", e)
        if a == "update" and parts[2:] == ["check"]:
            return updater.check(con, VERSION, force=True)
        if a == "update" and parts[2:] == ["auto"]:
            db.set_setting(con, "update_auto", body.get("on") is True)
            return dict(auto=body.get("on") is True)
        if a == "update" and parts[2:] == ["download"]:
            def dl(c, p):
                path = updater.download(c, progress=p)
                if not os.environ.get("BOOTHPROOF_NO_REVEAL"):          # tests set this so nothing pops up on screen
                    subprocess.run(["open", "-R", path])
                return dict(path=path)
            return dict(job=start_job("update-download", dl))
        if a == "tracks" and parts[2:] == ["remove-plan"] and method == "POST":
            return removal.plan(con, body.get("ids"))
        if a == "tracks" and parts[2:] == ["remove"] and method == "POST":
            EMPTY_CACHE.clear()
            return removal.remove(con, body.get("ids"), body.get("trash_files") is True)
        if a == "tracks" and parts[2:] == ["undo"] and method == "POST":
            EMPTY_CACHE.clear()
            return removal.undo(con, body.get("token"))
        if a == "tracks" and parts[2:] == ["bulk"]:
            ids = body["ids"]
            for tid in ids:
                update_track(con, tid, body["set"])
            if body.get("add_tag"):
                for tid in ids:
                    con.execute("insert or ignore into tags(track_id,tag) values(?,?)", (tid, body["add_tag"]))
                con.commit()
            return dict(ok=True, n=len(ids))
        if a == "purchases":
            op = parts[2] if len(parts) > 2 else ""
            if method == "GET":
                return purchases.compare(con)
            if op == "import":
                return purchases.import_text(con, body.get("text", ""), body.get("source", ""))
            if op == "clear":
                return dict(removed=purchases.clear(con))
            if op == "export":
                return purchases.export(con, tuple(body.get("statuses") or ["missing"]), body.get("format", "csv"))
            return None
        if a == "playlists":
            return self._playlists(con, method, parts, body)
        if a == "sequence":
            return smart.sequence(con, body["ids"], body.get("start"), body.get("curve", "rise"))
        if a == "smart" and parts[2:] == ["preview"]:
            return smart.evaluate(con, body)
        if a == "import" and parts[2:] == ["rekordbox"]:
            backup.snapshot("before-import")
            return dict(job=start_job("import", lambda c, p: importer.import_rekordbox(c, master_db=body.get("master_db"), progress=p)))
        if a == "import" and parts[2:] == ["folder"]:
            return dict(job=start_job("scan", lambda c, p: importer.scan_folder(c, body["path"], progress=p)))
        if a == "import" and parts[2:] == ["paths"]:              # files and folders dropped from Finder (or picked): add, then analyze the new ones
            def add_and_analyze(c, p):
                res = importer.add_paths(c, body.get("paths") or [], progress=p)
                todo = [r[0] for r in c.execute(f"select id from tracks where id in {db.IN_LIST} and (anlz is null or anlz='')", (db.as_list(res["ids"]),))] if res["ids"] else []
                if todo:
                    res["analysis"] = analyze.analyze_many(c, todo, db.HOME, progress=lambda i, n, m="": p(i, n, Msg("Analyzing (BPM, key, waveform)", "analysis.analyzing_import")))
                return res
            return dict(job=start_job("scan", add_and_analyze))
        if a == "analyze":
            ids = body["ids"]

            ids = [i for i in ids if isinstance(i, int) and not isinstance(i, bool)] if isinstance(ids, list) else []

            def work(c, p):
                return analyze.analyze_many(c, ids, db.HOME, progress=p)
            return dict(job=start_job("analyze", work))
        if a == "grid-check" and parts[2:] == ["run"]:
            return dict(job=start_job("gridcheck", lambda c, p: gridcheck.run(c, body.get("ids"), p)))
        if a == "grid-check" and parts[2:] == ["fix"]:
            out = []
            for tid in body.get("ids", []):
                try:
                    out.append(dict(id=tid, **gridcheck.fix(con, int(tid))))
                except Exception as e:
                    out.append(dict(id=tid, **msgs.fields("error", e, limit=160)))
            return dict(results=out)
        if a == "grid-check" and parts[2:] == ["revert"]:
            return dict(results=[dict(id=t, **gridcheck.revert(con, int(t))) for t in body.get("ids", [])])
        if a == "autocue":
            ids = [int(i) for i in body.get("ids", [])]
            mode = "redo" if body.get("mode") == "redo" else "missing"

            def one(c, tid):
                row = c.execute("select path, anlz, missing from tracks where id=?", (tid,)).fetchone()
                if not row or row["missing"]:
                    raise ValueError(Msg("the audio file is missing", "autocue.err.audio_missing"))
                if not row["anlz"]:
                    plan = autocue.plan_from_analysis(analyze.analyze_and_store(c, tid, db.HOME))     # analyze first (also gives the beat grid)
                else:
                    plan = autocue.plan_from_file(row["path"], row["anlz"])
                if not plan:
                    raise ValueError(Msg("no clear structure found (the track is too short, is a long mix, or has no beat grid)", "autocue.err.no_structure"))
                return plan, autocue.apply(c, tid, plan, mode)
            if len(ids) == 1:
                try:
                    plan, added = one(con, ids[0])
                except Exception as e:
                    return msgs.fields("error", e, limit=200)
                return dict(added=added, cues=exporter.cues_for(con, ids[0]), info=plan["info"])

            def work(c, p):
                import multiprocessing as mp
                rows = []
                for tid in ids:
                    r = c.execute("select id, path, anlz from tracks where id=? and missing=0 and anlz is not null", (tid,)).fetchone()
                    if r:
                        rows.append((r["id"], r["path"], r["anlz"]))
                done = added = skipped = 0
                if rows:
                    with mp.Pool(workers.pool_size("autocue", len(rows))) as pool:
                        for tid, plan, err in pool.imap_unordered(autocue.worker, rows, chunksize=2):
                            if plan:
                                added += autocue.apply(c, tid, plan, mode)
                            else:
                                skipped += 1
                            done += 1
                            p(done, len(rows), Msg("Finding the sections and placing cues", "autocue.finding"))
                return dict(tracks=done - skipped, cues=added, skipped=skipped, not_analyzed=len(ids) - len(rows))
            return dict(job=start_job("autocue", work))
        if a == "energy":
            def work(c, p):
                import multiprocessing as mp
                rows = [(r["id"], r["path"], r["bpm"]) for r in c.execute(
                    "select id,path,bpm from tracks where missing=0 and feat is null and size>0")]
                done = 0
                if rows:
                    with mp.Pool(workers.pool_size("energy", len(rows))) as pool:
                        for tid, f in pool.imap_unordered(analyze.quick_features, rows, chunksize=4):
                            if f:
                                c.execute("update tracks set feat=? where id=?", (json.dumps(f), tid))
                            done += 1
                            if done % 25 == 0:
                                p(done, len(rows), Msg("Measuring loudness, drums, brightness", "energy.measuring_loudness"))
                                c.commit()
                    c.commit()
                p(done, max(done, 1), Msg("Rating the energy of every track", "energy.rating"))
                r = energy.rate_all(c, p)
                if not r.get("rated") and not r.get("kept"):          # nothing analyzed yet: fall back to the loudness-based ranking
                    r = dict(rated=smart.rank_energy(c), kept=0, no_data=0)
                return dict(rated=r["rated"], kept=r.get("kept", 0), no_data=r.get("no_data", 0), measured=done)
            return dict(job=start_job("energy", work))
        if a == "relink":
            return dict(job=start_job("relink", lambda c, p: relink(c, body.get("roots", []), p, auto=bool(body.get("auto")))))
        if a == "dedupe" and method == "POST":
            return dict(removed=remove_from_library(con, body["ids"]))
        if a == "dedupe-auto":
            if body.get("dry", True):
                return smart.resolve_duplicates(con, dry=True)
            snap = audit.snapshot(con)
            res = smart.resolve_duplicates(con, dry=False) if backup.snapshot("before-merge") else None
            res["receipt"] = audit.verify_merge(snap, con, res)
            return res
        if a == "snapshots" and method == "POST":
            return backup.restore(body["name"])
        if a == "audit" and parts[2:] == ["check"]:
            return audit.verify_current(con)
        if a == "audit":
            return audit.history(con)
        if a == "transitions":
            ids = body["ids"]
            rows = {r["id"]: dict(r) for r in con.execute(f"select * from tracks where id in {db.IN_LIST}", (db.as_list(ids),))}
            return [smart.transition_label(rows[x], rows[y]) if x in rows and y in rows else None for x, y in zip(ids, ids[1:])]
        if a == "setbuilder":
            ids = smart.build_set(con, body.get("minutes", 60), source_ids=body.get("source"), seeds=body.get("seeds", []),
                                  curve=body.get("curve", "arc"), bpm_lo=body.get("bpm_lo"), bpm_hi=body.get("bpm_hi"),
                                  genres=body.get("genres"), min_energy=body.get("min_energy", 0), half_double=bool(body.get("half_double")))
            if body.get("save") and ids:
                cur = con.execute("insert into playlists(parent_id,name,is_folder,seq) values(0,?,0,(select coalesce(max(seq),0)+1 from playlists))", (body["name"],))
                for i, t in enumerate(ids):
                    con.execute("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", (cur.lastrowid, t, i))
                con.commit()
                return dict(ids=ids, playlist=cur.lastrowid)
            return dict(ids=ids)
        if a == "empty" and parts[2:] == ["trash"]:
            backup.snapshot("before-empty-cleanup")
            EMPTY_CACHE.clear()
            return newtracks.trash_empty(con, body.get("paths"))
        if a == "newtracks" and parts[2:] == ["ids"]:            # the songs behind "N tracks not on your stick", to list them
            ids, st = newtracks.new_tracks(con, body["target"], body.get("since_days"))
            return dict(ids=ids, on_stick=len(st["matched"]), stick_tracks=st["stick_tracks"])
        if a == "newtracks" and parts[2:] == ["plan"]:
            ids, st = newtracks.new_tracks(con, body["target"], body.get("since_days"))
            specs = []                    # no automatic playlists (10 Oct 2026): new tracks are added, the stick's playlists stay
            rows = {r["id"]: dict(r) for r in con.execute(f"select id,size,anlz,energy,path from tracks where id in {db.IN_LIST}", (db.as_list(ids),))} if ids else {}
            on_vol = str(body["target"]) + "/"
            return dict(new=len(ids), on_stick=len(st["matched"]), stick_tracks=st["stick_tracks"], unmatched=st["unmatched"][:50],
                        unmatched_n=len(st["unmatched"]), stick_playlists=[p["name"] for p in st["playlists"]],
                        to_copy_bytes=sum(r["size"] or 0 for r in rows.values() if not r["path"].startswith(on_vol)),
                        unanalyzed=sum(1 for r in rows.values() if not r["anlz"]), specs=specs, skipped=st.get("skipped", {}))
        if a == "newtracks" and parts[2:] == ["export"]:
            return dict(job=start_job("export", lambda c, p: newtracks.smart_export(
                c, body["target"], body["specs"], body.get("since_days"), body.get("mode", "inplace"), p, colorway=body.get("colorway") or None, drop_3band=bool(body.get("drop_3band")))))
        if a == "usb":
            return self._usb(con, parts, body)
        return None

    def _playlists(self, con, method, parts, body):
        if method == "POST" and len(parts) == 2:
            cur = con.execute("insert into playlists(parent_id,name,is_folder,seq,smart) values(?,?,?,?,?)",
                              (body.get("parent_id", 0), body["name"], 1 if body.get("folder") else 0,
                               (con.execute("select coalesce(max(seq),0)+1 from playlists").fetchone()[0]),
                               json.dumps(body["smart"]) if body.get("smart") else None))
            con.commit()
            if body.get("ids"):
                self._pl_add(con, cur.lastrowid, body["ids"])
            return dict(id=cur.lastrowid)
        pid = int(parts[2])
        if method == "PATCH" and len(parts) == 3:
            if "name" in body:
                con.execute("update playlists set name=? where id=?", (body["name"], pid))
            if "smart" in body:
                con.execute("update playlists set smart=? where id=?", (json.dumps(body["smart"]) if body["smart"] else None, pid))
            if "parent_id" in body:
                con.execute("update playlists set parent_id=? where id=?", (body["parent_id"], pid))
            con.commit()
            return dict(ok=True)
        if method == "DELETE" and len(parts) == 3:
            con.execute("delete from playlists where id=? or parent_id=?", (pid, pid))
            con.commit()
            return dict(ok=True)
        if parts[3:] == ["reorganize"] and method == "POST":         # preview only: nothing is written until the person applies it
            ids = body.get("ids") or [r[0] for r in con.execute("select track_id from playlist_tracks where playlist_id=? order by pos", (pid,))]
            return setlist.reorganize(con, ids, body.get("curve", "arc"), bool(body.get("lock_first")), bool(body.get("lock_last")), seconds=min(6.0, float(body.get("seconds", 2.5))))
        if parts[3:] == ["tracks"]:
            if method == "POST":
                self._pl_add(con, pid, body["ids"], body.get("at"))
            elif method == "PUT":      # replace order
                con.execute("delete from playlist_tracks where playlist_id=?", (pid,))
                for i, t in enumerate(dict.fromkeys(body["ids"])):
                    con.execute("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", (pid, t, i))
                con.commit()
            elif method == "DELETE":
                cur = [r[0] for r in con.execute("select track_id from playlist_tracks where playlist_id=? order by pos", (pid,))]
                rm = set(body["ids"])
                new = [t for t in cur if t not in rm]
                con.execute("delete from playlist_tracks where playlist_id=?", (pid,))
                for i, t in enumerate(new):
                    con.execute("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", (pid, t, i))
                con.commit()
            return dict(ok=True)
        return None

    @staticmethod
    def _pl_add(con, pid, ids, at=None):
        cur = [r[0] for r in con.execute("select track_id from playlist_tracks where playlist_id=? order by pos", (pid,))]
        new = [i for i in ids if i not in cur]
        at = len(cur) if at is None else max(0, min(at, len(cur)))
        merged = cur[:at] + new + cur[at:]
        con.execute("delete from playlist_tracks where playlist_id=?", (pid,))
        for i, t in enumerate(merged):
            con.execute("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", (pid, t, i))
        con.commit()

    def _usb(self, con, parts, body):
        op = parts[2]
        if op in ("export", "add", "recolor", "clean", "restore", "pull-apply") and body.get("target"):
            why = usb.protected_volume(body["target"])     # a stick holding a sample library is never written to
            if why:
                raise PermissionError(why)
        if op == "preflight":
            return usb.preflight(con, body["target"], playlist_ids=body.get("playlists"), track_ids=body.get("tracks"),
                                 mode=body.get("mode", "copy"), replaces_db=True)
        if op == "pull-scan":                                    # what changed on the drive since it was exported (read-only)
            return pullback.scan(con, body["target"])
        if op == "pull-apply":
            return pullback.apply(con, body["target"], body.get("plays"), body.get("ratings"), body.get("cues"))
        if op == "recolor":                                      # rewrite the waveform colours of every song already on the drive (empty colorway = back to Rekordbox's own)
            return dict(job=start_job("export", lambda c, p: usbadd.add(c, body["target"], [], [], progress=p, colorway=body.get("colorway") or None, drop_3band=bool(body.get("drop_3band")))))
        if op == "add-plan":                                     # what dropping songs / playlists on a drive would do
            return usbadd.plan(con, body["target"], body.get("tracks"), body.get("playlists"))
        if op == "add":
            return dict(job=start_job("export", lambda c, p: usbadd.add(c, body["target"], body.get("tracks"), body.get("playlists"), progress=p, colorway=body.get("colorway") or None, drop_3band=bool(body.get("drop_3band")))))
        if op == "export":
            def work(c, p):
                if body.get("clean_junk", True):
                    usb.clean_junk(body["target"])
                res = exporter.export(c, body["target"], track_ids=body.get("tracks"), playlist_ids=body.get("playlists"),
                                      mode=body.get("mode", "copy"), progress=p, device_name=body.get("name"), colorway=body.get("colorway") or None, drop_3band=bool(body.get("drop_3band")))
                if body.get("clean_junk", True):            # again afterwards: on FAT/exFAT macOS adds a "._" file next to each file just written
                    usb.clean_junk(body["target"])
                p(res["tracks"], res["tracks"], Msg("Verifying", "export.verifying"))
                res["verify"] = usb.verify_export(c, body["target"], deep=body.get("deep", False), progress=p)
                return res
            return dict(job=start_job("export", work))
        if op == "verify":
            return dict(job=start_job("verify", lambda c, p: usb.verify_export(c, body["target"], deep=body.get("deep", True), progress=p)))
        if op == "clean":
            return dict(removed=usb.clean_junk(body["target"]))
        if op == "restore":
            try:
                return dict(restored=exporter.restore(body["target"], body.get("backup")))
            except FileNotFoundError as e:                   # nothing to go back to (e.g. the drive's first export): say so plainly
                return msgs.fields("error", e)
        if op == "eject":
            target = body["target"]
            running = [j for j in JOBS.values() if j["state"] == "running" and j["kind"] in ("export", "verify")]
            if running and not body.get("force"):
                return dict(msgs.fields("message", Msg("An export or verification is still running on a drive. Wait for it to finish.", "export.busy_eject")),
                            ok=False, blockers=[], busy=True)
            # preview streams read straight from the file; the UI pauses playback before ejecting, and any in-flight read ends with the connection
            r = usb.eject(target, force=bool(body.get("force")))
            r["receipt"] = audit.verify_eject(target, True) if r["ok"] else None
            return r
        return None


def diagnostics(con):
    """Support report: versions, drive types, counts, recent action results. No titles, paths or file names."""
    import platform
    lines = [f"SpinList {VERSION}", f"macOS {platform.mac_ver()[0]} ({platform.machine()})", f"Python {platform.python_version()}",
             f"Decoder (afconvert): {'yes' if subprocess.run(['which', 'afconvert'], capture_output=True).stdout else 'no'}"]
    q = lambda sql: con.execute(sql).fetchone()[0]
    lines += [f"Library: {q('select count(*) from tracks')} tracks, {q('select count(*) from playlists')} playlists, "
              f"{q('select count(*) from cues')} cues, {q('select count(*) from tracks where analyzed=1')} analyzed",
              "Edition: free (open source)",
              "Drives:"]
    for v in usb.volumes():
        lines.append(f"  - {v['fs'] or '?'} · {v.get('protocol') or 'internal'} · {v['total'] / 1e9:,.0f} GB · "
                     f"{'has PIONEER db' if v['has_pioneer'] else 'no PIONEER db'}")
    lines.append("Recent actions:")
    for a in audit.history(con, 10):
        lines.append(f"  - {a['at']} {a['title']}: {a['passed']:,}/{a['total']:,} checks passed")
    lines.append(f"Snapshots: {len(backup.list_snapshots()):,}")
    return "\n".join(lines)


def relink(con, roots, progress, auto=False):
    """Find moved/missing files by filename+size (length breaks a tie) under given roots and repoint the library. With auto=True the
    roots are the person's Music, Downloads and Desktop plus every mounted drive, and the search is capped (locate.py); Serato tracks
    get their Serato cues and grid read again once found."""
    from . import serato
    n_missing = con.execute("select count(*) from tracks where missing=1").fetchone()[0]
    if not n_missing:
        return dict(fixed=0, still_missing=0, total=0, searched=[], capped=False)
    wanted = {locate.name_key(pathlib.Path(r["path"]).name) for r in con.execute("select path from tracks where missing=1")}
    idx, info = locate.build_index(locate.auto_roots() if auto else roots, wanted, progress, auto=auto)
    done = dict(serato=0)          # kept across tries: a try that is run again must not count the same files twice

    def write():
        # nothing slow in here: the files are already found (idx), so the lock is held for a moment (db.py)
        try:
            if con.execute("select count(*) from sqlite_master where name='serato_tracks'").fetchone()[0]:
                done["serato"] += serato.relink(con, None, progress, idx=idx).get("fixed", 0)       # reads their Serato cues and grid as well
        except Exception as e:
            if db.is_locked(e):
                raise
            crashlog.record("relink", e, "serato part")
        taken = {r[0] for r in con.execute("select path from tracks where missing=0")}
        rows = [dict(r) for r in con.execute("select id,path,size,duration from tracks where missing=1")]
        found = []
        for i, t in enumerate(rows):
            cand = locate.pick(idx.get(locate.name_key(pathlib.Path(t["path"]).name), []), t["size"] or 0, t["duration"] or 0, taken=taken)
            if cand:
                taken.add(cand)
                found.append((cand, t["id"]))
            if i % 50 == 0:
                progress(i, len(rows), Msg("Relinking", "relink.relinking"))
        con.executemany("update tracks set path=?, missing=0 where id=?", found)
        con.commit()
        return [c for c, _ in found]

    fixed_paths = db.retry_locked(write, con, lambda m: progress(0, n_missing, m),             # a background pass may hold the lock: wait, say so
                                  Msg("Waiting for other work in your library to finish", "relink.waiting"))
    fixed = done["serato"] + len(fixed_paths)
    still = con.execute("select count(*) from tracks where missing=1").fetchone()[0]
    return dict(fixed=fixed, still_missing=still, total=n_missing, searched=info["searched"], capped=info["capped"],
                receipt=db.retry_locked(lambda: audit.verify_relink(con, fixed_paths), con))


def remove_from_library(con, ids):
    for i in ids:
        con.execute("delete from tracks where id=?", (i,))
    con.commit()
    return len(ids)


def _auto_update_loop():
    time.sleep(25)
    while True:
        try:
            c = db.connect()
            try:
                updater.check(c, VERSION)
            finally:
                c.close()
        except Exception:
            pass
        time.sleep(3600)


def _busy():
    """The person is running something heavy (import, export, analysis...): the background re-analysis waits for it."""
    return any(j["state"] == "running" and j["kind"] in ("import", "scan", "export", "verify", "analyze", "autocue", "gridcheck", "energy")
               for j in list(JOBS.values()))


def main(port=8765, open_browser=True):
    con = db.connect()
    try:
        cueshift.run(con)          # once, before the first page is served: only cues set in the old player can be moved
        try:
            from . import dates
            dates.migrate(con)     # once (1.1): Date Added from rekordbox / the file, never the scan or export day
        except Exception as e:
            crashlog.record("startup", e, "date added fix")
    finally:
        con.close()
    crashlog.install_hooks(VERSION)
    def _grid_fingerprints():                   # 1.2.0: remember SpinList's own automatic grids (so a changed grid is known as the person's), and roll back a write a quit cut short
        c2 = None
        try:
            c2 = db.connect()
            gridupgrade.recover(c2)
            gridupgrade.backfill_sigs(c2, db.HOME)
        except Exception as e:
            crashlog.record("startup", e, "grid fingerprints")
        finally:
            if c2 is not None:
                c2.close()
    threading.Thread(target=_grid_fingerprints, daemon=True, name="gridsigs").start()
    reanalysis.start_background(db.HOME, busy=_busy)
    if updater.config().get("manifest_url"):
        threading.Thread(target=_auto_update_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"SpinList {VERSION} running at {url}  (Ctrl+C to quit)")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 8765)
