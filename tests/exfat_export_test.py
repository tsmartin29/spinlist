"""Exporting to exFAT sticks. On exFAT, macOS keeps a "._name" AppleDouble companion next to each file and deletes or moves it
together with its main file. This test fakes that behaviour on the Mac's own disk and checks that:
  - clearing a leftover staging folder and swapping the new database in never trip over a companion that vanished,
  - the old database stays in place (and is put back) if anything fails before or during the swap,
  - a stick whose export.pdb is gone but has a backup is refused (never read as empty) until the backup is restored,
  - songs kept on the stick export fine while their library original sits on a drive that isn't plugged in.
Uses a throwaway library and folders only. Run: .venv/bin/python tests/exfat_export_test.py"""
import os, pathlib, shutil, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
os.environ["CRATEDECK_HOME"] = tempfile.mkdtemp(prefix="bp_exfat_home_")
import autocue_test as T
from cratedeck import analyze, db, exporter, newtracks, server, usbadd

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)

def raises(exc, fn, *a, **kw):
    try:
        fn(*a, **kw)
    except exc as e:
        return e
    return None

# ------------------------------------------------------------------ fake exFAT: "._" companions follow their main file
_unlink, _replace, _rename = os.unlink, os.replace, os.rename
EXFAT = {"on": False}

def _companion(path, dir_fd=None):
    head, tail = os.path.split(os.fsdecode(path))
    return None if tail.startswith("._") else os.path.join(head, "._" + tail)

def fake_unlink(path, *, dir_fd=None):
    _unlink(path, dir_fd=dir_fd)
    c = _companion(path) if EXFAT["on"] else None
    if c:
        try: _unlink(c, dir_fd=dir_fd)
        except FileNotFoundError: pass

