"""Cross-ecosystem mapping: Serato <-> rekordbox authored data, through SpinList's neutral model.

The two apps describe the same cue differently, so a faithful bridge has to translate, not copy:

  hot-cue slot   Serato numbers pads from 0; rekordbox / the CDJs number them from 1. SpinList's own cue rows use the
                 rekordbox 1-based numbering, so SpinList is the neutral middle: Serato index i <-> SpinList num i+1.
  colour         Serato stores an arbitrary 24-bit RGB; rekordbox/CDJ shows one of 16 palette colours. Serato -> rekordbox
                 snaps to the nearest palette colour (serato.cue_color, perceptual Lab distance); a rekordbox palette
                 colour is already valid RGB and travels to Serato unchanged.
  name / loop    carried 1:1 both ways (loop name + start + end + lock).
  key            reconciled to SpinList's own detector (the arbiter), never taken from either app -- this lives in the
                 analysis layer, not here; crossmap only translates the AUTHORED layer.

So the neutral form is a SpinList cue dict (kind/num/start_ms/end_ms/color/comment, 1-based pads, palette colours). This
module is the single place that knows each app's quirks, which keeps the forward, reverse and round-trip paths honest.
"""
from . import serato, serato_write


# ------------------------------------------------------------------ Serato -> neutral (SpinList)
def serato_to_neutral(cues=(), loops=()):
    """Serato Markers2 cues/loops (as serato_tags.parse_markers2 returns them) -> SpinList cue rows.
    cues:  dict(index, ms, rgb, name);  loops: dict(index, start, end, rgb, name, locked)."""
    out = []
    for c in cues:
        out.append(dict(kind="hot", num=int(c["index"]) + 1, start_ms=int(c["ms"]), end_ms=-1,
                        color=serato.cue_color(c.get("rgb")), comment=c.get("name") or ""))
    for l in loops:
        out.append(dict(kind="loop", num=0, start_ms=int(l["start"]), end_ms=int(l["end"]),
                        color=serato.cue_color(l.get("rgb")), comment=l.get("name") or ""))
    return out


# ------------------------------------------------------------------ neutral (SpinList) -> Serato
def neutral_to_serato(cues):
    """SpinList cue rows -> Serato cues + loops (serato_write.db_cues_to_serato: 1-based pads -> 0-based slots, named
    memory cues onto free slots, derived auto cues dropped)."""
    return serato_write.db_cues_to_serato(cues)


# ------------------------------------------------------------------ neutral <-> rekordbox
# rekordbox/CDJ uses SpinList's own numbering and palette, so the neutral form already IS the rekordbox form: writing is
# exporter.make_anlz_files (anlz.build_pco2) and reading is anlz.parse_cues_ext. These wrappers name the direction so
# callers read clearly; they intentionally do no work beyond a passthrough / tidy.
def neutral_to_rekordbox(cues):
    """SpinList cue rows as rekordbox wants them (already 1-based pads + palette colours)."""
    return [dict(c) for c in cues]


def rekordbox_to_neutral(anlz_cues):
    """ANLZ cue dicts (anlz.parse_cues_ext, already library-shaped by pullback/verify) -> SpinList cue rows."""
    return [dict(c) for c in anlz_cues]


# ------------------------------------------------------------------ app to app
def serato_to_rekordbox(cues=(), loops=()):
    """Serato authored cues/loops straight to rekordbox (SpinList) cue rows."""
    return neutral_to_rekordbox(serato_to_neutral(cues, loops))


def rekordbox_to_serato(cues):
    """rekordbox (SpinList) cue rows straight to Serato cues + loops."""
    return neutral_to_serato(rekordbox_to_neutral(cues))
