"""SpinList 1.1.0 library safety (rbxport parity): complete backup + restore (everything or chosen parts) and undo / redo of every
library edit, driven through the app's own HTTP API (so server.py's routes and the ext_routes hooks are what is tested).

Undo / redo: playlist + folder create / rename / move / delete (with what is inside), add / remove / reorder songs, track
metadata (single + bulk), key, tags, cues, artwork, removed tracks (back in their playlist places), Sync-back-style rows; then
random sequences of edits that must undo back to the exact starting library and redo to the exact end.
Backup: archive contents, restore of each part alone (the others untouched), everything, settings handed back to the window,
a damaged archive refused, the library before a restore kept as a snapshot. Throwaway library only.
Run: taskpolicy -b .venv/bin/python tests/parity_safety_test.py"""
import json, os, pathlib, random, shutil, sqlite3, sys, threading, time, urllib.request, zipfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home
TMP = safe_home.use_temp_home("sl_parity_safety_")
os.environ["BOOTHPROOF_NO_REVEAL"] = "1"
from cratedeck import backup, db, history, newtracks, server
safe_home.verify(db)
FAKE_TRASH = TMP / "FakeTrash"; FAKE_TRASH.mkdir()
def fake_trash(path):                                          # the real Trash is never touched
    p = pathlib.Path(path); dst = FAKE_TRASH / p.name; n = 1
    while dst.exists(): n += 1; dst = FAKE_TRASH / f"{p.stem} {n}{p.suffix}"
    os.replace(p, dst); return str(dst)
newtracks.move_to_trash = fake_trash

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)

con = db.connect()
music = TMP / "music"; music.mkdir()
rng = random.Random(11)
T = []
for i in range(40):
    f = music / f"song{i:02d}.mp3"; f.write_bytes(os.urandom(2000))
    con.execute("insert into tracks(path,title,artist,genre,size,missing,bpm,key,duration,rating,color,anlz) values(?,?,?,?,?,0,?,?,300,?,?,?)",
                (str(f), f"Song {i}", f"Artist {i % 7}", "House", 2000, 120 + i % 9, f"{1 + i % 12}A", i % 6, i % 9, str(db.HOME / "anlz" / str(i + 1))))
    T.append(con.execute("select last_insert_rowid()").fetchone()[0])
    d = db.HOME / "anlz" / str(T[-1]); d.mkdir(parents=True); (d / "ANLZ0000.DAT").write_bytes(b"PMAI" + os.urandom(64)); (d / "ANLZ0000.EXT").write_bytes(b"PMAI" + os.urandom(64))
    con.execute("insert into cues(track_id,kind,num,start_ms) values(?, 'hot', 1, ?)", (T[-1], 1000 * i))
    con.execute("insert into tags(track_id,tag) values(?, ?)", (T[-1], "warmup" if i % 2 else "peak"))
folder = con.execute("insert into playlists(parent_id,name,is_folder,seq) values(0,'Gigs',1,1)").lastrowid
sub = con.execute("insert into playlists(parent_id,name,is_folder,seq) values(?,'Saturday',1,2)", (folder,)).lastrowid
P = []
for k, parent in enumerate((folder, sub, 0, 0)):
    pid = con.execute("insert into playlists(parent_id,name,is_folder,seq) values(?,?,0,?)", (parent, f"List {k}", 3 + k)).lastrowid
    P.append(pid)
    for pos, t in enumerate(rng.sample(T, 12)):
        con.execute("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", (pid, t, pos))
db.set_setting(con, "dj_name_test", "DJ Test")
con.commit()
(db.HOME / "artcache" / "abc123").mkdir(parents=True); (db.HOME / "artcache" / "abc123" / "a0.jpg").write_bytes(b"\xff\xd8jpeg")

def state(c=None):
    c = c or con
    q = lambda sql: [tuple(r) for r in c.execute(sql)]
    return dict(tracks=q("select id,title,artist,genre,bpm,key,key_user,rating,color,artwork,path from tracks order by id"),
                cues=q("select track_id,kind,num,start_ms,end_ms,color,comment from cues order by track_id,kind,num,start_ms"),
                tags=q("select track_id,tag from tags order by track_id,tag"),
                playlists=q("select id,parent_id,name,is_folder,seq,smart from playlists order by id"),
                entries=q("select playlist_id,track_id,pos from playlist_tracks order by playlist_id,pos"))

srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}/api/"
def api(method, path, body=None):
    req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"{}") | {"_status": e.code}
def wait(jid):
    while (j := api("GET", "jobs/" + jid))["state"] == "running":
        time.sleep(0.1)
    return j
def fresh():
    con.rollback()
    return state()