def fake_replace(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
    _replace(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
    cs, cd = (_companion(src), _companion(dst)) if EXFAT["on"] else (None, None)
    if cs and cd:
        try: _replace(cs, cd, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
        except FileNotFoundError: pass

os.unlink = os.remove = fake_unlink
os.replace = os.rename = fake_replace
def companions(folder):
    for f in list(pathlib.Path(folder).rglob("*")):
        if f.is_file() and not f.name.startswith("._"):
            (f.parent / ("._" + f.name)).write_bytes(b"\x00\x05\x16\x07AppleDouble")

# ------------------------------------------------------------------ the fake really reproduces tonight's crash
EXFAT["on"] = True
tmp = pathlib.Path(tempfile.mkdtemp(prefix="bp_exfat_"))
reproduced = False
for attempt in range(5):
    junk = tmp / f"junk{attempt}" / "rekordbox"; junk.mkdir(parents=True)
    for i in range(30): (junk / f"f{i}.bin").write_bytes(b"x")
    companions(junk.parent)
    try:
        shutil.rmtree(junk.parent)
    except FileNotFoundError:
        reproduced = True
        break
check("fake exFAT reproduces the rmtree FileNotFoundError", reproduced)
for attempt in range(5):
    junk = tmp / f"junkb{attempt}" / "rekordbox"; junk.mkdir(parents=True, exist_ok=True)
    for i in range(30): (junk / f"f{i}.bin").write_bytes(b"x")
    companions(junk.parent)
    exporter._remove_tree(junk.parent)
    check("tolerant cleanup removes the whole tree", not junk.parent.exists())
exporter._remove_tree(tmp / "never-existed")                 # nothing there: nothing to do, no error
sw = tmp / "swap"; sw.mkdir(); (tmp / "rb").mkdir()
(sw / "export.pdb").write_bytes(b"1"); companions(sw)
check("fake exFAT reproduces the swap-loop crash", raises(FileNotFoundError, lambda: [
    os.replace(f, tmp / "rb" / f.name) for f in sorted(sw.iterdir(), key=lambda f: f.name.startswith("._"))]) is not None)

# ------------------------------------------------------------------ a library and a stick
stick = tmp / "SNEAKYB"; (stick / "Music").mkdir(parents=True); mac = tmp / "mac"; mac.mkdir()
con = db.connect()
def add(path, title):
    x, _ = T.make(126, .2, [("intro", 4), ("groove", 4)], 1); T.wav(path, x)
    con.execute("insert into tracks(path,title,artist,size,missing,bpm,key,duration) values(?,?,?,?,0,126,'8A',60)", (str(path), title, "A", path.stat().st_size))
    return con.execute("select last_insert_rowid()").fetchone()[0]
a = add(stick / "Music" / "a.wav", "on the stick"); b = add(mac / "b.wav", "mac b"); c = add(mac / "c.wav", "mac c"); d = add(mac / "d.wav", "mac d")
con.commit()
for tid in (a, b, c, d):
    analyze.analyze_and_store(con, tid, db.HOME)
S = str(stick); RB = stick / "PIONEER" / "rekordbox"
def on_stick(): return newtracks.stick_state(con, S)["stick_tracks"]

check("fresh stick (no database, no backups) reads as empty", on_stick() == 0)
r = usbadd.add(con, S, [a, b], [])
check("first export", r["verify"]["ok"] and on_stick() == 2, r)

# leftover staging from an interrupted export, full of companions, and companions next to the live database
st = stick / ".cratedeck_staging" / "rekordbox"; st.mkdir(parents=True)
for n in exporter.DB_FILES: (st / n).write_bytes(b"half-written")
companions(stick / ".cratedeck_staging"); companions(RB)
r = usbadd.add(con, S, [c], [])
check("export over leftover staging + companions works", r["verify"]["ok"] and on_stick() == 3, r)
check("staging folder cleaned up", not (stick / ".cratedeck_staging").exists())
check("every database file is in place", all((RB / n).is_file() and (RB / n).stat().st_size > 100 for n in exporter.DB_FILES))
check("companions moved with their files, none left dangling in staging", not list(stick.glob(".cratedeck_staging/**/._*")))

# ------------------------------------------------------------------ a failure during the swap leaves (or puts back) the old database
before = {n: (RB / n).read_bytes() for n in exporter.DB_FILES}
real_replace = os.replace
def fail_on_pdb(src, dst, **kw):
    if pathlib.Path(dst).name == "export.pdb" and ".cratedeck_staging" in str(src):
        raise OSError(5, "Input/output error (stick pulled out)")
    return real_replace(src, dst, **kw)
os.replace = fail_on_pdb
e = raises(OSError, usbadd.add, con, S, [d], [])
os.replace = real_replace
check("swap failure is reported", e is not None)
check("old export.pdb still in place after a failed swap", (RB / "export.pdb").read_bytes() == before["export.pdb"])
check("files already swapped are put back from the backup", all((RB / n).read_bytes() == before[n] for n in exporter.DB_FILES))
check("stick still reads as before", on_stick() == 3)

# a database that doesn't read back never replaces the old one
real_asm = exporter.pdb_write.assemble_pdb
exporter.pdb_write.assemble_pdb = lambda m: real_asm(dict(m, tracks=m["tracks"][:-1]))
e = raises(RuntimeError, usbadd.add, con, S, [d], [])
exporter.pdb_write.assemble_pdb = real_asm
check("short database is refused before the swap", e is not None and "nothing on the USB was changed" in str(e), e)
check("old database untouched by the refused export", all((RB / n).read_bytes() == before[n] for n in exporter.DB_FILES))

# ------------------------------------------------------------------ export.pdb gone (tonight's state): refuse, offer restore
(RB / "export.pdb").unlink()
check("missing database with a backup is not read as empty", isinstance(raises(Exception, newtracks.stick_state, con, S), exporter.DatabaseMissing))
e = raises(exporter.DatabaseMissing, usbadd.add, con, S, [d], [])
check("add refuses", e is not None and e.backup.startswith("rekordbox.backup-") and "Restore" in str(e), e)
check("add-plan refuses", raises(exporter.DatabaseMissing, usbadd.plan, con, S, [d], []) is not None)
check("one-click new-tracks export refuses", raises(exporter.DatabaseMissing, newtracks.smart_export, con, S, []) is not None)
check("refusal wrote no database", not (RB / "export.pdb").exists())
n_pl = con.execute("select count(*) from playlists").fetchone()[0]
check("refusal created no playlists", n_pl == 0, n_pl)

# the job runner shows it as a plain message with the backup to restore, and files no crash report
import time
jid = server.start_job("export", lambda c_, p: usbadd.add(c_, S, [d], []))
while server.JOBS[jid]["state"] == "running": time.sleep(.05)
j = server.JOBS[jid]
check("job reports the restore offer", j["state"] == "error" and j.get("restore_backup") == e.backup and j.get("target") == S, j)
check("refusal is not logged as a crash", not list((db.HOME / "crashes").glob("*.json")) if (db.HOME / "crashes").exists() else True)

# restore even when the whole rekordbox folder is gone, then everything is back and the add keeps it all
exporter._remove_tree(RB)
restored = exporter.restore(S, e.backup)
check("restore recreates the database", (RB / "export.pdb").is_file() and on_stick() == 3, restored)
r = usbadd.add(con, S, [d], [])
check("after restore, add keeps every song", r["verify"]["ok"] and on_stick() == 4 and r["kept"] == 3, r)

# restore() without a name picks the newest backup that actually holds a database
pio = stick / "PIONEER"
(pio / "rekordbox.backup-29990101-000000-10").mkdir()                       # newest by name but empty: skipped
newest = exporter.backups(S)[0]
check("backups ignore ones without export.pdb", newest.name != "rekordbox.backup-29990101-000000-10")
for n2 in ("rekordbox.backup-29990101-000000-2", "rekordbox.backup-29990101-000000-10", "rekordbox.backup-29990101-000000"):
    (pio / n2).mkdir(exist_ok=True); shutil.copy2(RB / "export.pdb", pio / n2 / "export.pdb")
check("backup order handles -2 vs -10", [x.name for x in exporter.backups(S)[:3]] ==
      ["rekordbox.backup-29990101-000000-10", "rekordbox.backup-29990101-000000-2", "rekordbox.backup-29990101-000000"])
for n2 in ("rekordbox.backup-29990101-000000-2", "rekordbox.backup-29990101-000000-10", "rekordbox.backup-29990101-000000"):
    exporter._remove_tree(pio / n2)

# ------------------------------------------------------------------ kept songs whose original is on a drive that isn't mounted
gone = "/Volumes/USB_NOT_MOUNTED_bp_test/Music/b.wav"
con.execute("update tracks set path=? where id=?", (gone, b)); con.commit()
r = usbadd.add(con, S, [], [])
check("inplace export with unmounted library source works", r["verify"]["ok"] and on_stick() == 4, r)
r = newtracks.smart_export(con, S, [])
check("one-click export with unmounted library source works", r["verify"]["ok"] and on_stick() == 4, r)
check("the stick's copy of the song is untouched", any(f.name == "b.wav" for f in (stick / "Contents").rglob("b.wav")))

# a NEW song whose file is gone is refused before anything on the stick changes
e5 = add(mac / "e.wav", "mac e"); con.commit(); analyze.analyze_and_store(con, e5, db.HOME)
before = (RB / "export.pdb").read_bytes()
(mac / "e.wav").unlink()
e = raises(FileNotFoundError, exporter.export, con, S, track_ids=[a, b, c, d, e5], mode="inplace",
           keep_paths={i: v["dev_path"] for i, v in newtracks.stick_state(con, S)["matched"].items()})
check("missing new song gives a plain error", e is not None and "Connect the drive" in str(e), e)
check("and leaves the database alone", (RB / "export.pdb").read_bytes() == before)

EXFAT["on"] = False
os.unlink, os.replace, os.rename = _unlink, _replace, _rename
os.remove = _unlink
shutil.rmtree(tmp, ignore_errors=True); shutil.rmtree(os.environ["CRATEDECK_HOME"], ignore_errors=True)
print(f"exFAT export test: {ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
