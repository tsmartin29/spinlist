"""Tests for deleting tracks (cratedeck/removal.py). Uses a throwaway library and a FAKE Trash: your real library and real Trash are never touched.
Run: python3 tests/removal_test.py"""
import http.client, json, os, pathlib, random, shutil, sys, tempfile, threading, time
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
tmp = pathlib.Path(tempfile.mkdtemp(prefix="bp_removal_"))
os.environ["CRATEDECK_HOME"] = str(tmp / "home")
from cratedeck import db, newtracks, removal, server, audit

FAKE_TRASH = tmp / "FakeTrash"; FAKE_TRASH.mkdir()
def fake_trash(path):
    p = pathlib.Path(path); dst = FAKE_TRASH / p.name; n = 1
    while dst.exists(): n += 1; dst = FAKE_TRASH / f"{p.stem} {n}{p.suffix}"
    shutil.move(str(p), str(dst)); return str(dst)
newtracks.move_to_trash = fake_trash

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)

MUSIC = tmp / "music"; MUSIC.mkdir()
def make_library(n=60, playlists=5, seed=1):
    rnd = random.Random(seed)
    if (db.HOME / "library.db").exists():
        for f in db.HOME.glob("library.db*"): f.unlink()
    con = db.connect()
    for i in range(1, n + 1):
        p = MUSIC / f"t{seed}_{i}.wav"; p.write_bytes(b"RIFF" + bytes(rnd.randint(1, 50)))
        con.execute("insert into tracks(id,path,title,artist,bpm,key,duration,size,date_added,created,updated) values(?,?,?,?,?,?,?,?,?,?,?)",
                    (i, str(p), f"Title {i}", f"Artist {i % 7}", 120 + i % 10, f"{i % 12 + 1}A", 300, p.stat().st_size, "2026-01-01", 1, 1))
        if i % 3 == 0: con.execute("insert into cues(track_id,kind,num,start_ms) values(?,?,?,?)", (i, "hot", 1, 1000))
        if i % 4 == 0: con.execute("insert into tags(track_id,tag) values(?,?)", (i, "peak"))
        if i % 5 == 0: con.execute("insert into usb_manifest(volume,track_id,dev_path,exported_at) values('USB',?,?,1)", (i, f"/Contents/t{i}.wav"))
        if i % 6 == 0: con.execute("insert into plays(track_id,played_at) values(?,?)", (i, "2026-01-02"))
    for pl in range(1, playlists + 1):
        con.execute("insert into playlists(id,name,seq) values(?,?,?)", (pl, f"PL{pl}", pl))
        members = rnd.sample(range(1, n + 1), min(n, rnd.randint(5, 25)))
        for pos, t in enumerate(members): con.execute("insert into playlist_tracks values(?,?,?)", (pl, t, pos))
    con.commit(); return con

def state(con):
    """Everything removal could change, in a comparable form."""
    return dict(
        tracks={r["id"]: dict(r) for r in con.execute("select * from tracks")},
        cues=sorted((r["track_id"], r["kind"], r["num"], r["start_ms"]) for r in con.execute("select * from cues")),
        tags=sorted((r["track_id"], r["tag"]) for r in con.execute("select * from tags")),
        pls={pl: [r[0] for r in con.execute("select track_id from playlist_tracks where playlist_id=? order by pos", (pl,))] for (pl,) in con.execute("select id from playlists")},
        usb=sorted((r["volume"], r["track_id"]) for r in con.execute("select * from usb_manifest")),
        plays=sorted((r["id"], r["track_id"]) for r in con.execute("select * from plays")))

def invariants(con, tag):
    dang = con.execute("select (select count(*) from playlist_tracks where track_id not in (select id from tracks)) + (select count(*) from cues where track_id not in (select id from tracks)) + (select count(*) from tags where track_id not in (select id from tracks)) + (select count(*) from usb_manifest where track_id not in (select id from tracks))").fetchone()[0]
    check(tag + ": nothing dangling", dang == 0, dang)
    for (pl,) in con.execute("select id from playlists").fetchall():
        pos = [r[0] for r in con.execute("select pos from playlist_tracks where playlist_id=? order by pos", (pl,))]
        check(f"{tag}: playlist {pl} positions contiguous", pos == list(range(len(pos))), pos[:8])

# ---------------------------------------------------------------- validation
con = make_library()
for name, bad in [("empty list", []), ("none", None), ("not a list", "5"), ("string ids", ["1"]), ("bool id", [True]), ("negative", [-3]), ("zero", [0]), ("float", [1.5]), ("nested", [[1]]), ("dict", {"a": 1}), ("None inside", [None]), ("too many", list(range(1, removal.MAX_IDS + 5)))]:
    for fn, args in ((removal.plan, (con, bad)), (removal.remove, (con, bad, False))):
        try: fn(*args); good = False
        except removal.RemovalError: good = True
        except Exception as e: good = False; print("  wrong exception type for", name, type(e).__name__)
        check(f"refuse {name} in {fn.__name__}", good)