# ------------------------------------------------------------------ undo / redo, each kind of edit
S0 = fresh()
def undo_redo(name, fn):
    before = fresh()
    fn()
    after = fresh()
    check(f"{name}: changed something", before != after)
    r = api("POST", "history/undo", {})
    check(f"{name}: undo restores exactly", fresh() == before, (r, [k for k in before if before[k] != fresh()[k]]))
    r = api("POST", "history/redo", {})
    check(f"{name}: redo puts it back exactly", fresh() == after, (r, [k for k in after if after[k] != fresh()[k]]))
    api("POST", "history/undo", {})
    check(f"{name}: undo again", fresh() == before)

undo_redo("edit title", lambda: api("PATCH", f"track/{T[0]}", {"title": "Renamed"}))
undo_redo("edit key (and the user-key flag)", lambda: api("PATCH", f"track/{T[1]}", {"key": "Am"}))
undo_redo("edit tags", lambda: api("PATCH", f"track/{T[2]}", {"tags": ["new", "tags"]}))
undo_redo("edit cues", lambda: api("PATCH", f"track/{T[3]}", {"cue_list": [{"kind": "hot", "num": 2, "start_ms": 1234}, {"kind": "memory", "start_ms": 99}]}))
undo_redo("bulk rating + colour", lambda: api("POST", "tracks/bulk", {"ids": T[:10], "set": {"rating": 5, "color": 3}}))
undo_redo("bulk add tag", lambda: api("POST", "tracks/bulk", {"ids": T[5:15], "set": {}, "add_tag": "festival"}))
undo_redo("new playlist with songs", lambda: api("POST", "playlists", {"name": "Fresh", "ids": T[:5]}))
undo_redo("new folder", lambda: api("POST", "playlists", {"name": "Crates", "folder": True}))
undo_redo("rename playlist", lambda: api("PATCH", f"playlists/{P[2]}", {"name": "Renamed list"}))
undo_redo("move playlist into a folder", lambda: api("PATCH", f"playlists/{P[3]}", {"parent_id": folder}))
undo_redo("smart rules", lambda: api("PATCH", f"playlists/{P[3]}", {"smart": {"all": [{"f": "bpm", "op": ">", "v": 124}]}}))
undo_redo("delete playlist", lambda: api("DELETE", f"playlists/{P[2]}"))
undo_redo("delete folder with a folder and playlists inside", lambda: api("DELETE", f"playlists/{folder}"))
undo_redo("add songs to playlist", lambda: api("POST", f"playlists/{P[2]}/tracks", {"ids": T[30:35], "at": 3}))
undo_redo("reorder playlist", lambda: api("PUT", f"playlists/{P[2]}/tracks", {"ids": list(reversed([r[0] for r in con.execute("select track_id from playlist_tracks where playlist_id=? order by pos", (P[2],))]))}))
undo_redo("remove songs from playlist", lambda: api("DELETE", f"playlists/{P[2]}/tracks", {"ids": [r[0] for r in con.execute("select track_id from playlist_tracks where playlist_id=? order by pos limit 4", (P[2],))]}))
from PIL import Image
import io
img = io.BytesIO(); Image.new("RGB", (64, 64), (10, 200, 30)).save(img, "PNG")
import base64
undo_redo("set artwork (pasted picture)", lambda: api("POST", "artwork", {"ids": T[:3], "image": "data:image/png;base64," + base64.b64encode(img.getvalue()).decode()}))
pic = TMP / "cover.png"; pic.write_bytes(img.getvalue())
undo_redo("set artwork (dropped file)", lambda: api("POST", "artwork", {"ids": [T[4]], "path": str(pic)}))
undo_redo("no cover", lambda: api("POST", "artwork", {"ids": [T[5]], "none": True}))
check("artwork: a non-picture is refused plainly", "error" in api("POST", "artwork", {"ids": [T[5]], "path": str(music / "song01.mp3")}))
undo_redo("delete tracks (library only)", lambda: api("POST", "tracks/remove", {"ids": T[6:12]}))
undo_redo("delete tracks + files to the Trash", lambda: api("POST", "tracks/remove", {"ids": T[12:14], "trash_files": True}))
check("trashed files are back after undo", (music / "song12.mp3").exists() and (music / "song13.mp3").exists())
# the toast's own Undo button and the history stay in step
r = api("POST", "tracks/remove", {"ids": T[20:22]})
api("POST", "tracks/undo", {"token": r["undo"]})
h = api("GET", "history")
check("toast undo moves the step to redo", h["redo"].startswith("Delete 2"), h)
api("POST", "history/redo", {})
check("redo after toast undo deletes again", con.execute("select count(*) from tracks where id in (?,?)", (T[20], T[21])).fetchone()[0] == 0)
api("POST", "history/undo", {})
check("…and undo restores", con.execute("select count(*) from tracks where id in (?,?)", (T[20], T[21])).fetchone()[0] == 2)
check("nothing to redo after a new edit", (api("PATCH", f"track/{T[0]}", {"comment": "x"}) and not api("GET", "history")["can_redo"]))
api("POST", "history/undo", {})

