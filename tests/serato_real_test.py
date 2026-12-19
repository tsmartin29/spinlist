"""Real-Serato check (19 Oct 2026): compare SpinList's Serato import with what was set in a REAL Serato library, and measure where
Serato's 0:00 is per file type against the CDJ's (serato_timeline.py; unconfirmed until this passes).

Needs a folder of test tracks (demo audio + click tracks, ~/Music/SpinList Serato Test) added
to Serato and analysed there. Everything is read-only: Serato's files are parsed from copies, the SpinList library is a throwaway one,
and checksums of the _Serato_ folder and the test tracks are compared before and after.

The timing measurement: every "Click 124" file has a click on every beat from exactly 1.000 s of audio content. On the CDJ timeline
that click sits at 1.000 s + the file's lead (analyze.lead_in: MP3 / AAC priming), which this test also measures from the decoded audio.
Serato analyses each copy on its own; where it puts its grid relative to a click is its own habit, the same for every format, so the
WAV copy gives that habit and every other format must land on the same spot within 1 ms after SpinList's shift. When one doesn't, the
test prints the shift that would make it agree (to put into serato_timeline.SHIFT). Hot cues set by hand on the click tracks are
reported against the nearest click (hand-placed, so only reported).

Run (small):
  HEAVY_LIGHT=1 ~/.config/clubplugins/memguard/heavyrun "serato-import: real Serato check" nice -n 15 .venv/bin/python tests/serato_real_test.py \\
      "<the _Serato_ folder>" ["~/Music/SpinList Serato Test"]
  .venv/bin/python tests/serato_real_test.py --calibrate "<test tracks folder>"     (no Serato needed: checks the click measurement)"""
import hashlib, json, os, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home
TMP = safe_home.use_temp_home("sl_serato_real_")
os.environ["BOOTHPROOF_NO_REVEAL"] = "1"
import numpy as np
from cratedeck import analyze, db, serato, serato_tags, serato_timeline
safe_home.verify(db)

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("FAIL:", name, extra, flush=True)


def sha_tree(*roots):
    out = {}
    for root in roots:
        for p in sorted(pathlib.Path(root).rglob("*")):
            if p.is_file():
                out[str(p)] = hashlib.sha1(p.read_bytes()).hexdigest()
    return out


def measured_clicks(path, expect_s, sr=44100):
    """Click onsets on the CDJ timeline (analyze.decode keeps the priming, as the CDJ does), in seconds, one per expected click:
    the first sample within +-30 ms that rises above half of that click's peak."""
    x = np.abs(analyze.decode(path, sr))
    out = []
    for t in expect_s:
        a, b = int((t - 0.03) * sr), int((t + 0.03) * sr)
        seg = x[max(a, 0):b]
        if not len(seg) or seg.max() < 0.05:
            out.append(None)
            continue
        i = int(np.argmax(seg >= 0.5 * seg.max()))
        out.append((max(a, 0) + i) / sr)
    return out


def calibrate(folder):
    """Without Serato: the click measurement finds every click on the CDJ timeline, and the audio content starts where the CDJ starts it:
    0 for WAV / AIFF / FLAC / ALAC, 576 + 529 samples (25.06 ms) for MP3 of every kind, 2,112 samples (47.89 ms) for AAC."""
    man = json.loads((folder / "manifest.json").read_text())
    want = dict(wav=0.0, aiff=0.0, flac=0.0, alac=0.0, mp3_lame=1105 / 44.1, mp3_plain=1105 / 44.1, mp3_xing=1105 / 44.1, aac=2112 / 44.1)
    for fn, m in man["files"].items():
        if m["kind"] != "click":
            continue
        p = folder / fn
        got = measured_clicks(p, [t + want[m["format"]] / 1000 for t in m["clicks_s"][:40]])
        off = [(g - t) * 1000 for g, t in zip(got, m["clicks_s"]) if g is not None]
        med = float(np.median(off)) if off else None
        print(f"  {fn:32s} {m['format']:10s} content starts at {med if med is None else round(med, 2)} ms on the CDJ timeline "
              f"(SpinList's lead {analyze.lead_in(p) * 1000:.2f} ms, case {serato_timeline.case_of(p)})")
        check(f"calibrate: {fn} clicks found, content where the CDJ plays it", med is not None and abs(med - want[m["format"]]) < 0.1, med)