check("nothing was deleted by the bad requests", con.execute("select count(*) from tracks").fetchone()[0] == 60)
try: removal.plan(con, [9999, 10000]); good = False
except removal.RemovalError as e: good = "no longer" in str(e)
check("unknown ids only is refused politely", good)
for tok in ("../../etc/passwd", "x", "", None, 12, "20260101-000000-zzzzzz", "20260101-000000-abcdef"):
    try: removal.undo(con, tok); good = False
    except removal.RemovalError: good = True
    check(f"undo refuses token {tok!r}", good)

# ---------------------------------------------------------------- plan
con = make_library(); p = removal.plan(con, [3, 4, 5, 6, 9999])
check("plan counts tracks and unknowns", p["n"] == 4 and p["unknown"] == 1, p)
check("plan counts cues, usb, files", p["cues"] == 2 and p["on_usb"] == 1 and p["files_on_disk"] == 4 and p["bytes_on_disk"] > 0, p)
check("plan changes nothing", con.execute("select count(*) from tracks").fetchone()[0] == 60)

# ---------------------------------------------------------------- remove from library only
con = make_library(); before = state(con); files_before = {r["path"] for r in con.execute("select path from tracks")}
r = removal.remove(con, [3, 6, 9, 4, 5], trash_files=False)
check("library-only: five removed", r["removed"] == 5 and r["trashed"] == 0, r)
check("library-only: audio files untouched", all(os.path.exists(x) for x in files_before))
check("library-only: receipt passes every check", r["receipt"]["ok"], [c for c in r["receipt"]["checks"] if not c["ok"]])
after = state(con); check("library-only: other tracks identical", all(after["tracks"][k] == before["tracks"][k] for k in after["tracks"]) and len(after["tracks"]) == 55)
check("library-only: cues, tags, usb rows of removed tracks are gone", not any(t in (3, 6, 9, 4, 5) for t, *_ in after["cues"]) and not any(t in (3, 6, 9, 4, 5) for t, _ in after["tags"]) and not any(t in (3, 6, 9, 4, 5) for _, t in after["usb"]))
check("library-only: plays kept but detached", any(pid and tid is None for pid, tid in after["plays"]))
invariants(con, "library-only")
u = removal.undo(con, r["undo"])
check("undo: restored five", u["restored"] == 5 and u["receipt"]["ok"], u)
check("undo: library is EXACTLY as before", state(con) == before)
try: removal.undo(con, r["undo"]); good = False
except removal.RemovalError: good = True
check("undo: a second undo is refused", good)
try: removal.remove(con, [9999]); good = False
except removal.RemovalError: good = True
check("removing unknown ids is refused", good)

# ---------------------------------------------------------------- remove + trash files, then undo
con = make_library(seed=2); before = state(con); paths = {r["id"]: r["path"] for r in con.execute("select id,path from tracks")}
r = removal.remove(con, [10, 11, 12], trash_files=True)
check("trash: three files moved", r["trashed"] == 3 and all(not os.path.exists(paths[i]) for i in (10, 11, 12)) and len(list(FAKE_TRASH.iterdir())) >= 3, r)
check("trash: other files untouched", all(os.path.exists(paths[i]) for i in paths if i not in (10, 11, 12)))
check("trash: receipt passes", r["receipt"]["ok"], [c for c in r["receipt"]["checks"] if not c["ok"]])
u = removal.undo(con, r["undo"])
check("trash undo: files are back in place and in the library", u["files_restored"] == 3 and all(os.path.exists(paths[i]) for i in (10, 11, 12)) and state(con) == before, u)
# file missing already / directory / symlink / occupied-original cases
con = make_library(seed=3); paths = {r["id"]: r["path"] for r in con.execute("select id,path from tracks")}
os.remove(paths[20])                                                      # already gone
os.remove(paths[21]); os.mkdir(paths[21])                                # a directory where a file should be
os.remove(paths[22]); os.symlink(paths[23], paths[22])                   # a symlink
r = removal.remove(con, [20, 21, 22, 23], trash_files=True)
check("edge files: tracks are still removed from the library", r["removed"] == 4)
check("edge files: only the real file is trashed; dir and symlink are reported, not moved", r["trashed"] == 1 and r["n_file_failures"] == 2 and os.path.isdir(paths[21]) and os.path.islink(paths[22]), r)
check("edge files: receipt flags the failures", not r["receipt"]["ok"])
pathlib.Path(paths[21]).rmdir(); os.remove(paths[22])
pathlib.Path(paths[23]).write_bytes(b"new file put there meanwhile")       # original location now occupied
u = removal.undo(con, r["undo"])
check("undo with an occupied original location: tracks return, file stays in Trash, and it says so", u["restored"] == 4 and len(u["files_not_restored"]) == 1, u)
check("undo does not overwrite the new file", pathlib.Path(paths[23]).read_bytes().startswith(b"new file"))
invariants(con, "edge files")

