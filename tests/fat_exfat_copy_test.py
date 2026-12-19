"""Export onto FAT32 and exFAT sticks when SpinList's own resource files carry macOS file flags (Dec 18, 2026).

shutil.copy2 copies BSD file flags. A file macOS keeps compressed (UF_COMPRESSED, 0x20) or tracks for document versions (UF_TRACKED,
0x40, common for files under ~/Desktop and ~/Documents) makes FAT32 and exFAT refuse the copy with OSError 22. The exporter copies
exportExt.pdb and the *SETTING.DAT files from cratedeck/resources onto the stick, so with flagged resources every export failed.
This test makes flagged copies of the resources (exportExt.pdb compressed with ditto, the .DAT files marked UF_TRACKED), points the
exporter at them, and runs two real exports each to a throwaway FAT32 image and a throwaway exFAT image.
Run: .venv/bin/python tests/fat_exfat_copy_test.py"""
import os, pathlib, plistlib, shutil, subprocess, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home
TMP = safe_home.use_temp_home("sl_fatcopy_")
os.environ["BOOTHPROOF_NO_REVEAL"] = "1"
from cratedeck import db, exporter

UF_COMPRESSED, UF_TRACKED = 0x20, 0x40
ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1; print("ok  ", name, flush=True)
    else: fail += 1; print("FAIL:", name, extra, flush=True)


def rd(p):
    try: return pathlib.Path(p).read_bytes()
    except OSError: return None


def image(name, fs, args):
    assert name not in ("USB", "SNEAKYB") and not os.path.exists(f"/Volumes/{name}")
    dmg = TMP / f"{name}.sparseimage"
    subprocess.run(["hdiutil", "create", "-type", "SPARSE", "-size", "600m", "-fs", fs, "-fsargs", args, "-volname", name, "-o", str(TMP / name)],
                   check=True, capture_output=True)
    out = subprocess.run(["hdiutil", "attach", "-nobrowse", "-plist", str(dmg)], check=True, capture_output=True).stdout
    return next(e["mount-point"] for e in plistlib.loads(out)["system-entities"] if e.get("mount-point"))


def main():
    safe_home.verify(db)
    res = TMP / "resources"
    shutil.copytree(exporter.RES, res)
    os.remove(res / "exportExt.pdb")
    subprocess.run(["ditto", "--hfsCompression", str(exporter.RES / "exportExt.pdb"), str(res / "exportExt.pdb")], check=True)
    if not os.stat(res / "exportExt.pdb").st_flags & UF_COMPRESSED:      # ditto does not always compress; then mark it tracked instead
        os.chflags(res / "exportExt.pdb", os.stat(res / "exportExt.pdb").st_flags | UF_TRACKED)
    for n in ("DEVSETTING.DAT", "DJMMYSETTING.DAT", "MYSETTING.DAT", "MYSETTING2.DAT"):
        os.chflags(res / n, os.stat(res / n).st_flags | UF_TRACKED)
    flagged = [n for n in ("exportExt.pdb", "DEVSETTING.DAT") if os.stat(res / n).st_flags & (UF_COMPRESSED | UF_TRACKED)]
    check("the test resources carry the flags (compressed or tracked)", len(flagged) == 2,
          {n: os.stat(res / n).st_flags for n in ("exportExt.pdb", "DEVSETTING.DAT")})
    exporter.RES = res
    con = db.connect()
    music = TMP / "music"; music.mkdir()
    for k in range(3):
        f = music / f"Track {k}.mp3"; f.write_bytes(b"ID3" + bytes([k]) * 200)
        con.execute("insert into tracks(path,title,artist,album,size,missing,bpm,key,duration,file_type) values(?,?,?,?,?,0,124,'8A',300,1)",
                    (str(f), f"Track {k}", "Artist", "Album", f.stat().st_size))
    ids = [r[0] for r in con.execute("select id from tracks order by id")]
    pl = con.execute("insert into playlists(parent_id,name,is_folder,seq) values(0,'Set',0,1)").lastrowid
    con.executemany("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", [(pl, t, i) for i, t in enumerate(ids)])
    con.commit()
    mounts = []
    try:
        for name, fs, args in (("SLFATCP", "MS-DOS FAT32", "-c 8"), ("SLEXFCP", "ExFAT", "-b 4096")):
            mp = image(name, fs, args); mounts.append(mp)
            if flagged:
                try:
                    shutil.copy2(res / flagged[0], pathlib.Path(mp) / "probe.bin"); old = "copy2 works here"
                except OSError as e:
                    old = f"copy2 fails here (errno {e.errno}): the old code would have failed"
                print(f"{fs}: {old}", flush=True)
                try: os.remove(pathlib.Path(mp) / "probe.bin")
                except OSError: pass
            for rnd in (1, 2):                                    # the second export takes the backup path (old database copied aside)
                try:
                    exporter.export(con, mp, track_ids=ids, playlist_ids=[pl])
                    err = None
                except Exception as e:
                    err = repr(e)
                check(f"{fs}: export {rnd} finishes", err is None, err)
            rb = pathlib.Path(mp) / "PIONEER" / "rekordbox"
            check(f"{fs}: exportExt.pdb on the stick, same bytes", rd(rb / "exportExt.pdb") == rd(exporter.RES / "exportExt.pdb"))
            for n in ("DEVSETTING.DAT", "DJMMYSETTING.DAT", "MYSETTING.DAT", "MYSETTING2.DAT"):
                check(f"{fs}: {n} on the stick, same bytes", rd(pathlib.Path(mp) / "PIONEER" / n) == rd(exporter.RES / n))
            check(f"{fs}: export.pdb and exportLibrary.db written", bool(rd(rb / "export.pdb")) and bool(rd(rb / "exportLibrary.db")))
            check(f"{fs}: a backup of the first database was kept", (pathlib.Path(mp) / "PIONEER").is_dir() and any(p.name.startswith("rekordbox.backup-") for p in (pathlib.Path(mp) / "PIONEER").iterdir()))
    finally:
        for mp in mounts:
            subprocess.run(["hdiutil", "detach", mp, "-force"], capture_output=True)
    print(f"\nFAT32/exFAT copy test: {ok} ok, {fail} failed")
    return fail


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
