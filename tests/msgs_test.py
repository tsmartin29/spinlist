"""Tests for the engine's message codes (Spanish version, 19 Oct 2026): cratedeck/msgs.py and every Msg(text, "area.code", **params) in the engine.
Throwaway library; the real one is never touched.  Run: .venv/bin/python tests/msgs_test.py

1. every Msg(...) call in cratedeck/*.py and cratedeck/prolink/*.py has a constant code string
2. every code has "msg.<code>" in ui/lang/en.json and es.json
3. the {slots} of the English value are all keyword params of the call; the Spanish value uses exactly the same slot names;
   a plural value needs the param n
4. a constant text without params equals the English value exactly; an f-string's constant words equal the English value's
5. msgs.py itself (str behaviour, fields, list_fields, put, copy, pickle) and server.start_job producing message_code
6. the updater keeps notes_es next to notes
7. the English value + params reproduce the original text, in live engine code (usb, audit, removal, history, ...)
8. the Spanish values use the glossary tokens ({@tracks}, ...) instead of the literal words
"""
import ast, copy, json, os, pathlib, pickle, re, sys, tempfile, threading, time
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import safe_home
TMP = safe_home.use_temp_home("sl_msgs_")
ROOT = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from cratedeck import db, msgs
from cratedeck.msgs import Msg
safe_home.verify(db)

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)

# ------------------------------------------------------------------ 1. find every Msg(...) call
calls = []          # (file, line, code or None, text_node, set of kwarg names, has **kwargs)
files = sorted((ROOT / "cratedeck").glob("*.py")) + sorted((ROOT / "cratedeck" / "prolink").glob("*.py"))
for f in files:
    if f.name == "msgs.py":
        continue
    tree = ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
        if name != "Msg":
            continue
        code = None
        if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
            code = node.args[1].value
        else:
            for kw in node.keywords:
                if kw.arg == "code" and isinstance(kw.value, ast.Constant):
                    code = kw.value.value
        params = {kw.arg for kw in node.keywords if kw.arg and kw.arg != "code"}
        star = any(kw.arg is None for kw in node.keywords)
        calls.append((f.name, node.lineno, code, node.args[0] if node.args else None, params, star))
check("the scan found the Msg calls", len(calls) > 250, len(calls))
for fname, line, code, *_ in calls:
    check(f"{fname}:{line} has a constant code string", isinstance(code, str) and re.fullmatch(r"[a-z0-9_]+(\.[a-z0-9_]+)+", code or ""), code)
CODES = sorted({c[2] for c in calls if c[2]})

# ------------------------------------------------------------------ 2/3/4. the translation tables
en = json.loads((ROOT / "cratedeck/ui/lang/en.json").read_text(encoding="utf-8"))
es = json.loads((ROOT / "cratedeck/ui/lang/es.json").read_text(encoding="utf-8"))
SLOT = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

def forms(v):
    return [v] if isinstance(v, str) else list(v.values())

def slots(v):
    out = set()
    for s in forms(v):
        out |= set(SLOT.findall(s.replace("{{", "").replace("}}", "")))
    return out

for code in CODES:
    k = "msg." + code
    check(f"{k} is in en.json", k in en)
    check(f"{k} is in es.json", k in es)
for code in CODES:
    k = "msg." + code
    if k not in en or k not in es:
        continue
    check(f"{k}: the Spanish uses the same slots as the English", slots(en[k]) == slots(es[k]), (slots(en[k]), slots(es[k])))
    for lang, tab in (("en", en), ("es", es)):
        if isinstance(tab[k], dict):
            check(f"{k}: the {lang} plural has an 'other' form", "other" in tab[k])
    for fname, line, c, text_node, params, star in calls:
        if c != code or star:
            continue
        for lang, tab in (("en", en), ("es", es)):
            miss = slots(tab[k]) - params
            check(f"{fname}:{line} {k} ({lang}) slots are all params", not miss, miss)
            if isinstance(tab[k], dict):
                check(f"{fname}:{line} {k} ({lang}) plural needs the param n", "n" in params)
        # 4. the English text
        if isinstance(text_node, ast.Constant) and isinstance(text_node.value, str) and not params:
            check(f"{fname}:{line} {k}: constant text equals the English value", en[k] == text_node.value, (en[k], text_node.value))
        elif isinstance(text_node, ast.JoinedStr) and isinstance(en[k], str) and not any(isinstance(n, ast.IfExp) for n in ast.walk(text_node)):
            skel = "".join(v.value if isinstance(v, ast.Constant) else "\0" for v in text_node.values)
            want = SLOT.sub("\0", en[k].replace("{{", "{").replace("}}", "}"))
            check(f"{fname}:{line} {k}: the f-string's words equal the English value's", skel == want, (skel, want))

