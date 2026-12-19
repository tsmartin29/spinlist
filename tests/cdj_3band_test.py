"""CDJ 3-Band waveforms (1.0.3): SpinList writes PWV7 (detail) and PWV6 (overview) into ANLZ0000.2EX, as Rekordbox does, so a
CDJ-3000 in 3-Band mode can draw the waveform at once instead of building it while the track plays.
  1. our 2EX parses with an independent parser (pyrekordbox's ANLZ structs, written from the community reverse-engineering);
  2. every structural field matches real Rekordbox files: from a Rekordbox stick when one is plugged in (read only),
     otherwise from the values recorded from 2,887 of those files on 7 Oct 2026;
  3. for the same audio, our band values follow Rekordbox's (WAV/AIFF tracks on that stick, when plugged in);
  4. an export puts the 2EX on the stick next to the DAT/EXT the player reads, path re-pointed, waveform bytes unchanged.
Throwaway library; the stick is only read. Run: .venv/bin/python tests/cdj_3band_test.py"""
import os, pathlib, random, shutil, struct, sys, tempfile
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
STICK = pathlib.Path(os.environ.get("SPINLIST_RB_STICK", "/Volumes/SNEAKYB"))      # a stick exported by Rekordbox (read only)

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)

# Recorded from a real Rekordbox export (2,887 .2EX files), used when that stick is not plugged in
RECORDED = dict(header=(28, 1, 0x10000, 0x10000, 0), order=("PPTH", "PWV7", "PWV6", "PWVC"), optional=("PVDI",),
                pwv7=dict(hl=24, entry=3, unknown=0x00960000, per_sec=150.0), pwv6=dict(hl=20, entry=3, n=1200), pwvc=dict(hl=14, len=20, first=0),
                vmax=127)


def chunks(data):
    from cratedeck import anlz
    return [(t.decode(), data[o:o + l], h) for t, o, h, l in anlz.iter_chunks(data)]


def fields(data):
    """Every structural field of a 2EX file, read directly from the bytes."""
    out = dict(magic=data[:4], header=struct.unpack(">IIIII", data[4:8] + data[12:28]), size_ok=struct.unpack(">I", data[8:12])[0] == len(data))
    out["order"] = tuple(t for t, _, _ in chunks(data))
    for t, raw, h in chunks(data):
        if t == "PWV7":
            e, n, u = struct.unpack(">III", raw[12:24])
            v = memoryview(raw)[h:]
            out["pwv7"] = dict(hl=h, entry=e, n=n, unknown=u, len_ok=len(raw) == h + e * n, vmax=max(v) if len(v) else 0)
        elif t == "PWV6":
            e, n = struct.unpack(">II", raw[12:20])
            out["pwv6"] = dict(hl=h, entry=e, n=n, len_ok=len(raw) == h + e * n, vmax=max(memoryview(raw)[h:]))
        elif t == "PWVC":
            out["pwvc"] = dict(hl=h, len=len(raw), first=struct.unpack(">H", raw[12:14])[0], values=struct.unpack(">HHH", raw[14:20]))
    return out


def detail_counts(folder):
    """Entries in PWV3 / PWV5 (EXT) and PWV7 (2EX): the player expects one per 1/150 s in each."""
    from cratedeck import anlz
    n = {}
    for ext, tags in (("EXT", (b"PWV3", b"PWV5")), ("2EX", (b"PWV7",))):
        d = (pathlib.Path(folder) / f"ANLZ0000.{ext}").read_bytes()
        for t, o, h, l in anlz.iter_chunks(d):
            if t in tags:
                n[t.decode()] = struct.unpack(">I", d[o + 16:o + 20])[0]          # entry count
    return n


