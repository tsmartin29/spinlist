"""Tiny throwaway SpinList server for the i18n screen tests: python i18n_server.py TREE HOME [--seed]
TREE = a folder holding a `cratedeck` package (the working tree, or a `git archive HEAD` copy); HOME = a temp library folder.
Seeds a small fake library (no audio files) when asked, then serves on a free port and prints `PORT <n>`. Never touches the real library."""
import json, os, pathlib, sys, threading
tree, home = sys.argv[1], sys.argv[2]
assert "Application Support" not in home, "refusing to use the real library"
os.environ["CRATEDECK_HOME"] = home
sys.path.insert(0, tree)
from cratedeck import db, server, usb

def _fake_volumes():        # the same two drives every run, whatever is plugged in (so the screens compare the same)
    base = dict(total=64_000_000_000, protocol="USB", removable=True, has_master=False, uuid=None, writable=True, whole_disk="disk9")
    return [dict(base, name="DJSTICK", path="/Volumes/DJSTICK", fs="exfat", fstype="exfat", free=3_400_000_000, used=60_600_000_000, has_pioneer=True),
            dict(base, name="BACKUP", path="/Volumes/BACKUP", fs="ms-dos fat32", fstype="msdos", free=21_000_000_000, used=43_000_000_000, has_pioneer=False)]
usb.volumes = _fake_volumes

def seed():
    con = db.connect()
    if con.execute("select count(*) from tracks").fetchone()[0]:
        return
    rows = [
        ("Midnight Express", "Ana Lucía", "Deep House", 122, "8A", 372, 7, 3, "2026-10-01"),
        ("Cold Water", "The Dials", "Techno", 128, "5A", 410, 8, 4, "2026-10-02"),
        ("Tarde de Sol", "Los Pájaros", "Latin House", 124, "11B", 355, 6, 5, "2026-10-03"),
        ("Break the Glass", "Rue Nine", "Breaks", 130, "3A", 298, 9, 0, "2026-10-04"),
        ("Slow Burn", "Kite & Co", "Disco", 118, "2B", 340, 5, 2, "2026-10-05"),
        ("Lost File", "Nobody", "House", 126, "", 300, 0, 0, "2026-10-06"),
        ("Loose End", "Kite & Co", "Disco", 116, "6A", 330, 0, 1, "2026-10-07"),
    ]
    for i, (title, artist, genre, bpm, key, dur, energy, rating, added) in enumerate(rows):
        con.execute("insert into tracks(path,title,artist,album,genre,bpm,key,duration,energy,rating,date_added,analyzed,missing,size,file_type) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
                    (f"/nonexistent/music/{i}.mp3", title, artist, "Album", genre, bpm, key, dur, energy, rating, added, 1 if key else 0, 1 if title == "Lost File" else 0, 5_000_000))
    ids = [r[0] for r in con.execute("select id from tracks order by id")]
    con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)", (ids[0], "hot", 1, 1500, -1, -1, ""))
    con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,?,?,?,?,?,?)", (ids[0], "memory", 0, 90000, -1, -1, "Drop"))
    f = con.execute("insert into playlists(parent_id,name,is_folder,seq) values(0,'Warm-up sets',1,1)").lastrowid
    p1 = con.execute("insert into playlists(parent_id,name,is_folder,seq) values(?,?,0,1)", (f, "Friday opener")).lastrowid
    p2 = con.execute("insert into playlists(parent_id,name,is_folder,seq) values(0,'Peak time',0,2)").lastrowid
    con.execute("insert into playlists(parent_id,name,is_folder,seq,smart) values(0,'Fast ones',0,3,?)", (json.dumps({"match": "all", "rules": [{"field": "bpm", "op": ">", "value": 125}], "sort": "date_added", "desc": True}),))
    for pos, t in enumerate(ids[:4]):
        con.execute("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", (p1, t, pos))
    for pos, t in enumerate(ids[1:5]):
        con.execute("insert into playlist_tracks(playlist_id,track_id,pos) values(?,?,?)", (p2, t, pos))
    con.execute("insert into tags(track_id,tag) values(?,?)", (ids[0], "opener")); con.execute("insert into tags(track_id,tag) values(?,?)", (ids[2], "latin"))
    con.commit(); con.close()

if "--seed" in sys.argv:
    seed()
srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
print("PORT", srv.server_address[1], flush=True)
srv.serve_forever()