# ------------------------------------------------------------------ 8. the glossary tokens
BAD = re.compile(r"\b(temas?|playlists?|cues?|loops?|grids?|forma(s)? de onda|tonalidad(es)?|biblioteca|carpetas?|stems?|canci(ón|ones))\b", re.I)
terms = es.get("@terms", {})
for code in CODES:
    k = "msg." + code
    if k not in es:
        continue
    for s in forms(es[k]):
        bare = re.sub(r"\{@[A-Za-z_]+\}", "", s)
        check(f"{k}: no literal glossary word in the Spanish", not BAD.search(bare), s)
        check(f"{k}: no vosotros forms", not re.search(r"\b\w+(áis|éis|vuestr\w+)\b", bare))
        for t in re.findall(r"\{@([A-Za-z_]+)\}", s):
            check(f"{k}: term {{@{t}}} exists", (t[0].lower() + t[1:]) in terms)

# ------------------------------------------------------------------ 5. msgs.py
m = Msg("Hello 3", "x.y", n=3)
check("a Msg is a str", isinstance(m, str) and m == "Hello 3" and m.startswith("Hello") and m + "!" == "Hello 3!" and f"{m}" == "Hello 3" and len(m) == 7)
check("a Msg keeps its code and params", m.code == "x.y" and m.params == {"n": 3})
check("a Msg is JSON like a str", json.dumps({"a": m}) == '{"a": "Hello 3"}')
check("a Msg without a code is fine", Msg("plain").code is None and Msg("plain").params == {})
for clone in (pickle.loads(pickle.dumps(m)), copy.copy(m), copy.deepcopy(m)):
    check("a Msg survives pickle / copy", clone == "Hello 3" and clone.code == "x.y" and clone.params == {"n": 3} and type(clone) is Msg)
check("fields of a coded message", msgs.fields("message", m) == {"message": "Hello 3", "message_code": "x.y", "message_params": {"n": 3}})
check("fields of plain text carries no code", msgs.fields("message", "hi") == {"message": "hi"})
check("fields of an exception with a Msg", msgs.fields("error", ValueError(m))["error_code"] == "x.y" and msgs.fields("error", ValueError(m))["error"] == "Hello 3")
check("fields of an exception with plain text", msgs.fields("error", ValueError("boom")) == {"error": "boom"})
check("fields with a prefix keeps the English prefix and tells the window", msgs.fields("error", ValueError(m), "ValueError: ") == {"error": "ValueError: Hello 3", "error_code": "x.y", "error_params": {"n": 3}, "error_prefix": "ValueError: "})
check("fields with a limit cuts the plain text", msgs.fields("error", "x" * 300, limit=200)["error"] == "x" * 200)
check("of() finds the Msg in an exception", msgs.of(OSError(m)) is m and msgs.of(OSError("x")) is None and msgs.of("x") is None)
check("list_fields is empty when nothing has a code", msgs.list_fields("w", ["a", "b"]) == {})
check("list_fields aligns coded and plain items", msgs.list_fields("w", ["a", m]) == {"w_msgs": [{}, {"code": "x.y", "params": {"n": 3}}]})
d = {"message": "old", "message_code": "old.code", "message_params": {"a": 1}}
msgs.put(d, "message", "plain now")
check("put() with plain text clears the previous step's code", d == {"message": "plain now"}, d)
msgs.put(d, "message", m)
check("put() sets the code", d["message_code"] == "x.y" and d["message_params"] == {"n": 3} and d["message"] == "Hello 3")
msgs.put(d, "message", None if False else "")
check("put() with empty text clears the code and the text", d == {"message": ""})
e1 = {}
msgs.copy(e1, {"message": "t", "message_code": "a.b", "message_params": {}}, "message")
check("copy() carries the code", e1 == {"message": "t", "message_code": "a.b", "message_params": {}})
msgs.copy(e1, {"message": "u"}, "message")
check("copy() of plain text clears the code", e1 == {"message": "u"})
dl = {"w": ["a", "b"], "w_msgs": [{}, {}]}
msgs.put_list(dl, "w", ["a", "b"])
check("put_list() removes a stale list", "w_msgs" not in dl)

