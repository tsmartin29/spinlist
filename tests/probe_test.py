"""Drop-a-library harness (cratedeck/probe.py): detect -> import -> export -> forward report -> round-trip smoke test.

Uses a synthetic Serato library (serato_fixtures.py). A fast `prepare` hook stands in for the neural waveform pass (the
harness runs the real analysis in production). Asserts the harness recognises the ecosystem, reports forward integrity
with no authored loss, and the round-trip smoke test sees the simulated CDJ edit as a conflict (non-destructive).
Also checks a stub ecosystem reports "recognised, adapter pending" rather than failing.
Run: .venv/bin/python tests/probe_test.py"""
import os
import pathlib
import struct
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home

TMP = safe_home.use_temp_home("sl_probe_")
os.environ["BOOTHPROOF_NO_REVEAL"] = "1"
from cratedeck import anlz, db, probe, serato
safe_home.verify(db)
import serato_fixtures as F

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("FAIL:", name, extra, flush=True)


def fast_prepare(con):
    """Stand in for analyze_imported: a faithful ANLZ template per track, fast and deterministic."""
    hdr = b"PMAI" + struct.pack(">II", 28, 0) + struct.pack(">IIII", 1, 0x10000, 0x10000, 0)
    for r in con.execute("select id from tracks where missing=0").fetchall():
        tid = r[0]
        g = serato.serato_grid_ms(con, tid)
        d = pathlib.Path(TMP) / "anlz" / str(tid)
        d.mkdir(parents=True, exist_ok=True)
        ppth = anlz.ppth_chunk(serato.SERATO_PPTH)
        pqtz, pqt2 = serato.grid_chunks(*g) if g else (None, None)
        chunks_dat = [ppth] + ([pqtz] if pqtz else []) + [anlz.build_pcob("hot", []), anlz.build_pcob("memory", [])]
        chunks_ext = [ppth, anlz.build_pco2("hot", []), anlz.build_pco2("memory", [])] + ([pqt2] if pqt2 else [])
        (d / "ANLZ0000.DAT").write_bytes(anlz.build(hdr, chunks_dat))
        (d / "ANLZ0000.EXT").write_bytes(anlz.build(hdr, chunks_ext))
        con.execute("update tracks set anlz=?, analysis_ver=null where id=?", (str(d), tid))
    con.commit()
    return dict(analyzed=0)


def main():
    root = pathlib.Path(TMP) / "SeratoLib"
    music = root / "Music"
    music.mkdir(parents=True)
    home = root / "_Serato_"
    (home / "Subcrates").mkdir(parents=True)
    x = F.kicks(F.steady(126.0, 0.2, 16.0), 16.0)
    wav_src = pathlib.Path(TMP) / "a.wav"
    F.make_wav(wav_src, x)
    t1 = music / "alpha.wav"
    m2 = F.markers2(cues=[(0, 250, 0xCC0000, "Intro"), (3, 4000, 0x0000CC, "Drop")],
                    loops=[(0, 1000, 2935, 0x27AAE1, "Tool", True)], color=0xFF9999)
    F.add_id3_chunk_wav(wav_src, t1, F.id3v24({"Serato Markers2": m2, "Serato BeatGrid": F.beatgrid([(0.2, 126.0)])}))
    rel1 = str(t1)[1:]
    (home / "database V2").write_bytes(F.database([{"ttyp": "wav", "pfil": rel1, "tsng": "Alpha", "tart": "DJ A",
                                                    "tgen": "House", "tbpm": "126.00", "tkey": "8A", "tlen": "06:00.00", "uadd": 1640000000}]))
    (home / "Subcrates" / "Set.crate").write_bytes(F.crate([rel1]))

    rep = probe.run(root, workdir=pathlib.Path(TMP) / "work", prepare=fast_prepare)
    check("probe: recognised the Serato library", rep["recognised"] and rep["ecosystem"] == "serato", rep)
    check("probe: imported the track + cues", rep["import"]["tracks"] == 1 and rep["import"]["cues"] == 2, rep.get("import"))
    check("probe: forward integrity OK, no authored loss", rep["forward"]["ok"] and not rep["forward"]["losses"], rep["forward"])
    check("probe: the crate exported with its order", not rep["forward"]["crates"], rep["forward"]["crates"])
    check("probe: round-trip smoke test flags the simulated edit as a conflict",
          rep["roundtrip"]["ok"] and rep["roundtrip"]["conflicts"] == 1, rep.get("roundtrip"))
    check("probe: overall ok", rep["ok"], rep)

    # a stub ecosystem is recognised but reported as pending, not an error
    nml = pathlib.Path(TMP) / "collection.nml"
    nml.write_bytes(b"<NML/>")
    rep2 = probe.run(nml, workdir=pathlib.Path(TMP) / "work2")
    check("probe: Traktor recognised but reported as a stub", rep2["recognised"] and rep2["ecosystem"] == "traktor"
          and "forward" not in rep2 and "stub" in rep2["note"].lower(), rep2)

    # an unrelated path is cleanly "not recognised"
    (pathlib.Path(TMP) / "random").mkdir(exist_ok=True)
    rep3 = probe.run(pathlib.Path(TMP) / "random", workdir=pathlib.Path(TMP) / "work3")
    check("probe: an unknown folder is not recognised", not rep3["recognised"], rep3)

    print(f"probe harness tests: {ok} ok, {fail} failed", flush=True)
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
