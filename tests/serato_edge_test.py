"""Edge cases for SpinList's Serato reader (serato_tags.py, serato_db.py, serato_timeline.py): damaged and truncated tags, Unicode,
empty and nested crates, several drives, tempo-change grids, big libraries, and the real tag bytes Serato DJ Lite 5.0 wrote on
19 Oct 2026. The cases are shared, file for file, with the public serato-reader package (tests/serato_edge/shared_cases.py).

Run (small, under 1.5 GB):
  HEAVY_LIGHT=1 ~/.config/clubplugins/memguard/heavyrun "serato-edge: tests" nice -n 15 .venv/bin/python tests/serato_edge_test.py"""
import os
import pathlib
import shutil
import sys
import tempfile
import traceback

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "serato_edge"))
import safe_home
TMP = safe_home.use_temp_home("sl_serato_edge_")
os.environ["BOOTHPROOF_NO_REVEAL"] = "1"
from cratedeck import db, serato, serato_db, serato_tags, serato_timeline
safe_home.verify(db)
import shared_cases


class R(object):
    tlv_parse = staticmethod(serato_db.parse)
    read_tags = staticmethod(serato_tags.read)
    parse_markers2 = staticmethod(serato_tags.parse_markers2)
    parse_markers_legacy = staticmethod(serato_tags.parse_markers_legacy)
    parse_beatgrid = staticmethod(serato_tags.parse_beatgrid)
    parse_tempo_map = staticmethod(serato_tags.parse_tempo_map)
    parse_autotags = staticmethod(serato_tags.parse_autotags)
    grid_beats = staticmethod(serato_tags.grid_beats)
    timeline_case = staticmethod(serato_timeline.case_of)

    @staticmethod
    def load(folder, root="/"):
        lib = serato_db.load(folder, root)
        tracks = [dict(path=r["path"], title=r.get("tsng") or None, artist=r.get("tart") or None, album=r.get("talb") or None,
                       genre=r.get("tgen") or None, bpm=serato_db.num(r.get("tbpm")), key=r.get("tkey") or None, date_added=serato._date(r))
                  for r in lib.tracks]
        smart = {n: dict(match_all=s["match_all"], live=s["live"],
                         rules=[dict(field_id=x["field"], cond=x["cond"], text=x["text"], number=x["number"], date=x["date"]) for x in s["rules"]])
                 for n, s in lib.smart.items()}
        return dict(tracks=tracks, crates=lib.crates, smart=smart, errors=lib.errors)

    @staticmethod
    def find(home, volumes):
        return [(str(f), r) for f, r in serato_db.find(home, volumes)]


class Temp(object):
    def __init__(self):
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="sl_edge_", dir=str(TMP)))
        self.n = 0

    def mk(self):
        self.n += 1
        p = self.root / ("d%d" % self.n)
        p.mkdir()
        return p


def tempo_map_import(t):
    """A file with only a Serato 5 Tempo Map (no BeatGrid) goes through the whole import: grid, cue, idempotent re-import, files untouched."""
    import json
    import fixtures_writer as W
    root = t.mk()
    (root / "m").mkdir()
    p = root / "m" / "t.wav"
    W.make_wav(p, W.click_pcm([1.0 + k * 60 / 124 for k in range(60)], 30.0),
               tag=W.mp3_tag(cues=[(0, 17343, 0xCC0000, "A")], tempo=(1.9669027366724656, 124.00172505757646), auto=124.0))
    folder = W.make_library(root / "lib", [dict(pfil=str(p)[1:], tsng="T", ttyp="wave", uadd=1700000000)])
    before = shared_cases.tree_hash(root)
    con = db.connect()
    st = serato.import_serato(con, libraries=[(folder, "/")])
    res = []
    res.append(("tempo map import: one track, one grid, one cue", (st["tracks"], st["grids"], st["cues"]) == (1, 1, 1), st))
    g = json.loads(con.execute("select grid from serato_tracks").fetchone()[0])
    res.append(("tempo map import: the grid is the map's marker", len(g) == 1 and abs(g[0]["pos"] - 1.9669027366724656) < 1e-12
                and abs(g[0]["bpm"] - 124.00172505757646) < 1e-12, g))
    res.append(("tempo map import: the cue is at 17,343 ms", con.execute("select start_ms from cues").fetchone()[0] == 17343, None))
    st2 = serato.import_serato(con, libraries=[(folder, "/")])
    res.append(("tempo map import: re-import adds nothing", st2["tracks"] == 0 and con.execute("select count(*) from cues").fetchone()[0] == 1, st2))
    res.append(("tempo map import: Serato's files and the audio are byte-identical afterwards", shared_cases.tree_hash(root) == before, None))
    return res


def main():
    ok = fail = 0
    t = Temp()
    for name, fn in shared_cases.CASES:
        try:
            fn(R, t)
            ok += 1
        except Exception as e:
            fail += 1
            print("FAIL:", name, "-", type(e).__name__, str(e)[:300], flush=True)
    for name, cond, extra in tempo_map_import(t):
        if cond:
            ok += 1
        else:
            fail += 1
            print("FAIL:", name, extra, flush=True)
    print("serato edge cases: %d passed, %d failed" % (ok, fail), flush=True)
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