# ---------------------------------------------------------------- stash limit, snapshots, audit log
con = make_library(seed=4)
for i in range(1, 26): removal.remove(con, [i]); time.sleep(0.002)
check("undo stash is capped", len(list((db.HOME / "undo").glob("*.json"))) <= removal.KEEP_STASHES)
check("every removal took a whole-library snapshot", len(list((db.HOME / "backups").glob("*before-remove-tracks*.db"))) >= 1)
check("audit log recorded the removals", con.execute("select count(*) from audit_log where action='remove-tracks'").fetchone()[0] >= 25)
check("list_stashes works", len(removal.list_stashes()) == removal.KEEP_STASHES)

# ---------------------------------------------------------------- randomized delete/undo sequences (state must always return exactly)
rnd = random.Random(7); seqs = 0
for trial in range(40):
    con = make_library(n=rnd.randint(20, 120), playlists=rnd.randint(1, 8), seed=100 + trial); baseline = state(con); n_tracks = len(baseline["tracks"])
    tokens = []
    for step in range(rnd.randint(1, 5)):
        pool = [i for i in state(con)["tracks"]]
        ids = rnd.sample(pool, min(len(pool), rnd.randint(1, max(1, len(pool) // 3))))
        if rnd.random() < 0.15: ids += [rnd.randint(9000, 9999)]              # some unknown ids mixed in
        r = removal.remove(con, ids, trash_files=rnd.random() < 0.5); tokens.append(r["undo"]); invariants(con, f"trial{trial}.{step}")
        check(f"trial{trial}.{step}: receipt ok", r["receipt"]["ok"], [c for c in r["receipt"]["checks"] if not c["ok"]])
    for tok in reversed(tokens):
        u = removal.undo(con, tok); check(f"trial{trial}: undo ok", u["receipt"]["ok"], u)
    check(f"trial{trial}: LIFO undo restores the exact original state", state(con) == baseline)
    seqs += 1

# ---------------------------------------------------------------- HTTP layer
con = make_library(seed=5); con.close()
srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler); port = srv.server_address[1]; threading.Thread(target=srv.serve_forever, daemon=True).start()
def api(method, path, body=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20); h = {"Content-Type": "application/json"}
    if host: h["Host"] = host
    c.request(method, path, json.dumps(body) if body is not None else None, h); r = c.getresponse(); d = r.read(); c.close()
    try: return r.status, json.loads(d)
    except ValueError: return r.status, d
s, j = api("POST", "/api/tracks/remove-plan", {"ids": [1, 2, 3]}); check("http: plan works", s == 200 and j["n"] == 3, (s, j))
s, j = api("POST", "/api/tracks/remove-plan", {"ids": []}); check("http: empty selection is a clean 400 with a message", s == 400 and "Select" in j["error"], (s, j))
s, j = api("POST", "/api/tracks/remove", {"ids": ["1"]}); check("http: string ids refused with 400", s == 400 and "error" in j, (s, j))
s, j = api("POST", "/api/tracks/remove", {"ids": [1, 2], "trash_files": "yes"}); check("http: only a real true trashes files (string 'yes' does not)", s == 200 and j["trashed"] == 0 and os.path.exists(MUSIC / "t5_1.wav"), (s, j))
tok = j["undo"]
s, j = api("GET", "/api/removals"); check("http: removals list shows it", s == 200 and any(x["token"] == tok for x in j), (s, j))
s, j = api("POST", "/api/tracks/undo", {"token": tok}); check("http: undo works", s == 200 and j["restored"] == 2, (s, j))
s, j = api("POST", "/api/tracks/undo", {"token": tok}); check("http: second undo is a clean 400", s == 400, (s, j))
s, j = api("POST", "/api/tracks/remove", {"ids": [1]}, host="evil.example"); check("http: foreign Host refused", s == 403, s)
s, j = api("POST", "/api/tracks/remove", {"ids": [1], "trash_files": True}); check("http: trash option works through the API", s == 200 and j["trashed"] == 1 and not os.path.exists(MUSIC / "t5_1.wav"), (s, j))
s, j = api("POST", "/api/tracks/undo", {"token": j["undo"]}); check("http: trash undo works through the API", s == 200 and j["files_restored"] == 1 and os.path.exists(MUSIC / "t5_1.wav"), (s, j))
s, j = api("GET", "/api/library"); check("http: library still loads and lists every track", s == 200 and len(j["tracks"]) == 60, (s, len(j["tracks"]) if s == 200 else j))
srv.shutdown()
shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{ok} checks passed, {fail} failed ({seqs} random delete/undo sequences)."); sys.exit(1 if fail else 0)