# server.start_job
from cratedeck import server, exporter
def run_job(fn, kind="test"):
    import contextlib, io
    with contextlib.redirect_stderr(io.StringIO()):            # start_job prints the traceback of the errors these tests raise on purpose
        return _run_job(fn, kind)
def _run_job(fn, kind):
    jid = server.start_job(kind, fn)
    t0 = time.time()
    while server.JOBS[jid]["state"] == "running" and time.time() - t0 < 20:
        time.sleep(0.02)
    return server.JOBS[jid]
seen = []
def job_fn(con, prog):
    j = list(server.JOBS.values())[-1]
    prog(1, 3, Msg("Step one", "test.one", n=1)); seen.append(dict(j))
    prog(2, 3, "plain step"); seen.append(dict(j))
    prog(3, 3); seen.append(dict(j))
    return dict(done=True)
j = run_job(job_fn)
check("start_job: a coded progress message gets message_code / message_params", seen[0]["message"] == "Step one" and seen[0].get("message_code") == "test.one" and seen[0].get("message_params") == {"n": 1}, seen[0])
check("start_job: a plain message clears the stale code", seen[1]["message"] == "plain step" and "message_code" not in seen[1] and "message_params" not in seen[1], seen[1])
check("start_job: no message at all clears it too", seen[2]["message"] == "" and "message_code" not in seen[2])
check("start_job: the job finishes", j["state"] == "done" and j["result"] == {"done": True})
def perm(con, prog): raise PermissionError(Msg("Drive is protected.", "usb.block.read_only"))
j = run_job(perm)
check("start_job: a PermissionError with a Msg keeps its code", j["state"] == "error" and j["message"] == "Drive is protected." and j.get("message_code") == "usb.block.read_only", j)
def generic(con, prog): raise ValueError(Msg("Pick one.", "multi.err.pick_drive"))
j = run_job(generic)
check("start_job: another error keeps the English 'ValueError: ' prefix and gives the code", j["message"] == "ValueError: Pick one." and j.get("message_code") == "multi.err.pick_drive" and j.get("message_prefix") == "ValueError: ", j)
def plain_err(con, prog): raise RuntimeError("no code here")
j = run_job(plain_err)
check("start_job: an error without a Msg is as before", j["message"] == "RuntimeError: no code here" and "message_code" not in j, j)
def dbmissing(con, prog): raise exporter.DatabaseMissing(pathlib.Path("/Volumes/X/PIONEER/rekordbox.backup-20261019-101500"))
j = run_job(dbmissing)
check("start_job: DatabaseMissing keeps its code, params and restore info", j["state"] == "error" and j.get("message_code") == "export.err.db_missing" and j["message_params"].get("when") == "19 Oct 2026 10:15" and j["restore_backup"] == "rekordbox.backup-20261019-101500", j)

# ------------------------------------------------------------------ 7. the English value + params reproduce the original text (live code)
made = []
_orig_new = Msg.__new__
def _rec_new(cls, text, code=None, **params):
    o = _orig_new(cls, text, code, **params)
    made.append(o)
    return o
Msg.__new__ = _rec_new

def render(code, params, lang_table=en):
    v = lang_table["msg." + code]
    isp = isinstance(v, dict)
    if isp:
        n = params.get("n")
        if n is not None and str(n) in v: v = v[str(n)]
        elif n is None: v = v.get("other", v.get("one"))
        else: v = v["one"] if (n == 1 and "one" in v) else v.get("other", v.get("one"))
    def sub(mm):
        t = mm.group(0)
        if t == "{{": return "{"
        if t == "}}": return "}"
        name = mm.group(1)
        if name not in params: return t
        x = params[name]
        if isp and re.fullmatch(r"n\d*", name) and isinstance(x, (int, float)) and not isinstance(x, bool):
            return f"{x:,}"
        return str(x)
    return re.sub(r"\{\{|\}\}|\{([A-Za-z_][A-Za-z0-9_]*)\}", sub, v)

def verify_made():
    bad = 0
    for o in made:
        if not o.code:
            continue
        if "msg." + o.code not in en:
            continue
        got = render(o.code, o.params)
        if got != str(o):
            bad += 1
            print("FAIL: English does not reproduce:", o.code, "\n   engine:", repr(str(o)), "\n   table: ", repr(got))
    return bad

# a few live scenarios (throwaway library)
from cratedeck import usb, audit, removal, history, smart, cueshift, reanalysis, setlist, gridcheck, updater, backup
con = db.connect()
# usb: format check, protected drive
def fmt(**kw):
    v = dict(fstype="", fs="", writable=True, whole_disk=""); v.update(kw); return usb.format_check(v)