def real(serato_folder, folder):
    man = json.loads((folder / "manifest.json").read_text())
    before = sha_tree(serato_folder, folder)
    con = db.connect()
    st = serato.import_serato(con, libraries=[(serato_folder, "/")], only_under=folder)
    print("import:", {k: v for k, v in st.items() if not isinstance(v, list)}, flush=True)
    check("every test track imported", st["tracks"] == sum(1 for f in man["files"] if (folder / f).exists()), st["tracks"])
    res = serato.analyze_imported(con, workers=1)
    print("analysis:", res, flush=True)
    rows = {r["path"]: dict(r) for r in con.execute("select t.*, s.timeline_case, s.shift_ms, s.grid from tracks t join serato_tracks s on s.track_id=t.id")}

    # --- timing: Serato's grid against the clicks, per format
    habit = {}
    print("\nfile                              case        shift ms   Serato grid - click (CDJ timeline, ms)")
    for fn, m in man["files"].items():
        if m["kind"] != "click":
            continue
        p = str(folder / fn)
        r = rows.get(p)
        g = serato_tags.read_beatgrid(p, timeline="cdj")
        if not r or not g:
            print(f"  {fn}: no Serato grid (analyse it in Serato first)")
            check(f"timing: {fn} has a Serato grid", False)
            continue
        lead = analyze.lead_in(p)
        clicks_cdj = np.array([c for c in measured_clicks(p, [t + lead for t in m["clicks_s"]]) if c is not None]) * 1000
        beats = np.array(g["beats"]) * 1000
        beats = beats[(beats > clicks_cdj[0] - 100) & (beats < clicks_cdj[-1] + 100)]
        j = np.clip(np.searchsorted(clicks_cdj, beats), 1, len(clicks_cdj) - 1)
        near = np.where(np.abs(clicks_cdj[j - 1] - beats) <= np.abs(clicks_cdj[j] - beats), clicks_cdj[j - 1], clicks_cdj[j])
        off = float(np.median(beats - near))
        habit[fn] = (m["format"], r["timeline_case"], g["shift_ms"], off)
        print(f"  {fn:32s} {r['timeline_case']:11s} {g['shift_ms']:7.2f}   {off:+.2f}")
        # hot cues set by hand, against the nearest click
        for c in con.execute("select num, start_ms, comment from cues where track_id=? and kind='hot' order by num", (r["id"],)):
            k = int(np.argmin(np.abs(clicks_cdj - c["start_ms"])))
            print(f"      hot cue {c['num']} '{c['comment']}': {c['start_ms'] - clicks_cdj[k]:+.1f} ms from click {k + 1} (hand-placed: report only)")
    wav = [v for v in habit.values() if v[0] == "wav"]
    if wav:
        base = wav[0][3]
        print(f"\nSerato's own habit (WAV): grid {base:+.2f} ms from the click")
        for fn, (fmt, case, shift, off) in habit.items():
            d = off - base
            check(f"timing within 1 ms of WAV: {fn} ({case})", abs(d) <= 1.0, f"{d:+.2f} ms: set SHIFT['{case}'] to {shift - d:.2f} ms (now {shift})")
    else:
        check("timing: the WAV click track has a Serato grid", False)

    # --- the rest: SpinList holds what Serato holds
    for fn, m in man["files"].items():
        p = str(folder / fn)
        r = rows.get(p)
        if not r:
            continue
        info = serato_tags.read(p)
        cues = list(con.execute("select num, start_ms, comment from cues where track_id=? and kind='hot' order by num", (r["id"],)))
        want = sorted((c["index"] + 1, int(round(c["ms"] + r["shift_ms"])), c["name"]) for c in info["cues"])
        check(f"cues as set in Serato: {fn}", sorted(tuple(c) for c in cues) == want, (list(map(tuple, cues)), want))
        loops = con.execute("select count(*) from cues where track_id=? and kind='loop'", (r["id"],)).fetchone()[0]
        check(f"loops as set in Serato: {fn}", loops == len(info["loops"]))
        if info["grid"]:
            check(f"BPM is Serato's: {fn}", abs((r["bpm"] or 0) - round(info["grid"][-1]["bpm"] * 2) / 2) <= 0.5, (r["bpm"], info["grid"][-1]["bpm"]))
    for g in serato.grid_report(con):
        print(f"  grid differs from SpinList's check: {g['title']} {g['status']} {g['rel_ms']} ms")
    print("crates:", [r[0] for r in con.execute("select name from playlists order by id")])
    check("safety: Serato's folder and the test tracks byte-identical", sha_tree(serato_folder, folder) == before)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--calibrate"]:
        calibrate(pathlib.Path(sys.argv[2]).expanduser())
    else:
        real(pathlib.Path(sys.argv[1]).expanduser(), pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "~/Music/SpinList Serato Test").expanduser())
    print(f"serato real check: {ok} passed, {fail} failed", flush=True)
    sys.exit(1 if fail else 0)
