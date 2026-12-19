"""API for Import > From Serato (serato.py). Loaded by ext_routes.py.

  POST /api/serato/scan      job: what would come in (tracks, crates, smart crates, cues, loops, grids, drives, missing files)
  POST /api/serato/import    job: the import (a library snapshot is taken first)
  POST /api/serato/analyze   job: waveforms / energy / missing keys for imported tracks (Serato's grids stay)
  GET  /api/serato/summary   the last import's counts
  GET  /api/serato/missing   Serato tracks whose file isn't where Serato says
  POST /api/serato/relink    job: {folder}: find them there by file name + size
  GET  /api/serato/grids     tracks whose Serato grid differs from SpinList's own check by more than a few ms
Optional "home" / "volumes" in the body point at another Serato folder / drives folder (tests)."""
import os

from . import db, serato
from .msgs import Msg


def _where(body):
    """Where to look: ~/Music/_Serato_ and /Volumes, unless the request (tests) or SPINLIST_SERATO_HOME / SPINLIST_SERATO_VOLUMES (previews
    on a throwaway library, so a preview never reads your own Serato library or drives) say otherwise."""
    return dict(home=body.get("home") or os.environ.get("SPINLIST_SERATO_HOME") or None,
                volumes=body.get("volumes") or os.environ.get("SPINLIST_SERATO_VOLUMES") or "/Volumes")


def get(con, parts, q):
    if parts[:2] != ["api", "serato"]:
        return None
    rest = parts[2:]
    serato.ensure_tables(con)
    if rest == ["summary"]:
        return db.get_setting(con, "serato_last_import", None) or {}
    if rest == ["missing"]:
        items = serato.missing(con)
        return dict(items=items[:2000], total=len(items))
    if rest == ["grids"]:
        items = serato.grid_report(con)
        return dict(items=items[:2000], total=len(items))
    return None


def mutate(con, method, parts, body):
    if parts[:2] != ["api", "serato"] or method != "POST":
        return None
    from . import server
    rest = parts[2:]
    body = body or {}
    if rest == ["scan"]:
        w = _where(body)
        return dict(job=server.start_job("scan", lambda c, p: serato.scan(progress=p, **w)))
    if rest == ["import"]:
        w = _where(body)
        from . import backup
        backup.snapshot("before-serato-import")
        return dict(job=server.start_job("import", lambda c, p: serato.import_serato(c, progress=p, **w)))
    if rest == ["analyze"]:
        return dict(job=server.start_job("analyze", lambda c, p: serato.analyze_imported(
            c, progress=lambda i, n, m="": p(i, n, Msg("Building waveforms (Serato's grids and cues stay)", "serato.building_waves")))))
    if rest == ["relink"]:
        folder = (body.get("folder") or "").strip()
        if not folder:
            raise ValueError(Msg("Pick the folder your music is in now.", "serato.err.pick_folder"))
        return dict(job=server.start_job("relink", lambda c, p: serato.relink(c, folder, p)))
    return None
