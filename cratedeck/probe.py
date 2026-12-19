"""Drop-a-library-here harness: point it at any DJ library and get a forward + round-trip losses / conflicts report.

A tester on any ecosystem can run this without the main UI being wired: it detects the ecosystem (ecosystems.py), imports
what it can into a throwaway SpinList library, exports a CDJ-ready USB to a temp folder, reads that stick back and diffs
it against the library (verify.py) for the forward integrity report, and -- when asked -- simulates a CDJ-side cue edit on
the stick and runs the non-destructive sync-back (syncback.py) to show the merge / conflict behaviour. Read-only toward
the tester's files: it imports from copies and writes only inside its own temp workdir.

It is deliberately a function (+ a __main__), not a UI: `python -m cratedeck.probe /path/to/library`.
"""
import os
import pathlib
import struct
import tempfile


def detect_known_locations(home=None, volumes="/Volumes", extra_roots=None):
    """Scan the usual places a DJ library lives and report what SpinList recognises -- read-only, no files are opened
    beyond checking they exist. Returns a de-duplicated list of dict(ecosystem, label, path, reads, maps), real adapters
    first (reads=True), then detected-only stubs. `extra_roots` lets a test point the scan at a temp folder."""
    from . import ecosystems
    home = pathlib.Path(home or pathlib.Path("~").expanduser())
    vols = pathlib.Path(volumes)
    candidates = [
        home / "Music" / "_Serato_",                                        # Serato (Mac)
        home / "Library" / "Pioneer" / "rekordbox" / "master.db",           # rekordbox 6/7 database
        home / "Music" / "Engine Library",                                  # Engine DJ (Mac)
    ]
    candidates += list((home / "Documents" / "Native Instruments").glob("Traktor*/collection.nml"))
    try:
        for v in vols.iterdir():                                            # plugged-in sticks / drives
            candidates += [v / "_Serato_", v / "PIONEER" / "rekordbox" / "export.pdb", v / "Engine Library"]
    except OSError:
        pass
    for root in (extra_roots or []):
        root = pathlib.Path(root)
        candidates += [root, root / "_Serato_", root / "PIONEER" / "rekordbox" / "export.pdb",
                       root / "master.db", root / "collection.nml", root / "Engine Library"]
    found, seen = [], set()
    for c in candidates:
        try:
            if not c.exists():
                continue
        except OSError:
            continue
        adapter = ecosystems.detect(c)
        if not adapter:
            continue
        key = (adapter.name, str(c))
        if key in seen:
            continue
        seen.add(key)
        found.append(dict(ecosystem=adapter.name, label=adapter.label, path=str(c),
                          reads=adapter.reads, maps=list(adapter.maps)))
    found.sort(key=lambda d: (not d["reads"], d["ecosystem"]))
    return found


def _default_prepare(con):
    """Give every imported track a faithful ANLZ (the real waveform pass). Overridable in tests to stay fast."""
    from . import serato
    return serato.analyze_imported(con)


def run(path, workdir=None, roundtrip=True, prepare=None):
    """Probe a library. Returns a report dict; raises nothing for a recognised-but-unbuilt ecosystem (it says so)."""
    from . import ecosystems
    adapter = ecosystems.detect(path)
    report = dict(path=str(path), ecosystem=adapter.name if adapter else None,
                  label=adapter.label if adapter else None, recognised=bool(adapter))
    if not adapter:
        report["note"] = "Not recognised as a Serato, rekordbox, Traktor or Engine DJ library."
        return report
    if not adapter.reads:
        report["note"] = f"{adapter.label} is recognised but its adapter is not built yet (stub)."
        report["maps"] = list(adapter.maps)
        return report

    work = pathlib.Path(workdir or tempfile.mkdtemp(prefix="sl_probe_"))
    home = work / "home"
    os.environ.setdefault("CRATEDECK_HOME", str(home))     # callers usually set this already (tests do)
    from . import db, exporter, verify
    con = db.connect(home / "library.db")
    try:
        st = adapter.read(con, path)
        report["import"] = {k: st[k] for k in ("tracks", "cues", "loops", "grids", "crates") if isinstance(st, dict) and k in st}
        (prepare or _default_prepare)(con)
        usb = work / "usb"
        usb.mkdir(exist_ok=True)
        pls = [r[0] for r in con.execute("select id from playlists where coalesce(is_folder,0)=0")]
        tids = [r[0] for r in con.execute("select id from tracks where missing=0")]
        exporter.export(con, usb, playlist_ids=pls or None, track_ids=tids, copy_audio=False, artwork=False)
        fwd = verify.verify_export(con, usb, tids)
        report["forward"] = dict(ok=fwd["ok"], summary=fwd["summary"],
                                 losses=[t for t in fwd["tracks"] if t["losses"]],
                                 crates=[c for c in fwd["crates"] if not c.get("order_preserved", True)])
        if roundtrip:
            report["roundtrip"] = _simulate_roundtrip(con, usb, tids)
        report["ok"] = fwd["ok"]
        return report
    finally:
        con.close()


def _simulate_roundtrip(con, usb, tids):
    """Nudge one authored cue on the stick (as a CDJ would) and confirm the sync-back merges it as a conflict, not a
    silent overwrite -- a smoke test of the reverse path on this library."""
    from . import anlz, syncback, verify
    stick = verify.read_stick(usb)
    target = next((t for t in stick["tracks"].values() if any(c["kind"] == "hot" for c in t["cues"])), None)
    if not target:
        return dict(skipped="no hot cue to edit")
    extf = (pathlib.Path(usb) / target["analyze_path"].lstrip("/")).with_suffix(".EXT")
    hot = sorted([c for c in target["cues"] if c["kind"] == "hot"], key=lambda c: c["num"])
    edited = [dict(hot[0], start_ms=hot[0]["start_ms"] + 350)] + hot[1:]
    header, chunks = anlz.split(extf.read_bytes())
    seen, out = 0, []
    for tag, raw in chunks:
        if tag == b"PCO2":
            if seen == 0:
                raw = anlz.build_pco2("hot", edited)
            seen += 1
        out.append(raw)
    extf.write_bytes(anlz.build(header, out))
    plan = syncback.plan(con, usb, tids)
    return dict(ok=True, tracks_changed=plan["summary"]["tracks"], added=plan["summary"]["added"],
                conflicts=plan["summary"]["conflicts"])


if __name__ == "__main__":
    import json
    import sys
    if len(sys.argv) < 2:
        print("usage: python -m cratedeck.probe /path/to/dj/library")
        sys.exit(2)
    print(json.dumps(run(sys.argv[1]), indent=2, default=str))
