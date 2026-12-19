"""Format-neutral adapter registry (cratedeck/ecosystems.py): detection + capability declarations.

Serato and rekordbox detect and read; Traktor (.nml) and Engine DJ (Denon) detect but are stubs (read() raises). This
keeps the hub interface pinned and lets the harness say "recognised, adapter pending" for the stubs.
Run: .venv/bin/python tests/ecosystems_test.py"""
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from cratedeck import ecosystems

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("FAIL:", name, extra)


root = pathlib.Path(tempfile.mkdtemp(prefix="sl_eco_"))

# Serato: a _Serato_ folder
(root / "SeratoLib" / "_Serato_" / "Subcrates").mkdir(parents=True)
check("detect: a folder holding _Serato_ is Serato", ecosystems.detect(root / "SeratoLib") is ecosystems.SeratoAdapter)
check("detect: the _Serato_ folder itself is Serato", ecosystems.detect(root / "SeratoLib" / "_Serato_") is ecosystems.SeratoAdapter)

# rekordbox: an exported USB, or a master.db
(root / "USB" / "PIONEER" / "rekordbox").mkdir(parents=True)
(root / "USB" / "PIONEER" / "rekordbox" / "export.pdb").write_bytes(b"\0")
check("detect: a PIONEER/rekordbox/export.pdb USB is rekordbox", ecosystems.detect(root / "USB") is ecosystems.RekordboxAdapter)
(root / "master.db").write_bytes(b"\0")
check("detect: a master.db is rekordbox", ecosystems.detect(root / "master.db") is ecosystems.RekordboxAdapter)

# Traktor: a .nml
(root / "collection.nml").write_bytes(b"<NML/>")
check("detect: a collection.nml is Traktor", ecosystems.detect(root / "collection.nml") is ecosystems.TraktorAdapter)
check("detect: a folder holding collection.nml is Traktor", ecosystems.detect(root) is ecosystems.TraktorAdapter)

# Engine DJ: an Engine Library folder
(root / "Denon" / "Engine Library").mkdir(parents=True)
check("detect: an Engine Library folder is Engine DJ", ecosystems.detect(root / "Denon") is ecosystems.EngineAdapter)

check("detect: an unrelated folder is unknown", ecosystems.detect(root / "nope") is None)

# capabilities
reg = {d["name"]: d for d in ecosystems.registry()}
check("caps: Serato + rekordbox read", reg["serato"]["reads"] and reg["rekordbox"]["reads"])
check("caps: Traktor + Engine are stubs (no read yet)", not reg["traktor"]["reads"] and not reg["engine"]["reads"])
check("caps: nobody writes back yet (gated/unbuilt)", not any(d["writes_back"] for d in reg.values()))
check("caps: every adapter lists what it maps", all(reg[n]["maps"] for n in reg))

# the stubs refuse read() clearly
try:
    ecosystems.TraktorAdapter.read(None, root / "collection.nml")
    stub_raises = False
except NotImplementedError:
    stub_raises = True
check("stub: Traktor read() raises NotImplementedError", stub_raises)

print(f"ecosystems registry tests: {ok} ok, {fail} failed")
sys.exit(1 if fail else 0)
