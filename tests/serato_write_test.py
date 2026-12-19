"""Serato tag WRITER (cratedeck/serato_write.py), the reverse direction of the bridge.

Proves that what the writer produces, the real reader (serato_tags.parse_markers2) reads back identically: hot cues with
slot / position / colour / name, saved loops with length / colour / name / lock, the track colour and the BPM lock. Also
checks the SpinList-cues -> Serato mapping (1-based pads -> 0-based slots, loops, named memory cues onto free slots).
Run: .venv/bin/python tests/serato_write_test.py"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from cratedeck import serato_tags, serato_write

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("FAIL:", name, extra)


# ---------------------------------------------------------------- writer -> reader round trip
cues = [dict(index=0, ms=250, rgb=0xCC0000, name="Intro"), dict(index=3, ms=4000, rgb=0x0000CC, name="Drop")]
loops = [dict(index=0, start=1000, end=2935, rgb=0x27AAE1, name="Tool", locked=True)]
payload = serato_write.build_markers2(cues, loops, color=0xFF9900, bpm_lock=True)
got = serato_tags.parse_markers2(payload)

check("cues: count + slots + positions", [(c["index"], c["ms"]) for c in got["cues"]] == [(0, 250), (3, 4000)], got["cues"])
check("cues: colours survive", [c["rgb"] for c in got["cues"]] == [0xCC0000, 0x0000CC], [hex(c["rgb"]) for c in got["cues"]])
check("cues: names survive", [c["name"] for c in got["cues"]] == ["Intro", "Drop"], got["cues"])
check("loops: position + length", got["loops"] and (got["loops"][0]["start"], got["loops"][0]["end"]) == (1000, 2935), got["loops"])
check("loops: colour + name + lock", got["loops"][0]["rgb"] == 0x27AAE1 and got["loops"][0]["name"] == "Tool" and got["loops"][0]["locked"], got["loops"])
check("track colour survives", got["color"] == 0xFF9900, got["color"])
check("BPM lock survives", got["bpm_lock"] is True, got["bpm_lock"])

# unicode names and an empty set
p2 = serato_write.build_markers2([dict(index=1, ms=500, rgb=0x10B176, name="Café ☢")], [])
check("unicode cue name round-trips", serato_tags.parse_markers2(p2)["cues"][0]["name"] == "Café ☢")
empty = serato_tags.parse_markers2(serato_write.build_markers2([], []))
check("empty markers2 is valid and has no cues", empty["cues"] == [] and empty["loops"] == [])

# ---------------------------------------------------------------- SpinList cues -> Serato mapping
db_cues = [
    dict(kind="hot", num=1, start_ms=250, end_ms=-1, color=0xE62828, comment="Intro"),
    dict(kind="hot", num=4, start_ms=4000, end_ms=-1, color=0x305AFF, comment="Drop"),
    dict(kind="loop", num=0, start_ms=1000, end_ms=2935, color=0x27AAE1, comment="Tool"),
    dict(kind="memory", num=0, start_ms=8000, end_ms=-1, color=-1, comment="My Switch"),   # authored (named) -> a Serato cue
    dict(kind="memory", num=0, start_ms=9000, end_ms=-1, color=-1, comment="Auto · Drop"),  # derived -> dropped
]
scues, sloops = serato_write.db_cues_to_serato(db_cues)
check("map: 1-based pads become 0-based Serato slots", sorted(c["index"] for c in scues if c["ms"] in (250, 4000)) == [0, 3],
      [(c["index"], c["ms"]) for c in scues])
check("map: the loop is carried", len(sloops) == 1 and sloops[0]["start"] == 1000 and sloops[0]["end"] == 2935, sloops)
switch = [c for c in scues if c["name"] == "My Switch"]
check("map: a named memory cue becomes a Serato cue on the first free slot", len(switch) == 1 and switch[0]["index"] == 1,
      [(c["index"], c["name"]) for c in scues])
check("map: the free slot chosen avoids used pads", sorted(c["index"] for c in scues) == [0, 1, 3], sorted(c["index"] for c in scues))
check("map: SpinList's own auto (derived) memory cue is NOT written", all(c["name"] != "Auto · Drop" for c in scues), scues)

# full convenience path reads back
full = serato_tags.parse_markers2(serato_write.markers2_for_track(db_cues, color=0x123456, bpm_lock=False))
check("convenience: markers2_for_track reads back with colour + the mapped cues", full["color"] == 0x123456
      and {c["name"] for c in full["cues"]} == {"Intro", "Drop", "My Switch"}, full["cues"])

print(f"serato writer tests: {ok} ok, {fail} failed")
sys.exit(1 if fail else 0)