for kw in (dict(fstype="apfs", fs="apfs"), dict(fstype="ntfs", fs="ntfs"), dict(fstype="ext4", fs="ext4"), dict(fstype="msdos", fs="msdos", writable=False), dict(fstype="exfat", fs="exfat")):
    b, w = fmt(**kw)
    check(f"format_check {kw['fstype']} gives coded messages", all(isinstance(x, Msg) and x.code for x in b + w) and (b or w))
drive = TMP / "Vol"; (drive / "Ableton User Library").mkdir(parents=True)
why = usb.protected_volume(drive)
check("protected_volume is a coded message with the folder", isinstance(why, Msg) and why.code == "usb.protected" and why.params == {"folder": "Ableton User Library"})
r = usb.preflight(con, drive, track_ids=[])
check("preflight carries blockers_msgs aligned with blockers", len(r["blockers_msgs"]) == len(r["blockers"]) and all(x.get("code") for x in r["blockers_msgs"]), r.get("blockers_msgs"))
# a small library: audit, removal, health, history labels
for i in range(1, 6):
    f = TMP / f"t{i}.mp3"; f.write_bytes(b"x" * (0 if i == 5 else 100))
    con.execute("insert into tracks(path,title,artist,missing,size) values(?,?,?,0,?)", (str(f), f"T{i}", "A", 0 if i == 5 else 100))
con.commit()
rc = audit.verify_current(con)
check("an integrity receipt: every check has name and detail codes", all(c.get("name_code") and c.get("detail_code") for c in rc["checks"]) and rc.get("title_code") == "audit.check.title", rc["checks"][:1])
check("the receipt is stored with its codes (history)", audit.history(con)[0].get("title_code") == "audit.check.title")
h = smart.health(con)
check("library health items have label_code and why_code", all(i.get("label_code") and i.get("why_code") for i in h["items"]) and h["items"][0]["label"] == "Empty (0-byte) files")
ids = [r[0] for r in con.execute("select id from tracks order by id limit 2")]
pl = removal.plan(con, ids)
res = removal.remove(con, ids, False)
check("a removal receipt is coded", all(c.get("name_code") for c in res["receipt"]["checks"]) and res["receipt"]["title_code"] == "removal.title")
try: removal.remove(con, [], False); good = False
except removal.RemovalError as e: good = msgs.of(e) is not None and msgs.of(e).code == "removal.err.select_one"
check("RemovalError carries a code", good)
u = removal.undo(con, res["undo"])
check("an undo receipt is coded", u["receipt"]["title_code"] == "removal.undo.title" and all(c.get("detail_code") for c in u["receipt"]["checks"]))
lab, scope, _ = history.plan_request(con, "PATCH", ["api", "track", str(ids[0])], {"title": "x", "artist": "y"})
check("history labels are coded", isinstance(lab, Msg) and lab.code == "history.edit" and str(lab) == "Edit title, artist")
history.clear(); history.record_removal(Msg("Delete 2 tracks", "history.delete_tracks", n=2), ids, False, "tok")
st = history.state()
check("history.state carries undo_code", st["undo"] == "Delete 2 tracks" and st.get("undo_code") == "history.delete_tracks" and "redo_code" not in st, st)
history.clear()
# set builder labels and grid check
a, b = dict(key="8A", bpm=120), dict(key="9A", bpm=121)
tl = smart.transition_label(a, b)
check("a transition label carries key_code", tl["key"] == "+1 energy boost" and tl["key_code"] == "setbuilder.boost", tl)
check("same key has a code and a plain empty key has none", smart.transition_label(a, dict(a))["key_code"] == "setbuilder.same_key" and "key_code" not in smart.transition_label(a, dict(key="3B", bpm=170)))
con.execute("create table if not exists grid_check(track_id integer primary key, status text, problems text, notes text, offset_ms real, drift_ms real, grid_bpm real, audio_bpm real, checked_at real)")
con.execute("insert or replace into grid_check values(?,?,?,?,?,?,?,?,?)", (ids[0], "problem", json.dumps(["off-beat", "half-time"]), json.dumps(["downbeat looks different"]), 12.0, 3.0, 120.0, 60.0, time.time()))
con.commit()
gr = gridcheck.results(con)
item = gr["items"][0] if gr["items"] else {}
check("grid check results carry problems_msgs / notes_msgs", item.get("problems_msgs") and item["problems_msgs"][1]["code"] == "gridcheck.half_time" and item["notes_msgs"][0]["code"] == "gridcheck.downbeat", item)
# the 1.0.3 cue notice and the re-analysis notice
rec = dict(state="applied", at=time.time(), items=[dict(sig=[ids[0] if ids else 1, "hot", 1, 1000, -1, -1, ""], old_ms=1000, new_ms=1050, lead_ms=50.0)], wait=[], left={}, notice="pending")
db.set_setting(con, cueshift.KEY, rec)
nt = cueshift.notice_text(con)
check("the cue notice has a coded text", nt["text_code"] == "cueshift.moved" and nt["text_params"] == {"n": 1, "span": "50 ms"} and nt["text"] == "1 cue you set on MP3/AAC tracks moved 50 ms later, to land on the beat on CDJs.", nt)
rst = reanalysis.load_state(con); rst.update(notice="pending", done=1234, waiting_at_notice=2); reanalysis.save_state(con, rst)
n = reanalysis.notice(con)
check("the re-analysis notice is sentences with codes, joined by one space", n["text"] == " ".join(n["text_parts"]) and [x["code"] for x in n["text_parts_msgs"]] ==
      ["reanalysis.notice.grids", "cueshift.moved", "reanalysis.notice.old_grids_cues", "reanalysis.notice.waiting"] and n["title_code"] == "reanalysis.notice.title_grids", n)
