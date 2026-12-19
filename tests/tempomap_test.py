"""SpinList 1.1.0 grid (cratedeck/tempomap.py) on synthetic tracks with exact ground truth (tests/synth_grid.py).
One track per category, in memory, one at a time (~30 s):  .venv/bin/python tests/tempomap_test.py
The full before/after measurement is work/parity_1.1/grid_eval.py (50 tracks)."""
import pathlib
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import numpy as np

import synth_grid as S
from grid_eval import score
from cratedeck import analyze as A, anlz

PICK = ["steady_03", "ramp_0", "cut_2", "shift_1", "hold_0", "start0_2", "start0_5", "dnb_1", "offbeat_0"]
fails = 0


def check(name, ok, info=""):
    global fails
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name, info)


cases = {c["name"]: c for c in S.cases()}
for p in PICK:
    c = next(v for k, v in cases.items() if k.startswith(p))
    x, tr = S.render(c)
    res = A.analyze_x(x, tempo_map=True, key=False, full=False)
    s = score(res, tr)
    check(f"{c['name']}: whole grid within 25 ms", s["full"], f"hit25 {s['hit25']:.3f} extra {s['extra']:.3f}")
    check(f"{c['name']}: beat 1", s["down"] >= .9, f"{s['down']:.2f}")
    if s["start"] is not None:
        check(f"{c['name']}: file start", s["start"])
    if c["kind"] in ("ramp", "cut"):
        check(f"{c['name']}: tempo per beat", res["beat_bpms"] is not None)
        # the ANLZ grid carries a tempo per beat and PQT2 says the tempo varies
        res.update(dict(wf_peak=np.zeros(10), wf_low=np.zeros(10), wf_mid=np.zeros(10), wf_high=np.zeros(10)))
        pqtz, pqt2 = A.grid_chunks(res)
        g = anlz.beat_grid(b"PMAI" + struct.pack(">II", 28, 28 + len(pqtz)) + b"\0" * 16 + pqtz)
        check(f"{c['name']}: PQTZ tempos vary", len({b for _, b, _ in g}) > 1)
        check(f"{c['name']}: PQT2 flag", struct.unpack(">I", pqt2[16:20])[0] == 0x02000002)
    if c["kind"] == "steady":
        old = A.analyze_x(x, tempo_map=False, key=False, full=False)
        check(f"{c['name']}: steady track keeps the 1.0.9 beat times", np.allclose(old["beats_ms"][:len(res["beats_ms"])], res["beats_ms"][:len(old["beats_ms"])], atol=1e-6))
    del x
print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
