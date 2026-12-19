"""Release switches (14 Oct 2026).

CDJ_EXPORT_V2: the CDJ-export changes that came with 1.0.8 (0.5-step tempos in the library and on the stick, the extended beat grid
PQT2 in .EXT files, the player menu and DJ name, and the written index that saves reading files back off the stick). They need a
CDJ test. With the switch off, SpinList analyses and exports exactly as 1.0.7 did (byte-identical sticks, proven by
tests/export_v1_compat_test.py against the installed 1.0.7 engine), and the player-menu step is hidden in the export window.
Flip the default here for the fallback build; SPINLIST_CDJ_EXPORT_V2=0/1 overrides it for tests.
"""
import os

CDJ_EXPORT_V2 = os.environ.get("SPINLIST_CDJ_EXPORT_V2", "1") != "0"

# STEMS (18 Oct 2026): stem splitting and "Stems from Your Library" (stems.py, stem_queue.py, splitter.py, ui/stems.js). Off until
# ClubSplit's quality is good enough; SPINLIST_STEMS=1 turns it on (dev builds, tests, test apps).
STEMS = os.environ.get("SPINLIST_STEMS", "0") == "1"

# LINK_EXPORT (18 Oct 2026): Pro DJ Link source for CDJs on Ethernet (prolink/, routes_prolink.py, ui/prolink.js). Off in 1.1.0 until a
# CDJ test: the API answers {enabled: false}, nothing listens on the network and the header button is never shown.
# SPINLIST_LINK_EXPORT=1 turns it on (dev builds, tests, test apps).
LINK_EXPORT = os.environ.get("SPINLIST_LINK_EXPORT", "0") == "1"

# SERATO_BRIDGE (22 Oct 2026): the two-way Serato <-> rekordbox/CDJ sync/merge engine (bridge.py). SpinList's own analysis is the
# arbiter for DERIVED data (beat grid, tempo, key, phrase map); AUTHORED data (manual hot cues, named loops, custom colours, crate
# names/order) is carried 1:1 and merged by stable track identity with conflicts surfaced. The pure engine (bridge.py) and the
# forward export preservation are always available to callers and tests, flag or not.
#
# SPLIT into two ONE-WAY switches (23 Oct 2026) so the forward path can ship before the reverse path is ready:
#   BRIDGE_EXPORT    forward: Serato/rekordbox -> CDJ USB. Gates the "Make a CDJ USB" welcome card, library auto-detect and the
#                    pre-write export preview (routes_bridge.py, ui/bridge.js). READ-ONLY toward the DJ's library: it only reads
#                    their Serato/rekordbox library and predicts/writes a CDJ stick through the existing export flow.
#   BRIDGE_WRITEBACK reverse: write authored edits back into the DJ's OWN Serato/rekordbox database (rbwrite.write_master_db). This
#                    direction is destructive to the DJ's library and is not implemented yet; it stays gated until the round-trip
#                    parity tests are green on real libraries.
# Legacy SPINLIST_SERATO_BRIDGE=1 still turns BOTH directions on (dev builds, tests, test apps). The normal product build
# ships with BOTH off unless a release build bakes a direction on. SERATO_BRIDGE stays as an alias = "either direction on".
def _bridge_flag(name, default):
    v = os.environ.get(name)
    return default if v is None else (v not in ("0", "", "false", "False"))

_LEGACY_BRIDGE = os.environ.get("SPINLIST_SERATO_BRIDGE", "0") == "1"
BRIDGE_EXPORT = _bridge_flag("SPINLIST_BRIDGE_EXPORT", _LEGACY_BRIDGE)
BRIDGE_WRITEBACK = _bridge_flag("SPINLIST_BRIDGE_WRITEBACK", _LEGACY_BRIDGE)
SERATO_BRIDGE = BRIDGE_EXPORT or BRIDGE_WRITEBACK
