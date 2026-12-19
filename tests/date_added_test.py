"""Date Added (18 Oct 2026): the date a track was added, stored once; never the scan day or the export day (dates.py).
  - a folder scan gets the file's creation date; a rekordbox import gets StockDate (else DateCreated); a re-import keeps a typed date
  - exporting twice a day apart writes identical dates to export.pdb and OneLibrary (the stored date, never the export date)
  - a track with no date gets one by the rule at its first export, stored, and the same at the next export
  - merging duplicates keeps the earliest date; undoing a delete keeps the date; a typed date is kept and undoable
  - the 1.1 upgrade fills empty / scan-day dates from rekordbox or the file, keeps others, snapshots first, runs once
  - the library API (the "Added" column) shows the stored date
Throwaway library and folders only. Run: nice -n 15 .venv/bin/python tests/date_added_test.py"""
import datetime, json, os, pathlib, sys, threading, time, types, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home
if __name__ == "__main__":
    TMP = safe_home.use_temp_home("sl_dates_")
    os.environ["BOOTHPROOF_NO_REVEAL"] = "1"
from cratedeck import dates, db, exporter, importer, onelib, server, smart
from cratedeck.pdb import Pdb

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra, flush=True)


def old_file(path, days_ago, data=b"ID3" + b"\0" * 400):
    path.write_bytes(data)
    ts = time.time() - days_ago * 86400
    os.utime(path, (ts, ts))                 # APFS: an earlier modification date moves the creation date back too
    return datetime.datetime.fromtimestamp(os.stat(path).st_birthtime).strftime("%Y-%m-%d")


