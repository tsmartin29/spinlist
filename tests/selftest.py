"""Self-test that needs no USB: synthetic library -> export -> parse back with both parsers."""
import os, pathlib, shutil, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent)); sys.path.insert(0, str(pathlib.Path(__file__).parent))
tmp = tempfile.mkdtemp(); os.environ["CRATEDECK_HOME"] = tmp + "/home"
from cratedeck import db, exporter, onelib, anlz, pdb_write
from cratedeck.pdb import Pdb
import kaitai_check
con = db.connect()
for i in range(1, 41):
    con.execute("insert into tracks(path,title,artist,album,genre,bpm,key,duration,sample_rate,bit_depth,file_type,size,bitrate,date_added,analyzed,created,updated) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"/tmp/x{i}.wav", f"Tïtle {i}", f"Artist {i % 7}", f"Album {i % 5}", "House", 120 + i % 10, f"{i % 12 + 1}A", 300 + i, 44100, 16, 11, 1000, 1411, "2026-01-01", 0, 0, 0))
con.execute("insert into playlists(name,seq) values('Test',1)")
for i in range(1, 41): con.execute("insert into playlist_tracks values(1,?,?)", (i, i))
con.commit()
usb = pathlib.Path(tmp) / "usb"; usb.mkdir()
for i in range(1, 41): pathlib.Path(f"/tmp/x{i}.wav").write_bytes(b"RIFF")
r = exporter.export(con, usb, playlist_ids=[1], copy_audio=False, artwork=False)
p = Pdb(str(usb / "PIONEER/rekordbox/export.pdb"))
assert len(p.tracks()) == 40 and len(p.entries()) == 40 and p.tracks()[0]["title"] == "Tïtle 1"
counts, errs, n = kaitai_check.check(str(usb / "PIONEER/rekordbox/export.pdb"))
assert n == 0 and counts["tracks"] == 40, (counts, errs)
o = onelib.read_all(usb / "PIONEER/rekordbox/exportLibrary.db")
assert len(o["content"]) == 40 and len(o["playlist_content"]) == 40
print("selftest OK:", counts["tracks"], "tracks; PDB parses with independent Kaitai spec; OneLibrary readable")
shutil.rmtree(tmp); [os.remove(f"/tmp/x{i}.wav") for i in range(1, 41)]
