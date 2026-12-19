"""HTTP API for the Serato<->CDJ bridge (auto-detect a library, preview a CDJ-USB export).

Gated behind features.BRIDGE_EXPORT (the forward direction): when the flag is off every endpoint answers {"disabled": true}
and the welcome screen falls back to the plain Import / Add-folder cards, so nothing new is exposed until it is judged ready. All
endpoints here are READ-ONLY: detection only checks that paths exist, and the export preview reads the library to predict
what will transfer. Writing a stick is still the existing export flow; reverse write-back stays gated and unbuilt.

  GET  /api/bridge/state                 -> {enabled, can_write_back, directions}
  GET  /api/bridge/detect                -> {enabled, found: [{ecosystem, label, path, reads, maps}], recognised}
  POST /api/bridge/export-preview        {track_ids?, playlist_ids?} -> {enabled, summary, at_risk}
"""
from . import bridge, exporter, features, probe


def _off():
    return dict(disabled=True, enabled=False)


def get(con, parts, q):
    if parts[:2] != ["api", "bridge"]:
        return None
    if not features.BRIDGE_EXPORT:
        return _off()
    tail = parts[2:]
    if tail == ["state"]:
        return dict(enabled=True, can_write_back=False,
                    directions=["serato->cdj", "rekordbox->cdj", "cdj->library (merge)"])
    if tail == ["detect"]:
        found = probe.detect_known_locations()
        return dict(enabled=True, found=found, recognised=bool(found),
                    primary=next((f for f in found if f["reads"]), None))
    return None


def mutate(con, method, parts, body):
    if parts[:2] != ["api", "bridge"]:
        return None
    if not features.BRIDGE_EXPORT:
        return _off()
    if parts[2:] == ["export-preview"] and method == "POST":
        ids = list(body.get("track_ids") or [])
        if body.get("playlist_ids"):
            ids += exporter.playlist_track_ids_all(con, body["playlist_ids"])
        ids = list(dict.fromkeys(ids))
        prev = bridge.export_preview(con, ids)
        prev["enabled"] = True
        return prev
    return None
