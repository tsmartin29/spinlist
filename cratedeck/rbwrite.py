"""rekordbox direction of the bridge: sync a gig's CDJ-side edits back toward rekordbox, non-destructively.

For a rekordbox DJ the wedge is not laptop-free club play (they already play CDJs) -- it is (1) a better grid / key, because
SpinList's own analysis is the arbiter, and (2) a clean sync-back after the night, because the CDJs write cue / memory
edits onto the exported USB and rekordbox's own re-import tends to lose or duplicate them. This module reuses the neutral
merge engine (bridge.merge_cues through syncback) and frames it for rekordbox:

  * the READ path (safe, always on): read the played USB (export.pdb + ANLZ), merge its authored cue / loop edits into the
    library's rekordbox mirror by stable identity, surface conflicts -- see writeback_plan();
  * the WRITE path (gated): rewriting the DJ's actual rekordbox master.db is destructive and must stay behind the flag; it
    never runs without features.BRIDGE_WRITEBACK (the reverse direction) AND an explicit opt-in, and it never touches the
    original without a dated backup first. It is not implemented yet and write_master_db() refuses clearly instead of guessing.
"""
import pathlib
import shutil
import time

from . import features, syncback


def writeback_plan(con, target, track_ids=None):
    """What would be synced back toward rekordbox from a played USB: the non-destructive merge plan (added cues, surfaced
    conflicts, the merged authored set per track). Read-only. `can_write_master_db` reports whether the gated DB write is
    even possible right now; it is not performed here."""
    plan = syncback.plan(con, target, track_ids)
    if "error" in plan:
        return plan
    plan["direction"] = "rekordbox"
    plan["can_write_master_db"] = bool(features.BRIDGE_WRITEBACK)
    plan["note"] = ("Review the conflicts, then apply the merge to your library. Writing changes straight back into "
                    "rekordbox's own database is gated and not enabled.")
    return plan


def apply_merge(con, target, track_ids):
    """Apply the SAFE merge into the library (the rekordbox mirror): add the gig's new cues, leave conflicts for the person.
    Takes a snapshot first (through syncback.apply_merge). Does NOT touch rekordbox's master.db."""
    return syncback.apply_merge(con, target, track_ids)


def write_master_db(master_db_path, plan, enable=False):
    """GATED: write merged cues back into a rekordbox master.db. Refuses unless the bridge flag is on AND the caller opts in
    explicitly, and it always backs the database up (dated .bak) before any write. The actual rekordbox 6/7 DB write (the
    encrypted SQLCipher schema) is not implemented yet, so this raises a clear, honest error rather than half-doing it. No
    original is ever modified here."""
    if not (features.BRIDGE_WRITEBACK and enable):
        raise PermissionError("Writing back into rekordbox's own database is turned off. Nothing was changed.")
    master_db_path = pathlib.Path(master_db_path)
    if master_db_path.is_file():                      # belt and braces: never overwrite without a dated backup
        bak = master_db_path.with_name(master_db_path.name + time.strftime(".%Y-%m-%d_%H%M%S.bak"))
        shutil.copy2(master_db_path, bak)
    raise NotImplementedError("Direct rekordbox master.db write-back is not available yet; use Apply merge to update "
                              "your SpinList library instead.")
