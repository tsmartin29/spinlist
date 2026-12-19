"""Library-size benchmark (synthetic rows, throwaway library): load time, payload size, big delete and undo."""
import json, os, pathlib, random, sys, tempfile, time, shutil
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="bp_libbench_")); os.environ["CRATEDECK_HOME"] = str(tmp / "home")
    from cratedeck import db, removal, server
    N = int(sys.argv[1]) if len(sys.argv) > 1 else 20000; rnd = random.Random(1); con = db.connect()
    t = time.time()
    con.executemany("insert into tracks(path,title,artist,album,genre,bpm,key,duration,size,date_added,energy,analyzed,created,updated) values(?,?,?,?,?,?,?,?,?,?,?,1,1,1)",
                    [(f"/nonexistent/{i}.mp3", f"Title number {i}", f"Artist {i % 900}", f"Album {i % 2000}", "House", 118 + i % 20, f"{i % 12 + 1}A", 300 + i % 200, 9000000, "2026-01-01", i % 10) for i in range(N)])
    for pl in range(1, 41):
        con.execute("insert into playlists(id,name,seq) values(?,?,?)", (pl, f"PL{pl}", pl))
        con.executemany("insert into playlist_tracks values(?,?,?)", [(pl, tid, pos) for pos, tid in enumerate(rnd.sample(range(1, N + 1), min(N, 500)))])
    con.executemany("insert into cues(track_id,kind,num,start_ms) values(?,?,?,?)", [(i, "hot", 1, 1000) for i in range(1, N + 1, 3)])
    con.commit(); print(f"built {N:,} tracks in {time.time() - t:.1f}s; db {os.path.getsize(db.HOME / 'library.db') / 1e6:.0f} MB")
    t = time.time(); lib = server.library(con); pls = server.playlists(con); js = json.dumps(dict(tracks=lib, playlists=pls)); dt = time.time() - t
    print(f"GET /api/library equivalent: {dt:.2f}s, payload {len(js) / 1e6:.1f} MB")
    ids = rnd.sample(range(1, N + 1), min(5000, N // 4))
    t = time.time(); p = removal.plan(con, ids); print(f"plan for {len(ids):,}: {time.time() - t:.2f}s")
    t = time.time(); r = removal.remove(con, ids); dt = time.time() - t
    print(f"DELETE {len(ids):,} tracks: {dt:.1f}s total (includes whole-library snapshot and verification receipt); receipt ok={r['receipt']['ok']}")
    t = time.time(); u = removal.undo(con, r["undo"]); print(f"UNDO {len(ids):,}: {time.time() - t:.1f}s, restored {u['restored']:,}")
    print("track count after undo:", con.execute("select count(*) from tracks").fetchone()[0])
    shutil.rmtree(tmp, ignore_errors=True)
if __name__ == "__main__": main()
