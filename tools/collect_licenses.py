#!/usr/bin/env python3
"""Collect third-party license texts + generate THIRD_PARTY_NOTICES.txt (run before building a release)."""
import pathlib, shutil, sys
from importlib import metadata as m

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "LICENSES"
shutil.rmtree(OUT, ignore_errors=True); OUT.mkdir()
EXTRA = ROOT / "tools" / "licenses_extra"          # licence texts of software that is not a Python package (1.2.0: Beat This!)
for f in sorted(EXTRA.glob("*.txt")):
    shutil.copy(f, OUT / f.name)
SHIPPED = {"pyrekordbox", "numpy", "pillow", "tinytag", "sqlcipher3-wheels", "sqlalchemy", "construct", "typing_extensions",
           "bidict", "python-dateutil", "six", "packaging", "greenlet", "psutil"}
rows = []
for d in sorted(m.distributions(), key=lambda d: d.metadata["Name"].lower()):
    name = d.metadata["Name"]
    if name.lower().replace("_", "-") not in {s.lower() for s in SHIPPED}:
        continue
    lic = d.metadata.get("License-Expression") or d.metadata.get("License") or ""
    if not lic or len(lic) > 80:
        cls = [c.split("::")[-1].strip() for c in d.metadata.get_all("Classifier", []) if c.startswith("License")]
        lic = "; ".join(cls) or (lic.splitlines()[0] if lic else "see license text")
    home = d.metadata.get("Home-page") or next((u.split(",")[-1].strip() for u in d.metadata.get_all("Project-URL", []) or []), "")
    (OUT / name).mkdir(exist_ok=True)
    n = 0
    for f in d.files or []:
        low = f.name.lower()
        if any(low.startswith(p) for p in ("license", "licence", "copying", "notice", "authors")) and "dist-info" in str(f):
            shutil.copy(d.locate_file(f), OUT / name / f.name); n += 1
    rows.append((name, d.version, lic.strip().splitlines()[0][:80], home, n))
with open(ROOT / "THIRD_PARTY_NOTICES.txt", "w") as f:
    f.write("SpinList includes the following third-party software. Full license texts are in the LICENSES folder.\n\n")
    for name, ver, lic, home, n in rows:
        f.write(f"- {name} {ver}: {lic}\n  {home}\n")
    f.write("""
- Python 3.11 (python-build-standalone): PSF License. https://www.python.org/psf/license/
- SQLCipher (bundled inside sqlcipher3-wheels): BSD-style license, Copyright (c) Zetetic LLC. https://www.zetetic.net/sqlcipher/license/
- bidict is licensed under MPL-2.0; it is included unmodified. Source: https://github.com/jab/bidict
- Beat This! beat-tracking network (full-size model "final0", run through Core ML by the SpinListBeats helper): MIT License. Copyright (c) 2024 Institute of
  Computational Perception, JKU Linz, Austria (CPJKU, Johannes Kepler University Linz). Francesco Foscarin, Jan Schlüter, Gerhard Widmer,
  "Beat This! Accurate Beat Tracking Without DBN Postprocessing", ISMIR 2024. Code and published model weights: https://github.com/CPJKU/beat_this
  (the full MIT text is in LICENSES/beat_this.txt).
- Audio decoding uses Apple's built-in afconvert / Core Audio (part of macOS; not redistributed).

Trademarks: Pioneer DJ, AlphaTheta, rekordbox, CDJ, XDJ, OPUS-QUAD, OMNIS-DUO, and Engine DJ are trademarks of their respective owners.
SpinList is an independent product and is not affiliated with, endorsed by, or sponsored by any of them.
References to those names are for compatibility description only.
""")
print(f"{len(rows)} packages; license files collected for", sum(1 for r in rows if r[4]), "of them")
for r in rows: print(f"  {r[0]:20} {r[1]:12} {r[2]:40} files={r[4]}")