# the exporter's refusal and the other exceptions the window shows
try: exporter.export(con, drive, track_ids=[1]); good = False
except PermissionError as e: good = msgs.of(e) and msgs.of(e).code == "usb.protected"
check("exporting to a protected drive raises the coded message", good)
bad = verify_made()
check("every message made in these scenarios is reproduced exactly by its English value", bad == 0, bad)
made.clear()

# suggestions (GET /api/suggest/<id>) and snapshot reasons
con.execute("insert into tracks(path,title,artist,missing,bpm,key,size) values('/x/a.mp3','A','A',0,120,'8A',1)")
con.execute("insert into tracks(path,title,artist,missing,bpm,key,size) values('/x/b.mp3','B','B',0,120.5,'8A',1)")
con.execute("insert into tracks(path,title,artist,missing,bpm,key,size) values('/x/c.mp3','C','C',0,121,'9A',1)")
con.commit()
a_id = con.execute("select id from tracks where path='/x/a.mp3'").fetchone()[0]
sg = smart.suggest(con, a_id, 5)
by = {x["title"]: x for x in sg}
check("suggestions carry why_msgs aligned with why", by["B"]["why"] == ["same key", "BPM match"] and [m["code"] for m in by["B"]["why_msgs"]] == ["suggest.same_key", "suggest.bpm_match"] and by["C"]["why_msgs"][0]["code"] == "suggest.adjacent_key", by)
check("snapshot reasons carry a code", backup.REASONS["before-merge"].code == "snapshot.before_merge" and msgs.fields("reason", backup.REASONS["before-merge"])["reason"] == "before merge")
# ------------------------------------------------------------------ 7b. the wording that changes with the number (singular / plural / with or without a part):
# the Msg call's own text expression and params are evaluated for sample values and compared with the English table
def eval_call(code, ns):
    for fname, line, c, text_node, params, star in calls:
        if c == code:
            node = None
            tree = ast.parse((ROOT / "cratedeck" / fname).read_text(encoding="utf-8"))
            for n_ in ast.walk(tree):
                if isinstance(n_, ast.Call) and getattr(n_, "lineno", 0) == line and (getattr(n_.func, "id", None) or getattr(n_.func, "attr", None)) == "Msg":
                    node = n_
            ev = lambda x: eval(compile(ast.Expression(x), "<msg>", "eval"), {}, dict(ns))
            first = node.args[0]
            if isinstance(first, ast.Name):                      # text = (...) on an earlier line: use the nearest assignment above
                assigns = [a for a in ast.walk(tree) if isinstance(a, ast.Assign) and any(isinstance(t, ast.Name) and t.id == first.id for t in a.targets) and a.lineno < line]
                first = max(assigns, key=lambda a: a.lineno).value
            return ev(first), {kw.arg: ev(kw.value) for kw in node.keywords if kw.arg}
    raise KeyError(code)
def same(code, ns):
    text, params = eval_call(code, ns)
    got = render(code, params)
    check(f"{code} {ns}: English table reproduces the engine text", got == text, (text, got))
    for lang_tab in (es,):
        check(f"{code}: Spanish renders without unfilled slots", not SLOT.search(render(code, params, lang_tab)), render(code, params, lang_tab))
