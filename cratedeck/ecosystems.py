"""A format-neutral view of DJ libraries, so the bridge is a hub, not a pile of one-off converters.

Every DJ ecosystem (Serato, rekordbox, Traktor, Engine DJ, ...) keeps the same ideas in its own container: tracks with a
grid / key (DERIVED -- reconciled to SpinList's own analysis), and authored hot cues / loops / colours / crate names +
order (AUTHORED -- carried 1:1, merged by identity). An adapter teaches the hub how to recognise one ecosystem on disk
and, where supported, read it into the neutral model (SpinList's library) and sync it back.

Two adapters are real today (their heavy lifting lives in serato.py / importer.py / exporter.py / verify.py): Serato and
rekordbox. Traktor (.nml) and Engine DJ (Denon) are registered as STUBS -- they declare how to detect the ecosystem and
what they would map, but read()/write() raise NotImplementedError until built. Registering them now pins the interface
and lets the drop-a-library harness (probe.py) report "recognised, adapter pending" instead of "unknown".

Nothing here writes to a library; reading Serato / rekordbox is done by the existing read-only importers, and any
write-back stays behind features.BRIDGE_WRITEBACK and never touches an original without a dated backup.
"""
import pathlib


class Adapter:
    """How the hub talks to one ecosystem. Subclasses set the class attributes and, when real, implement read()."""
    name = "?"
    label = "?"
    reads = False            # can import a library into the neutral model today
    writes_back = False      # can sync merged edits back into this ecosystem's own files today (always gated)
    # what the adapter maps, for the harness report and for honest UI copy later:
    maps = ()                # e.g. ("tracks", "crates", "hot cues", "loops", "colours", "beat grid")

    @classmethod
    def detect(cls, path):
        """True when `path` looks like this ecosystem's library root or an exported medium."""
        return False

    @classmethod
    def read(cls, con, path, **kw):
        raise NotImplementedError(f"{cls.name} import is not built yet")

    @classmethod
    def describe(cls):
        return dict(name=cls.name, label=cls.label, reads=cls.reads, writes_back=cls.writes_back, maps=list(cls.maps))


class SeratoAdapter(Adapter):
    name, label = "serato", "Serato DJ"
    reads = True
    writes_back = False          # the Serato tag writer exists (serato_write.py) but file write-back is gated/unbuilt
    maps = ("tracks", "crates", "subcrates", "smart crates", "hot cues", "loops", "colours", "names", "beat grid")

    @classmethod
    def detect(cls, path):
        p = pathlib.Path(path)
        if p.name == "_Serato_" and p.is_dir():
            return True
        return (p / "_Serato_").is_dir()

    @classmethod
    def read(cls, con, path, progress=None, **kw):
        from . import serato
        p = pathlib.Path(path)
        home = p if p.name == "_Serato_" else p / "_Serato_"
        return serato.import_serato(con, libraries=[(home, "/")], progress=progress)


class RekordboxAdapter(Adapter):
    name, label = "rekordbox", "rekordbox"
    reads = True
    writes_back = False          # export to a CDJ USB is supported; writing master.db back is gated/unbuilt (rbwrite.py)
    maps = ("tracks", "playlists", "hot cues", "memory cues", "loops", "colours", "beat grid")

    @classmethod
    def detect(cls, path):
        p = pathlib.Path(path)
        if (p / "PIONEER" / "rekordbox" / "export.pdb").is_file():   # an exported USB / SD
            return True
        if p.name == "export.pdb" and p.is_file():
            return True
        return p.name == "master.db" and p.is_file()                 # a rekordbox 6/7 database (copy)

    @classmethod
    def read(cls, con, path, progress=None, **kw):
        from . import importer
        p = pathlib.Path(path)
        if p.name == "master.db":
            return importer.import_rekordbox(con, master_db=p, progress=progress)
        raise NotImplementedError("reading an exported rekordbox USB into the library is done via pull-back, not import")


class TraktorAdapter(Adapter):
    """STUB: Native Instruments Traktor. Library is a collection.nml (XML); cues are CUE_V2 entries, grids are GRID
    entries, colours are a small fixed set. Detection works; read() is not built."""
    name, label = "traktor", "Traktor"
    reads = False
    writes_back = False
    maps = ("tracks", "playlists", "hot cues", "loops", "beat grid")

    @classmethod
    def detect(cls, path):
        p = pathlib.Path(path)
        if p.suffix.lower() == ".nml" and p.is_file():
            return True
        return (p / "collection.nml").is_file()


class EngineAdapter(Adapter):
    """STUB: Denon / Engine DJ. Library is a SQLite Database2/m.db under an "Engine Library" folder; cues and loops live
    in its tables. Detection works; read() is not built."""
    name, label = "engine", "Engine DJ"
    reads = False
    writes_back = False
    maps = ("tracks", "playlists", "hot cues", "loops", "beat grid")

    @classmethod
    def detect(cls, path):
        p = pathlib.Path(path)
        if p.name in ("m.db", "Database2") and (p.is_file() or p.is_dir()):
            return True
        return (p / "Engine Library").is_dir() or (p / "Database2" / "m.db").is_file()


ADAPTERS = [SeratoAdapter, RekordboxAdapter, TraktorAdapter, EngineAdapter]


def detect(path):
    """The adapter that recognises `path`, or None."""
    for a in ADAPTERS:
        try:
            if a.detect(path):
                return a
        except OSError:
            continue
    return None


def registry():
    """What the hub can see and do, for a report or honest UI copy."""
    return [a.describe() for a in ADAPTERS]