def main():
    safe_home.verify(db)
    con = db.connect()
    music = TMP / "music"; music.mkdir()
    # ---- scan: the file's creation date
    born = {}
    for i, days in enumerate((900, 400, 30)):
        born[i] = old_file(music / f"song{i}.mp3", days)
    r = importer.add_paths(con, [str(music)])
    got = {pathlib.Path(p).name: (d, s) for p, d, s in con.execute("select path, date_added, date_added_source from tracks")}
    check("scan: each song gets its file's creation date", all(got[f"song{i}.mp3"] == (born[i], "file") for i in born), (got, born))
    check("scan: not today's date", all(d != dates.today() for d, _ in got.values()))
    ids = {pathlib.Path(p).name: i for i, p in con.execute("select id, path from tracks")}

    # ---- rekordbox import: StockDate, else DateCreated; a typed date survives a re-import
    rb_song = music / "rb song.mp3"; old_file(rb_song, 50)
    rb_song2 = music / "rb song2.mp3"; old_file(rb_song2, 50)
    C = lambda **k: types.SimpleNamespace(**dict(dict(Title="t", Artist=None, Remixer=None, Composer=None, Album=None, Genre=None, Label=None, Subtitle="",
        Commnt="", ISRC="", ReleaseYear=0, TrackNo=0, DiscNo=0, BPM=12800, Key=None, Length=300, BitRate=320, SampleRate=44100, BitDepth=16,
        FileSize=403, Rating=0, ColorID=None, DJPlayCount=0, StockDate=None, DateCreated=None, AnalysisDataPath=None, FileType=1), **k))
    contents = [C(ID=11, Title="rb one", FolderPath=str(rb_song), StockDate="2019-03-04", DateCreated="2020-01-01"),
                C(ID=12, Title="rb two", FolderPath=str(rb_song2), StockDate=None, DateCreated="2018-07-08"),
                C(ID=13, Title="song0", FolderPath=str(music / "song0.mp3"), StockDate="2015-05-05")]        # already scanned: rekordbox outranks the file date
    class Q(list):
        def all(self): return list(self)
    class FakeRB:
        def __init__(self, path): pass
        def get_cue(self): return Q()
        def get_content(self): return Q(contents)
        def get_playlist(self): return Q()
        def get_playlist_songs(self): return Q()
        def close(self): pass
    sys.modules["pyrekordbox"] = types.SimpleNamespace(Rekordbox6Database=FakeRB)
    fake_master = TMP / "master.db"; fake_master.write_bytes(b"x")
    importer.import_rekordbox(con, master_db=str(fake_master), copy_anlz=False)
    dd = lambda p: con.execute("select date_added, date_added_source from tracks where path=?", (str(p),)).fetchone()
    check("rekordbox import: StockDate", tuple(dd(rb_song)) == ("2019-03-04", "rekordbox"), tuple(dd(rb_song)))
    check("rekordbox import: DateCreated when there's no StockDate", tuple(dd(rb_song2)) == ("2018-07-08", "rekordbox"), tuple(dd(rb_song2)))
    check("rekordbox match replaces a file date (rekordbox ranks higher)", tuple(dd(music / "song0.mp3")) == ("2015-05-05", "rekordbox"))

    # the HTTP API: a typed date (user), shown in the library list, undoable
    srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/api/"
    def api(method, path, body=None):
        req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    s1 = ids["song1.mp3"]
    api("PATCH", f"track/{s1}", {"date_added": "2012-12-12"})
    check("typed date stored as the person's", tuple(con.execute("select date_added, date_added_source from tracks where id=?", (s1,)).fetchone()) == ("2012-12-12", "user"))
    lib = {t["id"]: t for t in api("GET", "library")["tracks"]}
    check("the library list (Added column) shows the stored date", lib[s1]["date_added"] == "2012-12-12" and lib[ids["song2.mp3"]]["date_added"] == born[2])
    contents.append(C(ID=14, Title="song1", FolderPath=str(music / "song1.mp3"), StockDate="2001-01-01"))
    importer.import_rekordbox(con, master_db=str(fake_master), copy_anlz=False)
    check("re-import never replaces a typed date", tuple(con.execute("select date_added, date_added_source from tracks where id=?", (s1,)).fetchone()) == ("2012-12-12", "user"))
    api("POST", "history/undo", {})
    check("undo of a typed date puts the earlier one back", tuple(con.execute("select date_added, date_added_source from tracks where id=?", (s1,)).fetchone()) == (born[1], "file"))
    contents.pop()

    # ---- export twice, a day apart: identical dates, never the export day
    legacy = music / "legacy.mp3"; lb = old_file(legacy, 700)
    lid = con.execute("insert into tracks(path,title,size,missing,duration,file_type,date_added) values(?,'legacy',?,0,300,1,'')", (str(legacy), legacy.stat().st_size)).lastrowid
    con.commit()
    all_ids = [r[0] for r in con.execute("select id from tracks")]
    def export_dates(day):
        stick = TMP / f"stick_{day}"; stick.mkdir()
        real_today, real_strftime = dates.today, time.strftime
        exporter.ANALYZE_DATE = day
        dates.today = lambda: day
        try:
            exporter.export(con, stick, track_ids=all_ids, artwork=False)
        finally:
            dates.today = real_today
        p = {t["title"]: t["date_added"] for t in Pdb(str(stick / "PIONEER/rekordbox/export.pdb")).tracks()}
        o = {c["title"]: (c["dateAdded"], c["dateCreated"]) for c in onelib.read_all(stick / "PIONEER/rekordbox/exportLibrary.db")["content"]}
        return p, o
    p1, o1 = export_dates("2026-10-19")
    p2, o2 = export_dates("2026-10-20")
    check("export twice a day apart: identical dates in export.pdb", p1 == p2, (p1, p2))
    check("export twice a day apart: identical dates in OneLibrary", o1 == o2)
    check("export: never the export day", not any(d in ("2026-10-19", "2026-10-20") for d in p1.values()), p1)
    check("export: export.pdb has the stored dates", all(p1[t] == d for t, d in con.execute("select title, date_added from tracks")))
    check("export: OneLibrary dateAdded and dateCreated are the stored date", all(o1[t] == (p1[t], p1[t]) for t in p1))
    check("a track with no date gets the file's date at its first export, stored", p1["legacy"] == lb and con.execute("select date_added from tracks where id=?", (lid,)).fetchone()[0] == lb)

    # ---- duplicate merge keeps the earliest date; deleting + undo keeps the date
    a = music / "dupe a.mp3"; old_file(a, 10); b = music / "dupe b.mp3"; old_file(b, 3000)
    for p_ in (a, b):
        con.execute("insert into tracks(path,title,artist,size,missing,duration,file_type,date_added,date_added_source) values(?,'Same Song','Same Artist',?,0,300,1,?,'file')",
                    (str(p_), p_.stat().st_size, dates.file_date(p_)))
    con.commit()
    earliest = dates.file_date(b)
    smart.resolve_duplicates(con, dry=False)
    left = con.execute("select date_added from tracks where title='Same Song'").fetchall()
    check("duplicate merge keeps the earliest date", len(left) == 1 and left[0][0] == earliest, (left, earliest))
    keep = con.execute("select id, date_added from tracks where id=?", (ids["song2.mp3"],)).fetchone()
    r = api("POST", "tracks/remove", {"ids": [keep[0]]}); api("POST", "history/undo", {})
    check("delete + undo keeps the date", con.execute("select date_added from tracks where id=?", (keep[0],)).fetchone()[0] == keep[1])
    srv.shutdown()

    # ---- the 1.1 upgrade
    con.execute("update tracks set date_added_source=null")
    scan_day = datetime.datetime.fromtimestamp(time.time()).strftime("%Y-%m-%d")
    con.execute("update tracks set date_added=?, created=? where path=?", (scan_day, time.time(), str(music / "song2.mp3")))   # a scan-day date
    con.execute("update tracks set date_added='' where path=?", (str(legacy),))                                              # empty
    con.execute("update tracks set date_added='2011-11-11', created=? where path=?", (time.time(), str(rb_song)))            # rekordbox's (pre-1.1)
    con.execute("update tracks set date_added='2010-10-10', created=? where path=?", (time.time(), str(music / "song1.mp3"))) # not the scan day
    db.set_setting(con, dates.SETTING, False); con.commit()
    out = dates.migrate(con, rekordbox=({str(rb_song): "2019-03-04"}, {}))
    g = lambda p: tuple(con.execute("select date_added, date_added_source from tracks where path=?", (str(p),)).fetchone())
    check("upgrade: scan-day date replaced by the file's date", g(music / "song2.mp3") == (born[2], "file"), g(music / "song2.mp3"))
    check("upgrade: empty date filled from the file", g(legacy) == (lb, "file"), g(legacy))
    check("upgrade: rekordbox's date wins when the song is in rekordbox", g(rb_song) == ("2019-03-04", "rekordbox"), g(rb_song))
    check("upgrade: any other stored date is kept", g(music / "song1.mp3")[0] == "2010-10-10", g(music / "song1.mp3"))
    check("upgrade: counts logged and a snapshot taken first", out["file"] >= 2 and out["rekordbox"] == 1 and out["snapshot"] and (db.HOME / "backups" / out["snapshot"]).exists(), out)
    check("upgrade: runs once", dates.migrate(con) is None)
    con.execute("update tracks set date_added='1999-09-09', date_added_source='user' where path=?", (str(music / "song1.mp3"),))
    db.set_setting(con, dates.SETTING, False)
    dates.migrate(con, rekordbox=({str(music / "song1.mp3"): "2003-03-03"}, {}))
    check("upgrade never touches a typed date", g(music / "song1.mp3") == ("1999-09-09", "user"))
    print(f"date added test: {ok} passed, {fail} failed", flush=True)
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
