"""Unit tests for the Serato <-> rekordbox/CDJ sync/merge engine (cratedeck/bridge.py).

Pure logic, no I/O: stable identity, authored/derived split, grid reconciliation, snapping authored cues onto the
reconciled grid within tolerance (never off the DJ's spot), and merging two sides by identity with conflicts surfaced.
Run: .venv/bin/python tests/bridge_test.py"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from cratedeck import bridge

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("FAIL:", name, extra)


def hot(num, ms, color=-1, name=""):
    return dict(kind="hot", num=num, start_ms=ms, end_ms=-1, color=color, comment=name)


def loop(ms, end, color=-1, name=""):
    return dict(kind="loop", num=0, start_ms=ms, end_ms=end, color=color, comment=name)


def mem(ms, name=""):
    return dict(kind="memory", num=0, start_ms=ms, end_ms=-1, color=-1, comment=name)


# ---------------------------------------------------------------- stable identity
sha_a = bridge.stable_id({"sha1": "abc123", "artist": "X", "title": "Y", "duration": 300})
sha_b = bridge.stable_id({"sha1": "abc123", "artist": "DIFFERENT", "title": "ALSO DIFFERENT", "duration": 1})
check("identity: same content hash matches whatever the tags say", sha_a == sha_b and sha_a.startswith("h:"))
m1 = bridge.stable_id({"artist": "Kölsch", "title": "Grey (Original Mix)", "duration": 412.4})
m2 = bridge.stable_id({"artist": "KÖLSCH ", "title": "grey (original mix)", "duration": 412.0})
check("identity: no hash -> artist+title+length, move/case/punctuation tolerant", m1 == m2 and m1.startswith("m:"), (m1, m2))
check("identity: different length -> different id", m1 != bridge.stable_id({"artist": "Kölsch", "title": "Grey (Original Mix)", "duration": 420}))

# ---------------------------------------------------------------- authored vs derived
auto = mem(1000, bridge.AUTO_PREFIX + "Drop")
djmem = mem(2000, "MY INTRO")
a, d = bridge.classify([hot(1, 500), loop(1000, 2000), auto, djmem])
check("classify: hot cues, loops and named memory cues are authored", {c["kind"] for c in a} == {"hot", "loop", "memory"} and len(a) == 3, a)
check("classify: SpinList's own auto memory cue is derived", d == [auto], d)
check("is_authored: unnamed memory cue is derived", not bridge.is_authored(mem(500, "")))

# ---------------------------------------------------------------- derived: our grid is the arbiter
our = [0.0, 500.0, 1000.0, 1500.0]
ser = [12.0, 512.0, 1012.0, 1512.0]       # Serato sits 12 ms late
rb = [-5.0, 495.0, 995.0, 1495.0]         # rekordbox 5 ms early
rec = bridge.reconcile_grid(our, ser, rb)
check("reconcile: beats are SpinList's own", rec["beats_ms"] == our)
check("reconcile: reports Serato's offset (+12)", rec["serato_offset_ms"] == 12.0, rec)
check("reconcile: reports rekordbox's offset (-5)", rec["rb_offset_ms"] == -5.0, rec)
check("reconcile: an app with no grid -> offset None", bridge.reconcile_grid(our, None, [])["serato_offset_ms"] is None)

# ---------------------------------------------------------------- snap authored cues onto the grid, within tolerance
beats = [i * 500.0 for i in range(40)]    # 120 BPM, a beat every 500 ms
near = hot(1, 1007)                       # 7 ms off a beat -> snaps
far = hot(2, 1120)                        # 120 ms off -> the DJ's deliberate off-beat cue, left alone
snapped, moved = bridge.quantize([near, far], beats, tol_ms=bridge.CUE_TOL_MS)
check("quantize: a cue within tolerance snaps onto the beat", snapped[0]["start_ms"] == 1000, snapped[0])
check("quantize: a cue past tolerance is never moved off the DJ's spot", snapped[1]["start_ms"] == 1120, snapped[1])
check("quantize: the move is reported", len(moved) == 1 and moved[0]["by_ms"] == -7, moved)
lp = loop(2008, 4011)                     # both ends within tolerance of beats 2000 and 4000
sl, _ = bridge.quantize([lp], beats)
check("quantize: a loop's start and end both snap", sl[0]["start_ms"] == 2000 and sl[0]["end_ms"] == 4000, sl[0])
check("quantize: no grid -> cue unchanged", bridge.quantize([hot(1, 1234)], [])[0][0]["start_ms"] == 1234)

# ---------------------------------------------------------------- merge two sides by identity
base = [hot(1, 1000, 0xE62828, "Intro"), hot(2, 5000, 0x305AFF, "Drop"), loop(8000, 10000, name="Tool")]
# incoming (a gig edit on the CDJs): slot 1 agrees, slot 2 moved + recoloured (conflict), slot 3 is new, the loop agrees
incoming = [hot(1, 1004, 0xE62828, "Intro"), hot(2, 5200, 0xFF127B, "Drop"), hot(3, 12000, 0x28E214, "Outro"),
            loop(8000, 10000, name="Tool")]
r = bridge.merge_cues(base, incoming)
check("merge: agreeing slot kept once, not duplicated", sum(1 for c in r["merged"] if c["kind"] == "hot" and c["num"] == 1) == 1)
check("merge: a new slot from the gig is added", any(c["num"] == 3 for c in r["merged"]) and len(r["added_from_incoming"]) == 1, r["stats"])
check("merge: the moved + recoloured slot is a conflict, not overwritten",
      len(r["conflicts"]) == 1 and r["conflicts"][0]["num"] == 2 and set(r["conflicts"][0]["changed"]) == {"position", "color"}, r["conflicts"])
check("merge: on a conflict the base version is kept in the auto-merge",
      next(c for c in r["merged"] if c["num"] == 2)["start_ms"] == 5000)
check("merge: the agreeing loop is kept once", sum(1 for c in r["merged"] if c["kind"] == "loop") == 1, r["merged"])
check("merge: no cue lost or duplicated", len(r["merged"]) == 4, r["merged"])

# a name-only change is still a conflict (never silently overwrite the DJ's label)
r2 = bridge.merge_cues([hot(1, 1000, 0xE62828, "Intro")], [hot(1, 1002, 0xE62828, "Build")])
check("merge: a renamed cue is flagged, not overwritten", len(r2["conflicts"]) == 1 and r2["conflicts"][0]["changed"] == ["name"], r2["conflicts"])
# an empty base takes everything from the incoming side without conflict
r3 = bridge.merge_cues([], incoming)
check("merge: an empty side takes the other side whole, no conflicts", len(r3["merged"]) == 4 and not r3["conflicts"], r3["stats"])

# ---------------------------------------------------------------- crate order diff
o = bridge.diff_order([1, 2, 3, 4], [2, 3, 4, 5])
check("order: added / removed tracks found", o["added"] == [5] and o["removed"] == [1])
check("order: a pure reordering is detected", bridge.diff_order([1, 2, 3], [3, 2, 1])["reordered"])
check("order: same order -> not reordered", not bridge.diff_order([1, 2, 3], [1, 2, 3])["reordered"])

print(f"bridge engine tests: {ok} ok, {fail} failed")
sys.exit(1 if fail else 0)