# random sequences: many edits, then undo everything -> start; redo everything -> end
def random_edit():
    pls = [r[0] for r in con.execute("select id from playlists where is_folder=0")]
    live = [r[0] for r in con.execute("select id from tracks")]
    k = rng.randrange(9)
    if k == 0: api("PATCH", f"track/{rng.choice(live)}", {"title": f"T{rng.random():.4f}", "bpm": rng.choice([120, 124.5, 128])})
    elif k == 1: api("POST", "tracks/bulk", {"ids": rng.sample(live, 5), "set": {"rating": rng.randrange(6)}})
    elif k == 2: api("POST", f"playlists/{rng.choice(pls)}/tracks", {"ids": rng.sample(live, 3)})
    elif k == 3 and pls: p = rng.choice(pls); cur = [r[0] for r in con.execute("select track_id from playlist_tracks where playlist_id=? order by pos", (p,))]; rng.shuffle(cur); api("PUT", f"playlists/{p}/tracks", {"ids": cur})
    elif k == 4: api("POST", "playlists", {"name": f"P{rng.random():.3f}", "ids": rng.sample(live, 4), "parent_id": rng.choice([0, folder])})
    elif k == 5 and len(pls) > 2: api("DELETE", f"playlists/{rng.choice(pls)}")
    elif k == 6: api("POST", "tracks/remove", {"ids": rng.sample(live, 2)})
    elif k == 7: api("PATCH", f"track/{rng.choice(live)}", {"tags": [f"t{rng.randrange(5)}"], "cue_list": [{"kind": "hot", "num": 1, "start_ms": rng.randrange(9999)}]})
    else: api("PATCH", f"playlists/{rng.choice(pls)}", {"name": f"N{rng.random():.3f}"})
for rnd in range(6):
    start = fresh()
    n0 = api("GET", "history")["steps"]
    for _ in range(25):
        random_edit()
    end = fresh()
    steps = api("GET", "history")["steps"] - n0
    for _ in range(steps):
        api("POST", "history/undo", {})
    check(f"random {rnd}: undo all returns to the start", fresh() == start, [k for k in start if start[k] != fresh()[k]])
    for _ in range(steps):
        api("POST", "history/redo", {})
    check(f"random {rnd}: redo all returns to the end", fresh() == end, [k for k in end if end[k] != fresh()[k]])
    for _ in range(steps):
        api("POST", "history/undo", {})
check("history: back at the very first library", fresh() == S0, [k for k in S0 if S0[k] != fresh()[k]])

# ------------------------------------------------------------------ complete backup + restore
bdir = TMP / "Backups"
j = wait(api("POST", "backup/full", {"folder": str(bdir), "ui_prefs": {"bp_theme": "light", "bp_cdj_colorway": "blue", "not_ours": "x"}})["job"])
check("backup made", j["state"] == "done", j.get("message"))
arch = pathlib.Path(j["result"]["path"])
with zipfile.ZipFile(arch) as z:
    names = set(z.namelist())
    ui = json.loads(z.read("ui.json"))
check("backup holds library, analysis, artwork, settings", {"manifest.json", "library.db", "ui.json"} <= names and any(n.startswith("anlz/") for n in names) and any(n.startswith("artcache/") for n in names) and any(n.startswith("covers/") for n in names), sorted(names)[:8])
check("backup holds every analysis file", sum(1 for n in names if n.startswith("anlz/")) == 80)
check("no music files in the backup", not any(n.endswith(".mp3") for n in names))
check("only the app's own preferences are kept", ui == {"bp_theme": "light", "bp_cdj_colorway": "blue"}, ui)
lst = api("GET", "full-backups?folder=" + urllib.parse.quote(str(bdir)))
check("backup listed with its counts", lst["backups"] and lst["backups"][0]["counts"]["tracks"] == 40 and lst["backups"][0]["has"]["analysis"], lst)
B0 = fresh()
anlz_before = {p.relative_to(db.HOME): p.read_bytes() for p in (db.HOME / "anlz").rglob("*") if p.is_file()}

def damage():
    api("DELETE", f"playlists/{folder}")
    api("PATCH", f"track/{T[0]}", {"title": "Changed after backup"})
    api("POST", "tracks/remove", {"ids": T[30:33]})
    shutil.rmtree(db.HOME / "anlz" / str(T[1]))
    (db.HOME / "anlz" / str(T[2]) / "ANLZ0000.DAT").write_bytes(b"changed")
    db.set_setting(con, "dj_name_test", "Someone else")
    shutil.rmtree(db.HOME / "artcache" / "abc123")
