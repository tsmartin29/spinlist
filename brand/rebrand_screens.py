"""One-off: replace the old BoothProof header (mark + name) in existing product screenshots with the SpinList logo,
at the same place and scale the app header now uses (logo 28 CSS px high, 26 px from the left). Originals: _backups/old_brand/."""
import sys
import numpy as np
from PIL import Image

logo = Image.open(__import__("pathlib").Path(__file__).with_name("spinlist_logo_dark.png")).convert("RGBA")
for f in sys.argv[1:]:
    im = Image.open(f).convert("RGB")
    a = np.asarray(im).astype(int)
    W = im.width
    s = W / 1370.0                                     # screenshots were taken from a ~1370 CSS px wide window
    x0, x1 = int(20 * s), int(165 * s)
    probe = a[: int(64 * s), int(30 * s): int(60 * s)]          # find the old mark vertically
    bgcol = a[: int(90 * s), int(200 * s)]
    diff = np.abs(probe - bgcol[: len(probe), None, :]).sum(axis=2).max(axis=1)
    rows = np.where(diff > 60)[0]
    if not len(rows):
        print(f, "no readable header (dimmed behind a dialog): left as is")
        continue
    y0, y1 = rows.min(), rows.max()
    cy = (y0 + y1) / 2
    pad = int(6 * s)
    for y in range(max(y0 - pad, 0), y1 + pad + 1):    # paint the header background back, row by row
        a[y, x0:x1] = bgcol[y]
    out = Image.fromarray(a.astype(np.uint8), "RGB").convert("RGBA")
    h = int(round(28 * s))
    lg = logo.resize((int(logo.width * h / logo.height), h), Image.LANCZOS)
    out.alpha_composite(lg, (int(26 * s), int(round(cy - h / 2))))
    out.convert("RGB").save(f, quality=92)
    print(f, "mark rows", y0, y1, "scale", round(s, 3))
