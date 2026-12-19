"""Cross-ecosystem Serato <-> rekordbox mapping (cratedeck/crossmap.py), each way, through the REAL byte formats.

Serato -> rekordbox: a Serato cue set is mapped to SpinList cue rows, written into a rekordbox ANLZ (anlz.build_pco2),
read back (anlz.parse_cues_ext), and the slot (0-based -> 1-based), snapped colour, name and loop must survive.
rekordbox -> Serato: a rekordbox palette cue set is mapped to Serato, written into a Markers2 payload (serato_write),
read back (serato_tags.parse_markers2), and the slot (1-based -> 0-based), exact palette colour, name and loop survive.
Run: .venv/bin/python tests/crossmap_test.py"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from cratedeck import anlz, crossmap, serato, serato_tags, serato_write

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("FAIL:", name, extra)


def rb_rgb(cue):
    return (cue["color"] >> 16) & 255, (cue["color"] >> 8) & 255, cue["color"] & 255


# ---------------------------------------------------------------- Serato -> rekordbox (ANLZ), read back
serato_cues = [dict(index=0, ms=250, rgb=0xCB0000, name="Intro"),   # off-palette red -> snaps to the nearest CDJ red
               dict(index=3, ms=4000, rgb=0x0040FF, name="Drop")]
serato_loops = [dict(index=0, start=1000, end=2905, rgb=0x27AAE1, name="Tool", locked=True)]
neutral = crossmap.serato_to_rekordbox(serato_cues, serato_loops)
check("S->rb: Serato slot 0/3 become rekordbox pads 1/4", sorted(c["num"] for c in neutral if c["kind"] == "hot") == [1, 4],
      [c["num"] for c in neutral if c["kind"] == "hot"])
check("S->rb: colours snapped onto the CDJ palette", all(c["color"] in serato.CDJ_HOT for c in neutral if c["kind"] == "hot"),
      [hex(c["color"]) for c in neutral])

# write into a rekordbox ANLZ EXT and read it back, as a CDJ would
hot = [c for c in neutral if c["kind"] == "hot"]
mem = [c for c in neutral if c["kind"] in ("loop", "memory")]
import struct
hdr = b"PMAI" + struct.pack(">II", 28, 0) + struct.pack(">IIII", 1, 0x10000, 0x10000, 0)
ext = anlz.build(hdr, [anlz.ppth_chunk("/x.wav"), anlz.build_pco2("hot", hot), anlz.build_pco2("memory", mem)])
readback = anlz.parse_cues_ext(ext)
rb_hot = sorted([q for q in readback if q["list"] == "hot"], key=lambda q: q["hot_cue"])
check("S->rb->read: pads, positions, names survived", [(q["hot_cue"], q["time"], q["comment"]) for q in rb_hot]
      == [(1, 250, "Intro"), (4, 4000, "Drop")], [(q["hot_cue"], q["time"], q["comment"]) for q in rb_hot])
check("S->rb->read: snapped colours survived into the ANLZ", [((q["rgb"][0] << 16) | (q["rgb"][1] << 8) | q["rgb"][2]) for q in rb_hot]
      == [c["color"] for c in sorted(hot, key=lambda c: c["num"])], [q["rgb"] for q in rb_hot])
rb_loop = [q for q in readback if q["type"] == 2]
check("S->rb->read: the loop survived with its length + name", rb_loop and rb_loop[0]["loop_time"] - rb_loop[0]["time"] == (2905 - 1000)
      and rb_loop[0]["comment"] == "Tool", rb_loop)

# ---------------------------------------------------------------- rekordbox -> Serato (Markers2), read back
rb_cues = [dict(kind="hot", num=1, start_ms=250, end_ms=-1, color=0xE62828, comment="Intro"),
           dict(kind="hot", num=4, start_ms=4000, end_ms=-1, color=0x305AFF, comment="Drop"),
           dict(kind="loop", num=0, start_ms=1000, end_ms=2905, color=0x00E0FF, comment="Tool")]
scues, sloops = crossmap.rekordbox_to_serato(rb_cues)
check("rb->S: rekordbox pads 1/4 become Serato slots 0/3", sorted(c["index"] for c in scues) == [0, 3], [c["index"] for c in scues])
payload = serato_write.build_markers2(scues, sloops)
back = serato_tags.parse_markers2(payload)
check("rb->S->read: slots, positions, names survived", [(c["index"], c["ms"], c["name"]) for c in back["cues"]]
      == [(0, 250, "Intro"), (3, 4000, "Drop")], back["cues"])
check("rb->S->read: exact palette colours survived (no re-snap needed)", [c["rgb"] for c in back["cues"]] == [0xE62828, 0x305AFF],
      [hex(c["rgb"]) for c in back["cues"]])
check("rb->S->read: the loop survived with length + name + colour", back["loops"]
      and (back["loops"][0]["end"] - back["loops"][0]["start"], back["loops"][0]["name"], back["loops"][0]["rgb"]) == (1905, "Tool", 0x00E0FF),
      back["loops"])

# ---------------------------------------------------------------- a full S -> rb -> S cycle keeps the authored shape
cycle = crossmap.rekordbox_to_serato(crossmap.serato_to_rekordbox(serato_cues, serato_loops)[0:])
cyc_cues, cyc_loops = cycle
check("cycle S->rb->S: slots preserved", sorted(c["index"] for c in cyc_cues) == [0, 3], [c["index"] for c in cyc_cues])
check("cycle S->rb->S: names + loop preserved", {c["name"] for c in cyc_cues} == {"Intro", "Drop"} and cyc_loops
      and cyc_loops[0]["name"] == "Tool", (cyc_cues, cyc_loops))

print(f"crossmap (Serato<->rekordbox) tests: {ok} ok, {fail} failed")
sys.exit(1 if fail else 0)