def main():
    import numpy as np
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="sl_3band_")); os.environ["CRATEDECK_HOME"] = str(tmp / "home")
    from cratedeck import analyze, anlz, db, exporter
    from cratedeck.pdb import Pdb
    from pyrekordbox.anlz import AnlzFile
    import autocue_test as T
    if pathlib.Path(db.HOME) != tmp / "home":
        raise SystemExit(f"refusing to run: the library folder is {db.HOME}, not the test's own")

    # ---------------------------------------------------------------- our files, for a synthetic track
    x, _ = T.make(126, .25, [("intro", 8), ("groove", 16), ("breakdown", 8), ("build", 8), ("drop", 16), ("outro", 8)], 3)
    music = tmp / "music"; music.mkdir(); src = music / "Synthetic Track.wav"; T.wav(src, x)
    con = db.connect()
    con.execute("insert into tracks(id,path,title,artist,size,file_type,sample_rate,bit_depth,created,updated) values(1,?,?,?,?,11,22050,16,1,1)",
                (str(src), "Synthetic Track", "SpinList", src.stat().st_size))
    con.execute("insert into playlists(id,name,seq) values(1,'3band',1)"); con.execute("insert into playlist_tracks values(1,1,0)"); con.commit()
    res = analyze.analyze_and_store(con, 1, db.HOME)
    lib = db.HOME / "anlz" / "1"; ours = (lib / "ANLZ0000.2EX").read_bytes(); F = fields(ours)
    check("analysis writes ANLZ0000.2EX", (lib / "ANLZ0000.2EX").exists())

    # 1. independent parser
    import logging
    warned = []
    class Catch(logging.Handler):
        def emit(self, rec): warned.append(rec.getMessage())
    logging.getLogger("pyrekordbox").addHandler(Catch(level=logging.WARNING))
    a = AnlzFile.parse_file(str(lib / "ANLZ0000.2EX"))
    types_ = [t.type for t in a.tags]
    check("pyrekordbox finds every header length as it expects (no warnings)", not warned, warned)
    check("pyrekordbox parses our 2EX with every chunk", types_ == ["PPTH", "PWV7", "PWV6", "PWVC"], types_)
    t7 = a.get_tag("PWV7").content; t6 = a.get_tag("PWV6").content
    check("pyrekordbox reads PWV7: 3-byte entries, one per 1/150 s, the 0x00960000 constant",
          t7.len_entry_bytes == 3 and t7.len_entries == len(res["b3"]) and t7.unknown == 0x00960000 and bytes(t7.entries) == res["b3"].tobytes())
    check("pyrekordbox reads PWV6: 1200 entries of 3 bytes", t6.len_entry_bytes == 3 and t6.len_entries == 1200 and bytes(t6.entries) == res["b3_overview"].tobytes())
    check("PPTH in our 2EX is SpinList's placeholder (re-pointed on export)", anlz.get_path(ours) == analyze.PLACEHOLDER)

    # 2. structure against real Rekordbox files
    real = sorted((STICK / "PIONEER" / "USBANLZ").rglob("ANLZ0000.2EX")) if (STICK / "PIONEER" / "USBANLZ").is_dir() else []
    real = [f for f in real if not f.name.startswith("._")]
    if real:
        random.Random(3).shuffle(real); sample = real[:300]
        R = [fields(f.read_bytes()) for f in sample]
        ref = dict(header={r["header"] for r in R}, order={r["order"][:4] for r in R}, extra={r["order"][4:] for r in R},
                   pwv7=({(r["pwv7"]["hl"], r["pwv7"]["entry"], r["pwv7"]["unknown"]) for r in R}),
                   pwv6={(r["pwv6"]["hl"], r["pwv6"]["entry"], r["pwv6"]["n"]) for r in R},
                   pwvc={(r["pwvc"]["hl"], r["pwvc"]["len"], r["pwvc"]["first"]) for r in R}, vmax=max(max(r["pwv7"]["vmax"], r["pwv6"]["vmax"]) for r in R))
        check("real Rekordbox files agree with each other on every structural field (so they are a fixed format)",
              all(len(ref[k]) == 1 for k in ("header", "order", "pwv7", "pwv6", "pwvc")), ref)
        rec = ref["header"].pop(), ref["order"].pop(), ref["pwv7"].pop(), ref["pwv6"].pop(), ref["pwvc"].pop(), ref["vmax"]
        check("the recorded reference still matches the stick", rec[:5] == (RECORDED["header"], RECORDED["order"],
              (24, 3, 0x00960000), (20, 3, 1200), (14, 20, 0)) and rec[5] <= 127, rec)
        # entries per second, and PWV7 = PWV5 = PWV3 counts, on real files with a matching audio file length known from the DAT grid
        per = []
        for f in sample[:40]:
            n = detail_counts(f.parent)
            per.append(len(set(n.values())) == 1)
        check("in Rekordbox's files PWV3, PWV5 and PWV7 have the same number of entries", all(per))
        src_note = f"{len(sample)} real Rekordbox files on {STICK.name}"
    else:
        src_note = "recorded values (Rekordbox stick not plugged in)"
    check("file header like Rekordbox's (PMAI, 28-byte header, 1 / 0x10000 / 0x10000 / 0)", F["magic"] == b"PMAI" and F["header"] == RECORDED["header"] and F["size_ok"], F["header"])
    check("chunk order like Rekordbox's (PPTH, PWV7, PWV6, PWVC)", F["order"] == RECORDED["order"], F["order"])
    check("PWV7 header 24 bytes, 3-byte entries, 0x00960000, length consistent", (F["pwv7"]["hl"], F["pwv7"]["entry"], F["pwv7"]["unknown"]) == (24, 3, 0x00960000) and F["pwv7"]["len_ok"], F["pwv7"])
    check("PWV6 header 20 bytes, 3-byte entries, 1200 columns, length consistent", (F["pwv6"]["hl"], F["pwv6"]["entry"], F["pwv6"]["n"]) == (20, 3, 1200) and F["pwv6"]["len_ok"], F["pwv6"])
    check("PWVC header 14 bytes, 20 long, first value 0", (F["pwvc"]["hl"], F["pwvc"]["len"], F["pwvc"]["first"]) == (14, 20, 0), F["pwvc"])
    check("values within Rekordbox's range (0-127)", F["pwv7"]["vmax"] <= 127 and F["pwv6"]["vmax"] <= 127)
    n = detail_counts(lib)
    check("our PWV3, PWV5 and PWV7 have the same number of entries", len(set(n.values())) == 1, n)
    check("150 detail entries a second", abs(n["PWV7"] / res["duration"] - 150) < .1, (n, res["duration"]))
    check("the waveform is not flat: each band moves", all(res["b3"][:, k].std() > 1 for k in range(3)) and all(res["b3_overview"][:, k].std() > 1 for k in range(3)))

    # 3. same audio, Rekordbox's values (WAV / AIFF only: other decoders start the audio a few ms apart)
    if real:
        cor = {k: [] for k in ("detail low", "detail mid", "detail high", "overview low", "overview mid", "overview high")}
        bias = {k: [] for k in cor}
        for f in real:
            if len(cor["detail low"]) >= 6:
                break
            rel = anlz.get_path(f.with_suffix(".DAT").read_bytes()) or ""
            audio = STICK / rel.lstrip("/")
            if pathlib.Path(rel).suffix.lower() not in (".wav", ".aif", ".aiff") or not audio.exists():
                continue
            try:
                y = analyze.decode(audio)
            except Exception:
                continue
            det, ov = analyze.three_band(y)
            d2 = f.read_bytes()
            rb = {t: np.frombuffer(raw[h:], np.uint8).reshape(-1, 3).astype(float) for t, raw, h in chunks(d2) if t in ("PWV7", "PWV6")}
            m = min(len(det), len(rb["PWV7"]))
            for k, band in enumerate(("low", "mid", "high")):
                for kind, ours_, theirs in (("detail", det[:m, k], rb["PWV7"][:m, k]), ("overview", ov[:, k], rb["PWV6"][:, k])):
                    cor[f"{kind} {band}"].append(float(np.corrcoef(ours_.astype(float), theirs)[0, 1])); bias[f"{kind} {band}"].append(float((ours_ - theirs).mean()))
        if cor["detail low"]:
            med = {k: round(float(np.median(v)), 3) for k, v in cor.items()}
            print("correlation with Rekordbox, median of", len(cor["detail low"]), "tracks:", med)
            print("mean difference (ours - Rekordbox, 0-127 scale):", {k: round(float(np.mean(v)), 1) for k, v in bias.items()})
            floor = {"detail low": .9, "detail mid": .75, "detail high": .8, "overview low": .75, "overview mid": .65, "overview high": .75}
            check("our bands follow Rekordbox's for the same audio", all(med[k] >= floor[k] for k in floor), med)
            check("no large level offset against Rekordbox (mean difference within 8 of 127)", all(abs(float(np.mean(v))) <= 8 for v in bias.values()))

    # 4. export: the 2EX goes on the stick next to the DAT the player reads
    usb = tmp / "usb"; usb.mkdir()
    r = exporter.export(con, usb, playlist_ids=[1], artwork=False)
    t = Pdb(str(usb / "PIONEER/rekordbox/export.pdb")).tracks()[0]
    dat = usb / t["analyze_path"].lstrip("/"); ex2 = dat.with_suffix(".2EX")
    check("export.pdb points at the DAT, and the 2EX sits beside it (where the player looks)", dat.exists() and ex2.exists() and dat.with_suffix(".EXT").exists(), t["analyze_path"])
    s = ex2.read_bytes()
    check("on the stick every ANLZ file's PPTH is the track's path on the stick", all(anlz.get_path(p.read_bytes()) == t["file_path"] for p in (dat, dat.with_suffix(".EXT"), ex2)), t["file_path"])
    lib_c = {k: raw for k, raw, _ in chunks(ours)}; usb_c = {k: raw for k, raw, _ in chunks(s)}
    check("PWV7, PWV6 and PWVC on the stick are byte for byte the analysis", all(usb_c.get(k) == lib_c[k] for k in ("PWV7", "PWV6", "PWVC")))
    check("the stick's 2EX parses with pyrekordbox", [x.type for x in AnlzFile.parse(s).tags] == ["PPTH", "PWV7", "PWV6", "PWVC"])
    check("the stick's 2EX keeps Rekordbox's structure", fields(s)["order"] == RECORDED["order"] and fields(s)["size_ok"])
    # the colourway option "RGB only" still leaves the 3-band file off, as before
    usb2 = tmp / "usb2"; usb2.mkdir()
    exporter.export(con, usb2, playlist_ids=[1], artwork=False, colorway="testgreen", drop_3band=True)
    t2 = Pdb(str(usb2 / "PIONEER/rekordbox/export.pdb")).tracks()[0]
    check("with 'drop 3-band' the 2EX is left off, as before", not (usb2 / t2["analyze_path"].lstrip("/")).with_suffix(".2EX").exists())
    con.close()
    shutil.rmtree(tmp, ignore_errors=True)
    print("reference:", src_note)


if __name__ == "__main__":
    main()
    print(f"\n{ok} checks passed, {fail} failed.")
    sys.exit(1 if fail else 0)
