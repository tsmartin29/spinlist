"""SpinList speed benchmark on SYNTHETIC tracks (dance-like: kick, hats, bass, chord pad). Uses a throwaway library; never touches yours.
Run: .venv/bin/python tools/benchmark.py [tracks=24] [minutes=5]
Numbers are for this machine and synthetic audio; real MP3/AIFF libraries decode a bit differently, so treat results as a guide, not a promise."""
import json, os, pathlib, shutil, sys, tempfile, time
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
import numpy as np
SR = 44100

def synth(bpm, root_hz, seed, minutes):
    rnd = np.random.default_rng(seed); n = int(SR * 60 * minutes); t = np.arange(n) / SR; beat = 60.0 / bpm
    x = np.zeros(n, dtype=np.float64)
    ph = (t % beat) / beat
    x += 0.9 * np.sin(2 * np.pi * (55 + 120 * np.exp(-ph * 14)) * (t % beat)) * np.exp(-ph * 6)          # kick on every beat
    hat = (t % (beat / 2) > beat / 4) * (t % (beat / 2) < beat / 4 + 0.03)
    x += 0.12 * rnd.standard_normal(n) * hat                                                              # off-beat hats
    x += 0.25 * np.sin(2 * np.pi * root_hz / 2 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * t / (beat * 4)))    # bass
    for mult in (1.0, 1.2599, 1.4983):                                                                    # minor-ish pad
        x += 0.08 * np.sin(2 * np.pi * root_hz * mult * t)
    x /= max(1e-9, np.abs(x).max()) / 0.8
    st = np.stack([x, x * 0.98], 1); return (st * 32767).astype("<i2")

def write_wav(path, pcm):
    import wave
    with wave.open(str(path), "wb") as w: w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())


def main():
    global con
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="bp_bench_")); os.environ["CRATEDECK_HOME"] = str(tmp / "home")
    from cratedeck import analyze, db      # imported after HOME is set, so the benchmark never touches your real library
    N = int(sys.argv[1]) if len(sys.argv) > 1 else 24; MIN = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0
    music = tmp / "music"; music.mkdir(); uniq = []
    print(f"Generating {min(6, N)} unique {MIN:g}-minute stereo tracks (this takes a moment)...")
    for i in range(min(6, N)):
        p = music / f"u{i}.wav"; write_wav(p, synth(120 + i * 3, 110 * 2 ** (i / 12), i, MIN)); uniq.append(p)
    paths = []
    for i in range(N):
        p = music / f"t{i}.wav"; os.symlink(uniq[i % len(uniq)], p); paths.append(p)
    con = db.connect()
    for i, p in enumerate(paths, 1): con.execute("insert into tracks(id,path,title,artist,size,created,updated) values(?,?,?,?,?,1,1)", (i, str(p), f"T{i}", "A", os.path.getsize(uniq[0])))
    con.commit()
    size_mb = os.path.getsize(uniq[0]) / 1e6
    # ---- serial, exactly like the app's analyze job
    t0 = time.time(); ok = 0; err = []
    for tid in range(1, N + 1):
        try: analyze.analyze_and_store(con, tid, db.HOME); ok += 1
        except Exception as e: err.append(str(e)[:80])
    ser = time.time() - t0
    res = con.execute("select bpm,key,analyzed from tracks where id<=6").fetchall()
    print(f"SERIAL: {ok}/{N} analyzed in {ser:.1f}s = {ser / max(ok, 1):.2f} s/track ({size_mb:.0f} MB each). errors: {err[:2]}")
    print("detected (bpm,key) for the 6 unique tracks:", [(round(r['bpm'], 1), r['key']) for r in res], " expected bpm:", [120 + i * 3 for i in range(6)])
    json.dump(dict(n=N, serial_s=ser, per_track=ser / max(ok, 1), minutes=MIN, cpu=os.cpu_count()), open(tmp / "serial.json", "w"))
    for n in (1000, 5000, 20000): print(f"  serial estimate for {n:,} tracks: {ser / max(ok, 1) * n / 3600:.1f} hours")
    print("scratch:", tmp)

    # ---- parallel, as the app now runs it (same tracks again)
    for i in range(1, N + 1): con.execute("update tracks set analyzed=0,bpm=0,key=null where id=?", (i,))
    con.commit(); t0 = time.time()
    r = analyze.analyze_many(con, list(range(1, N + 1)), db.HOME)
    par = time.time() - t0
    print(f"PARALLEL: {r['analyzed']}/{N} analyzed in {par:.1f}s = {par / N:.2f} s/track effective; speedup x{ser / par:.1f} on {os.cpu_count()} cores. failed: {r['failed']}")
    res2 = con.execute("select bpm,key from tracks where id<=6").fetchall()
    print("same answers as serial:", [(round(a['bpm'], 1), a['key']) for a in res2] == [(round(a['bpm'], 1), a['key']) for a in res])
    for n_ in (1000, 5000, 20000): print(f"  parallel estimate for {n_:,} tracks: {par / N * n_ / 60:.0f} minutes")
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