for k in (1, 2, 6):
    names = ", ".join(f"“{x}”" for x in range(k))
    same("usb.warn.playlists_dropped", dict(dropped=list(range(k)), names=names, shown=names))
for k in (7, 12):
    shown = ", ".join(f"“{x}”" for x in range(6))
    same("usb.warn.playlists_dropped_more", dict(dropped=list(range(k)), names=shown + f" and {k - 6} more", shown=shown))
for n_conv, cached in ((1, 0), (2, 0), (1500, 0), (1, 1), (3, 1234)):
    same("usb.warn.max_compat_cached" if cached else "usb.warn.max_compat", dict(n_conv=n_conv, cached=cached))
for n_new in (1, 2, 1234):
    same("usb.warn.incompatible", dict(n_new=n_new))
for k in (1, 2, 1234):
    same("usb.block.empty_files", dict(stats=dict(empty=k)))
    same("usb.block.missing_tracks", dict(stats=dict(missing=k)))
    same("usb.warn.unanalyzed", dict(stats=dict(unanalyzed=k)))
for n_ in (0, 1, 2, 1234):
    same("reanalysis.notice.grids", dict(n=n_))
    same("history.tag_n", dict(ids=list(range(n_))))
    same("stems.ready", dict(ids=list(range(n_))))
for w_ in (1, 2, 1234):
    same("reanalysis.notice.waiting", dict(w=w_))
for n_ in (1, 2):
    same("cueshift.moved", dict(n=n_, span="50 ms"))
    same("history.delete_tracks", dict(n=n_))
    same("history.edit_many", dict(what="title", n=n_ + 1, f=["title"], shown=["title"]))
same("usb.issue.long_path", dict(dev="x" * 300))
same("audit.merge.count.detail", dict(before=dict(n_tracks=2000), result=dict(removed=1000), exp=1000, after=dict(n_tracks=1000)))

# ------------------------------------------------------------------ 6. the updater keeps notes_es
from cratedeck import ed25519
sk = os.urandom(32); pub = ed25519.public_key(sk)
updater._pub = lambda: pub
cfg = dict(manifest_url="https://example.invalid/update.json", channel="stable", check_hours=24)
updater.config = lambda: cfg
def manifest(**kw):
    arch = updater._arch()
    m = dict(version="9.0.0", released="2026-10-19", notes=["Faster analysis", "x" * 300], critical=False, min_macos="11", channel="stable",
             downloads={arch: dict(url="https://example.invalid/x.dmg", sha256="0" * 64, size=10)})
    m.update(kw); return updater.sign_manifest(sk, m)
def check_with(m):
    updater._fetch = lambda url, limit, timeout=10, version="0": json.dumps(m).encode()
    db.set_setting(con, "update_last", 0); db.set_setting(con, "update_available", None)
    return updater.check(con, "1.0.0", force=True)
r = check_with(manifest(notes_es=["Análisis más rápido", "y" * 300] + ["z"] * 20))
check("the update info keeps notes and notes_es", r["state"] == "available" and r["notes"][0] == "Faster analysis" and r["notes_es"][0] == "Análisis más rápido", r)
check("notes_es is cleaned like notes (200 characters, 12 lines)", len(r["notes"][1]) == 200 and len(r["notes_es"][1]) == 200 and len(r["notes_es"]) == 12)
check("the stored offer has notes_es too", db.get_setting(con, "update_available")["notes_es"][0] == "Análisis más rápido")
check("the status endpoint shows it", updater.status(con, "1.0.0")["available"]["notes_es"][0] == "Análisis más rápido")
r = check_with(manifest())
check("a manifest without notes_es still works (empty list)", r["state"] == "available" and r["notes_es"] == [] and r["notes"][0] == "Faster analysis")
bad_m = manifest(); bad_m["version"] = "9.9.9"
r = check_with(bad_m)
check("an unsigned/tampered listing gives a coded error message", r["state"] == "error" and r.get("message_code") == "updater.err.unsigned", r)
cfg["manifest_url"] = ""
r = updater.check(con, "1.0.0")
check("updater status messages are coded", r["state"] == "disabled" and r.get("message_code") == "updater.disabled")

print(f"msgs_test: {ok} passed, {fail} failed ({len(CODES)} codes, {len(calls)} Msg calls)")
sys.exit(1 if fail else 0)
