"""A BPM or energy the person typed in is never overwritten by analysis (1.1.2), the same rule as a typed key (key_user):
server.update_track marks bpm_user / energy_user, and every analysis store (store_summary, analyze_and_store's SQL, the Serato
store, the energy pass) keeps the typed value; the other fields still take the analysis. Runs in a temp library (safe_home)."""
import json, pathlib, sys
sys.dont_write_bytecode = True
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent))
import safe_home
TMP = safe_home.use_temp_home("sl_userfields_")
from cratedeck import db
safe_home.verify(db)
from cratedeck import analyze as A, energy, history, server

con = db.connect()
fails = []
def check(name, got, want):
    print(("ok   " if got == want else "FAIL ") + f"{name}: {got} (want {want})")
    if got != want:
        fails.append(name)
def add(path, **kw):
    con.execute("insert into tracks(path, title, analyzed) values(?,?,0)", (path, path))
    tid = con.execute("select id from tracks where path=?", (path,)).fetchone()[0]
    if kw:
        con.execute("update tracks set " + ",".join(f"{k}=?" for k in kw) + " where id=?", (*kw.values(), tid))
    return tid
def row(tid):
    return dict(con.execute("select bpm, bpm_user, energy, energy_user, key, key_user from tracks where id=?", (tid,)).fetchone())
def analysed(tid, ver=A.ANALYSIS_VERSION):
    A.store_summary(con, tid, dict(bpm=128.0, key="3B", energy=5, anlz="", duration=200.0, feat="{}", ver=ver))

# 1 typed BPM and energy are marked and survive an analysis, and a later one with a higher version (the re-analysis after a bump)
t1 = add("/m/typed.wav", bpm=120.0, energy=3)
server.update_track(con, t1, {"bpm": 131, "energy": 8})
check("typed BPM / energy marked", (row(t1)["bpm_user"], row(t1)["energy_user"]), (1, 1))
analysed(t1)
check("typed BPM and energy kept after analysis, key taken from it", (row(t1)["bpm"], row(t1)["energy"], row(t1)["key"]), (131.0, 8, "3B"))
analysed(t1, ver=A.ANALYSIS_VERSION + 1)
check("kept after a re-analysis with a raised ANALYSIS_VERSION", (row(t1)["bpm"], row(t1)["energy"]), (131.0, 8))
check("the version was still recorded", con.execute("select analysis_ver from tracks where id=?", (t1,)).fetchone()[0], A.ANALYSIS_VERSION + 1)

# 2 a track without typed values takes the analysis
t2 = add("/m/plain.wav", bpm=120.0, energy=3)
analysed(t2)
check("untyped BPM / energy follow the analysis", (row(t2)["bpm"], row(t2)["energy"], row(t2)["bpm_user"], row(t2)["energy_user"]), (128.0, 5, 0, 0))

# 3 typing only one of them protects only that one
t3 = add("/m/one.wav", bpm=120.0, energy=3)
server.update_track(con, t3, {"energy": 9})
analysed(t3)
check("typed energy kept, BPM follows the analysis", (row(t3)["bpm"], row(t3)["energy"]), (128.0, 9))

# 4 the bulk edit goes through update_track too: flags set
t4 = add("/m/bulk.wav")
server.update_track(con, t4, {"bpm": 124})
check("bulk edits (update_track) mark bpm_user", row(t4)["bpm_user"], 1)

# 5 the energy pass (energy.rate_all) keeps a typed energy: same SQL guard
con.execute("update tracks set energy=case when coalesce(energy_user,0)=1 then energy else ? end where id=?", (4, t1))
con.execute("update tracks set energy=case when coalesce(energy_user,0)=1 then energy else ? end where id=?", (4, t2))
check("energy-pass guard keeps the typed value and rates the other", (row(t1)["energy"], row(t2)["energy"]), (8, 4))
check("the guard is the one the energy pass uses", "coalesce(energy_user,0)=1 then energy else ? end" in pathlib.Path(energy.__file__).read_text(), True)

