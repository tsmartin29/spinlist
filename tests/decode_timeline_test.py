"""MP3 and AAC on the CDJ's timeline (1.0.3).

MP3 and AAC files begin with encoder priming (MP3 also has a 529-sample decoder delay). Apple's decoder (afconvert) removes it; Rekordbox
keeps it, and CDJs play Rekordbox's grids in sync, so before 1.0.3 SpinList's grids, cues and waveforms on these files sat early: about
25 ms on MP3, about 48 ms on AAC. analyze.decode() now puts that time back. This test checks:
  1. a click track encoded to AAC (Apple's encoder) and MP3 (LAME through ffmpeg, if installed) decodes with each click exactly where a
     decoder that keeps the priming puts it, i.e. on Rekordbox's timeline;
  2. WAV, AIFF and FLAC are untouched (no lead, identical samples);
  3. on real Rekordbox-analysed MP3 / M4A files (a Rekordbox stick, read only, when plugged in) SpinList's own grid and 3-band waveform
     now land on Rekordbox's to within a few ms;
  4. tracks analysed by an older version, MP3 / AAC included, are queued for the 1.0.3 re-analysis.
Throwaway library only. Run: .venv/bin/python tests/decode_timeline_test.py"""
import os, pathlib, random, shutil, struct, subprocess, sys, tempfile, wave, warnings
warnings.filterwarnings("ignore", category=RuntimeWarning)
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
STICK = pathlib.Path(os.environ.get("SPINLIST_RB_STICK", "/Volumes/SNEAKYB"))

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)