def anlz_now():
    return {p.relative_to(db.HOME): p.read_bytes() for p in (db.HOME / "anlz").rglob("*") if p.is_file()}

damage()
D = fresh(); anlz_d = anlz_now()
j = wait(api("POST", "backup/restore", {"path": str(arch), "parts": ["analysis"]})["job"])
check("restore analysis only: done", j["state"] == "done", j.get("message"))
check("restore analysis only: analysis back", anlz_now() == anlz_before)
check("restore analysis only: library untouched", fresh() == D)
check("restore analysis only: replaced folders kept aside", j["result"]["safety"] and (pathlib.Path(j["result"]["safety"]) / "anlz" / str(T[2]) / "ANLZ0000.DAT").read_bytes() == b"changed")
j = wait(api("POST", "backup/restore", {"path": str(arch), "parts": ["library"]})["job"])
check("restore library only: done", j["state"] == "done" and j["result"]["receipt"]["ok"], j.get("message") or j["result"]["receipt"])
check("restore library only: tracks, playlists, folders, cues, tags back", fresh() == B0, [k for k in B0 if B0[k] != fresh()[k]])
check("restore library only: settings untouched", db.get_setting(con, "dj_name_test") == "Someone else")
check("restore library only: snapshot of the library before it", any(s["reason"] == "before-full-restore" for s in api("GET", "snapshots")))
j = wait(api("POST", "backup/restore", {"path": str(arch), "parts": ["settings"]})["job"])
con.rollback()
check("restore settings: back", db.get_setting(con, "dj_name_test") == "DJ Test")
check("restore settings: the window's preferences handed back", j["result"]["ui_prefs"] == {"bp_theme": "light", "bp_cdj_colorway": "blue"})
j = wait(api("POST", "backup/restore", {"path": str(arch), "parts": ["artwork"]})["job"])
check("restore artwork: back", (db.HOME / "artcache" / "abc123" / "a0.jpg").read_bytes() == b"\xff\xd8jpeg")
damage()
j = wait(api("POST", "backup/restore", {"path": str(arch)})["job"])
check("restore everything: library", fresh() == B0)
check("restore everything: analysis", anlz_now() == anlz_before)
con.rollback()
check("restore everything: settings", db.get_setting(con, "dj_name_test") == "DJ Test")
check("restore everything: receipt passes", j["result"]["receipt"]["ok"], j["result"]["receipt"])
check("restore clears the undo history", not api("GET", "history")["can_undo"])
# a backup from another library folder: analysis paths are pointed at this one
moved = TMP / "moved.zip"
with zipfile.ZipFile(arch) as zi, zipfile.ZipFile(moved, "w") as zo:
    for it in zi.infolist():
        data = zi.read(it)
        if it.filename == "manifest.json":
            m = json.loads(data); m["home"] = "/Users/someone/Library/Application Support/BoothProof"; data = json.dumps(m).encode()
        if it.filename == "library.db":
            f = TMP / "x.db"; f.write_bytes(data); c2 = sqlite3.connect(str(f))
            c2.execute("update tracks set anlz = replace(anlz, ?, ?)", (str(db.HOME), "/Users/someone/Library/Application Support/BoothProof")); c2.commit(); c2.close(); data = f.read_bytes()
        zo.writestr(it, data)
j = wait(api("POST", "backup/restore", {"path": str(moved), "parts": ["library"]})["job"])
check("backup from another Mac: analysis paths point here", all(r[0].startswith(str(db.HOME)) for r in con.execute("select anlz from tracks")) and j["result"]["missing_analysis"] == 0, j["result"].get("missing_analysis"))
bad = TMP / "bad.zip"; bad.write_bytes(b"PK\x03\x04 not really")
check("a file that isn't a backup is refused", "error" in api("POST", "backup/restore", {"path": str(bad)}))
junk = TMP / "junk.zip"
with zipfile.ZipFile(junk, "w") as z: z.writestr("manifest.json", "{}")
check("a zip that isn't a SpinList backup is refused", "error" in api("POST", "backup/restore", {"path": str(junk)}))
evil = TMP / "evil.zip"
with zipfile.ZipFile(arch) as zi, zipfile.ZipFile(evil, "w") as zo:
    for it in zi.infolist():
        zo.writestr(it, zi.read(it))
    zo.writestr("anlz/../../escaped.txt", "x")
j = wait(api("POST", "backup/restore", {"path": str(evil), "parts": ["analysis"]})["job"])
check("paths that climb out of the library folder are ignored", not (db.HOME.parent / "escaped.txt").exists() and not (db.HOME / "escaped.txt").exists())
srv.shutdown()
print(f"parity safety test: {ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