# 6 history treats the flags like key_user (undo restores the flag with the value)
lab, scope, _ = history.plan_request(con, "PATCH", ["api", "track", str(t1)], {"bpm": 130, "energy": 7})
check("history scope carries the flags with the typed columns", sorted(scope["track_cols"][t1]), ["bpm", "bpm_user", "energy", "energy_user"])
check("the undo label names the fields, not the flags", "user" in lab.lower(), False)
lab, scope, _ = history.plan_request(con, "PATCH", ["api", "tracks", "bulk"], {"ids": [t1, t2], "set": {"energy": 6}})
check("bulk scope carries energy_user", sorted(scope["track_cols"][t2]), ["energy", "energy_user"])

# 7 a library from before the flags existed (1.1.1): what was typed in is marked at migration from the evidence left behind
import struct
from cratedeck import anlz
for c in ("bpm_user", "energy_user"):
    con.execute(f"alter table tracks drop column {c}")
con.commit()
def own_files(tid, grid_bpm):
    d = pathlib.Path(db.HOME) / "anlz" / str(tid); d.mkdir(parents=True, exist_ok=True)
    res = dict(bpm=grid_bpm, beats_ms=[i * 60000.0 / grid_bpm for i in range(300)], downbeat_phase=0)
    hdr = b"PMAI" + struct.pack(">II", 28, 0) + struct.pack(">IIII", 1, 0x10000, 0x10000, 0)
    (d / "ANLZ0000.DAT").write_bytes(anlz.build(hdr, [anlz.ppth_chunk(A.PLACEHOLDER), A.grid_chunks(res)[0]]))
    con.execute("update tracks set anlz=?, analyzed=1 where id=?", (str(d), tid))
t5 = add("/m/old_typed.wav", bpm=131.0, energy=2, feat=json.dumps({"energy_auto": 8})); own_files(t5, 127.0)       # typed 131 over a 127 grid, energy 2 over the pass's 8
t6 = add("/m/old_plain.wav", bpm=127.0, energy=8, feat=json.dumps({"energy_auto": 8})); own_files(t6, 127.0)       # untouched
t7 = add("/m/old_unrated.wav", bpm=127.5, energy=5, feat="{}"); own_files(t7, 127.66)                             # 0.5-step BPM of an old analysis; energy never rated by the pass (1.1.1: no energy_auto)
t8 = add("/m/old_rb.wav", bpm=131.0, energy=5, feat="{}", rb_id="77")                                             # Rekordbox's: no own files, left alone
t9 = add("/m/old111_typed.wav", bpm=127.0, energy=2, feat=json.dumps({"bpm": 127.0}))                           # 1.1.1 library: energy typed in, no energy_auto anywhere
t10 = add("/m/old111_nofeat.wav", bpm=127.0, energy=9, feat=None)                                                 # 1.1.1 library: energy, no feature record at all
con.commit(); con.close()
con = db.connect()                                                                                                   # the 1.1.2 migration runs here
check("migration adds the flags", {r[1] for r in con.execute("pragma table_info(tracks)")} >= {"bpm_user", "energy_user"}, True)
check("typed BPM and energy from before 1.1.2 are marked", (row(t5)["bpm_user"], row(t5)["energy_user"]), (1, 1))
check("an untouched track is not marked", (row(t6)["bpm_user"], row(t6)["energy_user"]), (0, 0))
check("a 0.5-step BPM of an older analysis is not mistaken for a typed one; an energy with no energy_auto evidence (1.1.1) is kept", (row(t7)["bpm_user"], row(t7)["energy_user"]), (0, 1))
check("a Rekordbox track's BPM is left alone; its stored energy has no energy_auto evidence, so it is kept", (row(t8)["bpm_user"], row(t8)["energy_user"]), (0, 1))
check("1.1.1 energies without energy_auto are all kept (typed ones can never be lost)", (row(t9)["energy_user"], row(t10)["energy_user"]), (1, 1))
analysed(t5, ver=A.ANALYSIS_VERSION + 1); analysed(t6, ver=A.ANALYSIS_VERSION + 1); analysed(t9, ver=A.ANALYSIS_VERSION + 1); analysed(t10, ver=A.ANALYSIS_VERSION + 1)
check("a typed 1.1.1 energy survives re-analysis", (row(t9)["energy"], row(t10)["energy"]), (2, 9))
check("after the version bump the old typed values survive and the untouched track follows the analysis",
      (row(t5)["bpm"], row(t5)["energy"], row(t6)["bpm"], row(t6)["energy"]), (131.0, 2, 128.0, 5))

print(f"{len(fails)} failures" if fails else "user fields test OK")
sys.exit(1 if fails else 0)