def main():
    import numpy as np
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="sl_timeline_")); os.environ["CRATEDECK_HOME"] = str(tmp / "home")
    from cratedeck import analyze, anlz, db, reanalysis
    if pathlib.Path(db.HOME) != tmp / "home":
        raise SystemExit(f"refusing to run: the library folder is {db.HOME}, not the test's own")
    SR0 = 44100
    clicks = [1.0 + .5 * k for k in range(18)]                     # seconds in the source file
    x = np.zeros(SR0 * 12, np.float32)
    for t in clicks:
        i = int(t * SR0); x[i:i + 60] = np.hanning(60) * .9 * np.sign(np.sin(np.arange(60) * 2.1))
    src = tmp / "clicks.wav"
    with wave.open(str(src), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR0); w.writeframes((x * 32767).astype("<i2").tobytes())

    def onsets(y, sr):
        """Sample index of each click: first sample above half the click peak, near where it should be."""
        out = []
        env = np.abs(y)
        thr = .5 * env.max()
        for t in clicks:
            a = int((t - .02) * sr); b = int((t + .12) * sr)
            k = np.nonzero(env[a:b] > thr)[0]
            out.append((a + k[0]) / sr if len(k) else None)
        return out

    def raw_decode(path):
        """A decoder that keeps the priming (ffmpeg with trimming switched off), at 22.05 kHz like SpinList: Rekordbox's timeline."""
        r = subprocess.run(["ffmpeg", "-v", "error", "-flags2", "+skip_manual", "-i", str(path), "-ac", "1", "-ar", str(analyze.SR), "-f", "f32le", "-"], capture_output=True)
        return np.frombuffer(r.stdout, np.float32) if r.returncode == 0 and r.stdout else None

    have_ffmpeg = shutil.which("ffmpeg") is not None
    base = onsets(analyze._decode(src), analyze.SR)

    # 1. AAC (Apple's own encoder, on every Mac) and MP3 (LAME via ffmpeg)
    enc = {"m4a": ["afconvert", "-f", "m4af", "-d", "aac", "-b", "256000", str(src)]}
    if have_ffmpeg:
        enc["mp3"] = ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-c:a", "libmp3lame", "-b:a", "320k"]
    for ext, cmd in enc.items():
        f = tmp / f"clicks.{ext}"
        r = subprocess.run(cmd + [str(f)], capture_output=True)
        if r.returncode != 0 or not f.exists():
            print(f"(could not encode {ext}: skipped)"); continue
        lead = analyze.lead_in(f)
        ours = onsets(analyze.decode(f), analyze.SR)
        apple = onsets(analyze._decode(f), analyze.SR)
        expect = {"m4a": 2112, "mp3": 576 + 529}[ext] / SR0          # AAC priming; LAME's encoder delay + the MP3 decoder delay
        d_apple = np.median([a - b for a, b in zip(apple, base) if a is not None and b is not None])
        print(f"  {ext}: Apple's decoder alone: clicks {d_apple * 1000:+.1f} ms from the source; lead_in {lead * 1000:.1f} ms")
        check(f"{ext}: Apple's decoder alone is early against the full stream (what made the old grids early)", d_apple < expect - .005, d_apple)
        d = np.median([a - b for a, b in zip(ours, base) if a is not None and b is not None])
        check(f"{ext}: SpinList's decode puts each click {expect * 1000:.1f} ms after the source, as the full stream has it ({d * 1000:.1f})", abs(d - expect) < .0015, d)
        if have_ffmpeg:
            raw = onsets(raw_decode(f), analyze.SR)
            dr = np.median([a - b for a, b in zip(ours, raw) if a is not None and b is not None])
            check(f"{ext}: and exactly where a decoder that keeps the priming puts them (within 1 ms)", abs(dr) < .001, dr)

    # 2. formats without priming are untouched
    for ext, cmd in (("aiff", ["afconvert", "-f", "AIFF", "-d", "BEI16", str(src)]), ("flac", ["afconvert", "-f", "flac", "-d", "flac", str(src)])):
        f = tmp / f"clicks.{ext}"
        if subprocess.run(cmd + [str(f)], capture_output=True).returncode != 0:
            print(f"(could not write {ext}: skipped)"); continue
        check(f"{ext}: no lead, samples identical to Apple's decode", analyze.lead_in(f) == 0 and np.array_equal(analyze.decode(f), analyze._decode(f)))
    check("wav: no lead, samples identical", analyze.lead_in(src) == 0 and np.array_equal(analyze.decode(src), analyze._decode(src)))
    check("a file that is not there has no lead (no crash)", analyze.lead_in(tmp / "missing.mp3") == 0)

    # 3. real Rekordbox-analysed files on the stick (read only): grid and 3-band waveform against Rekordbox's own
    dats = []
    root = STICK / "PIONEER" / "USBANLZ"
    if root.is_dir():
        allx = [f for f in sorted(root.rglob("ANLZ0000.EXT")) if not f.name.startswith("._")]
        random.Random(4).shuffle(allx)
        want = {".mp3": 4, ".m4a": 4}
        for ext_f in allx:
            if not any(want.values()):
                break
            try:
                dat = ext_f.with_suffix(".DAT").read_bytes(); rel = anlz.get_path(dat) or ""
                g0 = anlz.beat_grid(dat)
                if b"PQT2" not in ext_f.read_bytes() or not g0 or not 118 <= g0[0][1] <= 135:    # Rekordbox's own analysis, club tempo
                    continue
            except (OSError, ValueError):
                continue
            sfx = pathlib.Path(rel).suffix.lower(); audio = STICK / rel.lstrip("/")
            if want.get(sfx, 0) > 0 and audio.exists() and ext_f.with_suffix(".2EX").exists():
                want[sfx] -= 1; dats.append((sfx, audio, dat, ext_f.with_suffix(".2EX").read_bytes()))
    offs, lags = {}, {}
    for sfx, audio, dat, ex2 in dats:
        res = analyze.analyze(str(audio))
        g = anlz.beat_grid(dat); rb = np.array([t for _, _, t in g], float); step = float(np.median(np.diff(rb)))
        if abs(res["bpm"] - g[0][1]) > .5:
            print(f"({audio.name[:30]}: tempo differs from Rekordbox's, grid offset not graded)")
        else:
            b = np.asarray(res["beats_ms"], float); b = b[(b > rb[0] + 30000) & (b < rb[-1] - 30000)]
            fb = np.interp(b, rb, np.arange(len(rb))); off = float(np.median((fb - np.round(fb)) * step))
            offs.setdefault(sfx, []).append(off)
        for tag, o, h, t in anlz.iter_chunks(ex2):
            if tag == b"PWV7":
                r7 = np.frombuffer(ex2[o + h:o + t], np.uint8).reshape(-1, 3)[:, 0].astype(float)
        o7 = res["b3"][:, 0].astype(float); n = min(len(o7), len(r7)) - 40
        cc = lambda L: float(np.nan_to_num(np.corrcoef(o7[20 + L:20 + L + n], r7[20:20 + n])[0, 1], nan=-1))
        lags.setdefault(sfx, []).append(max(range(-15, 16), key=cc))
    for sfx in sorted(set(offs) | set(lags)):
        o = offs.get(sfx, []); l = lags.get(sfx, [])
        print(f"  {sfx}: grid offsets vs Rekordbox {[round(v, 1) for v in o]} ms; 3-band lags {l} entries (1 entry = 6.7 ms)")
        check(f"{sfx}: the 3-band waveform lines up with Rekordbox's (within 1 entry)", sum(abs(v) <= 1 for v in l) * 2 > len(l) and abs(float(np.median(l))) <= 1, l)
    allo = [v for o in offs.values() for v in o]
    if allo:   # single grids can miss for musical reasons (half-beat, odd tempo); the timeline shows in the median (was about -25 / -45 ms)
        check(f"MP3 + M4A: SpinList's grids sit on Rekordbox's timeline (median {np.median(allo):+.1f} ms, {sum(abs(v) <= 25 for v in allo)} of {len(allo)} within 25 ms)",
              abs(float(np.median(allo))) <= 10 and sum(abs(v) <= 25 for v in allo) * 2 > len(allo), allo)
    if not dats:
        print("(Rekordbox stick not plugged in: real-file checks skipped)")

    # 4. the re-analysis pass picks up older SpinList analyses, MP3 / AAC included
    con = db.connect()
    for tid, ver in ((1, None), (2, 3)):
        f = tmp / f"track{tid}.m4a"; shutil.copy(tmp / "clicks.m4a" if (tmp / "clicks.m4a").exists() else src, f)
        con.execute("insert into tracks(id,path,title,size,created,updated) values(?,?,?,?,1,1)", (tid, str(f), f"t{tid}", 1))
        d = db.HOME / "anlz" / str(tid); d.mkdir(parents=True)
        res = analyze.analyze(str(src))
        for e, data in analyze.build_anlz(res, analyze.PLACEHOLDER).items():
            (d / f"ANLZ0000.{e}").write_bytes(data)
        con.execute("update tracks set anlz=?, analysis_ver=? where id=?", (str(d), ver, tid))
    con.commit()
    q = reanalysis.classify(con, db.HOME)["queue"]
    check(f"1.0.2 (no version) and unreleased 1.0.3-dev (version 3) analyses are both queued (current version {analyze.ANALYSIS_VERSION})", sorted(q) == [1, 2], q)
    con.close()
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
    print(f"\n{ok} checks passed, {fail} failed.")
    sys.exit(1 if fail else 0)
