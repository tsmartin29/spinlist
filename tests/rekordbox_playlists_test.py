"""A rekordbox (re-)import replaces only the playlists that came from rekordbox (19 Oct 2026). Up to 1.1.0-beta2 it deleted every
non-smart playlist first, including playlists made by hand in SpinList (and Serato crates), and added rekordbox's smart playlists again
on every import. Fake rekordbox library (the date_added_test pattern), throwaway SpinList library.
Run: nice -n 15 .venv/bin/python tests/rekordbox_playlists_test.py"""
import os, pathlib, sys, types
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home
TMP = safe_home.use_temp_home("sl_rbpl_")
from cratedeck import db, importer, smart
safe_home.verify(db)

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("FAIL:", name, extra, flush=True)


C = lambda **k: types.SimpleNamespace(**dict(dict(Title="t", Artist=None, Remixer=None, Composer=None, Album=None, Genre=None, Label=None, Subtitle="",
    Commnt="", ISRC="", ReleaseYear=0, TrackNo=0, DiscNo=0, BPM=12800, Key=None, Length=300, BitRate=320, SampleRate=44100, BitDepth=16,
    FileSize=403, Rating=0, ColorID=None, DJPlayCount=0, StockDate=None, DateCreated=None, AnalysisDataPath=None, FileType=1), **k))
P = lambda **k: types.SimpleNamespace(**dict(dict(Seq=1, Attribute=0, SmartList=None, ParentID="root"), **k))
S = lambda pl, c, n: types.SimpleNamespace(PlaylistID=pl, ContentID=c, TrackNo=n)


class Q(list):
    def all(self):
        return list(self)


RB = dict(content=[], playlists=[], songs=[])


class FakeRB:
    def __init__(self, path): pass
    def get_cue(self): return Q()
    def get_content(self): return Q(RB["content"])
    def get_playlist(self): return Q(RB["playlists"])
    def get_playlist_songs(self): return Q(RB["songs"])
    def close(self): pass


sys.modules["pyrekordbox"] = types.SimpleNamespace(Rekordbox6Database=FakeRB)
master = TMP / "master.db"
master.write_bytes(b"x")
music = TMP / "music"
music.mkdir()
for i in range(1, 5):
    (music / f"s{i}.mp3").write_bytes(b"ID3" + b"\0" * 400)
RB["content"] = [C(ID=i, Title=f"s{i}", FolderPath=str(music / f"s{i}.mp3")) for i in range(1, 5)]
RB["playlists"] = [P(ID=10, Name="Folder", Attribute=1, Seq=1), P(ID=11, Name="A", ParentID="10", Seq=2), P(ID=12, Name="B", Seq=3),
                   P(ID=13, Name="Smart", Attribute=4, SmartList="<NODE/>", Seq=4)]
RB["songs"] = [S(11, 1, 1), S(11, 2, 2), S(12, 3, 1)]

con = db.connect()
imp = lambda: importer.import_rekordbox(con, master_db=str(master), copy_anlz=False)
names = lambda: sorted(r[0] for r in con.execute("select name from playlists"))
pid = lambda n: con.execute("select id from playlists where name=?", (n,)).fetchone()[0]
titles = lambda n: [con.execute("select title from tracks where id=?", (t,)).fetchone()[0]
                    for t in smart.playlist_track_ids(con, dict(con.execute("select * from playlists where id=?", (pid(n),)).fetchone()))]
tid = lambda t: con.execute("select id from tracks where title=?", (t,)).fetchone()[0]

st = imp()
check("first import: folders, playlists, smart", names() == ["A", "B", "Folder", "Smart"] and st["playlists"] == 4, names())
check("first import: A inside Folder, tracks in order", con.execute("select parent_id from playlists where name='A'").fetchone()[0] == pid("Folder")
      and titles("A") == ["s1", "s2"])
ids_before = {n: pid(n) for n in ("A", "B", "Folder", "Smart")}

# hand-made playlist, hand-made folder with a playlist inside, a Serato crate
hand = con.execute("insert into playlists(name,is_folder,seq) values('My set',0,9)").lastrowid
con.execute("insert into playlist_tracks values(?,?,0)", (hand, tid("s4")))
hf = con.execute("insert into playlists(name,is_folder,seq) values('My folder',1,10)").lastrowid
hp = con.execute("insert into playlists(name,is_folder,seq,parent_id) values('Inside',0,0,?)", (hf,)).lastrowid
con.execute("insert into playlist_tracks values(?,?,0)", (hp, tid("s3")))
con.execute("create table if not exists serato_playlists(key text primary key, playlist_id integer, sig text, note text, kind text)")
sc = con.execute("insert into playlists(name,is_folder,seq) values('Serato crate',0,11)").lastrowid
con.execute("insert into serato_playlists values('crate:Serato crate',?,null,null,'crate')", (sc,))
con.execute("insert into playlist_tracks values(?,?,0)", (sc, tid("s1")))
con.commit()

imp()
check("re-import: hand-made playlist and its track kept", titles("My set") == ["s4"])
check("re-import: hand-made folder and playlist kept", titles("Inside") == ["s3"] and pid("My folder") == hf)
check("re-import: Serato crate kept", titles("Serato crate") == ["s1"])
check("re-import: rekordbox playlists updated in place (same ids, no duplicates)", {n: pid(n) for n in ids_before} == ids_before
      and len(names()) == len(set(names())), names())
check("re-import: smart playlist not added twice", names().count("Smart") == 1)

# changes in rekordbox: B renamed + new songs, A deleted, C added
RB["playlists"] = [P(ID=10, Name="Folder", Attribute=1, Seq=1), P(ID=12, Name="B renamed", Seq=3), P(ID=13, Name="Smart", Attribute=4, SmartList="<NODE/>", Seq=4),
                   P(ID=14, Name="C", ParentID="10", Seq=5)]
RB["songs"] = [S(12, 2, 1), S(12, 3, 2), S(14, 4, 1)]
imp()
check("rekordbox rename: same playlist, new name and songs", pid("B renamed") == ids_before["B"] and titles("B renamed") == ["s2", "s3"])
check("rekordbox delete: A removed", "A" not in names())
check("rekordbox add: C inside Folder", con.execute("select parent_id from playlists where name='C'").fetchone()[0] == ids_before["Folder"])
check("hand-made + Serato still there", titles("My set") == ["s4"] and titles("Inside") == ["s3"] and titles("Serato crate") == ["s1"])

# a library imported by an older SpinList (no record of which playlists are rekordbox's): adopted by name, nothing lost or doubled
con.execute("drop table rekordbox_playlists")
con.commit()
before = {n: pid(n) for n in names()}
imp()
check("upgrade: rekordbox playlists adopted by name (same ids)", all(pid(n) == before[n] for n in ("B renamed", "Folder", "Smart", "C")))
check("upgrade: no duplicates", len(names()) == len(set(names())), names())
check("upgrade: hand-made + Serato kept", titles("My set") == ["s4"] and titles("Inside") == ["s3"] and titles("Serato crate") == ["s1"])

print(f"rekordbox playlists: {ok} passed, {fail} failed", flush=True)
sys.exit(1 if fail else 0)
