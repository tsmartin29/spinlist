"""One-off (11 Oct 2026): swap the header logo in existing SpinList product screenshots for the NEW logo
(blue hexagon + white Spin + blue List). Adapted from rebrand_screens.py. Usage:
  python -I rebrand_screens_newlogo.py <in_file> <out_file> [<in_file> <out_file> ...]
Reads originals from <in_file> (a backup), writes to <out_file>. Header scale is measured per image from the old
logo's size (old logo = 77 x 23.1 px per unit of scale), so shots taken at different window widths line up.
New logo is 28 CSS px high, left edge on the old logo's left edge, vertically centred on the old logo."""
import sys
from pathlib import Path
import numpy as np
from PIL import Image

HERE = Path(__file__).parent
LOGO = {"dark": Image.open(HERE / "spinlist_logo_dark.png").convert("RGBA"),
        "light": Image.open(HERE / "spinlist_logo.png").convert("RGBA")}
LOGO_PAD = 4 / 359.0           # transparent margin of the logo png, fraction of its height

def process(src, dst):
    im = Image.open(src).convert("RGB")
    a = np.asarray(im).astype(int)
    W = im.width
    ys_lim, xs_lim = int(W * 0.048), int(W * 0.11)
    reg = a[:ys_lim, :xs_lim]
    bg = a[:ys_lim, int(W * 0.115)][:, None, :]
    d = np.abs(reg - bg).sum(axis=2)
    ys, xs = np.where(d > 60)
    if len(xs) < 50 or reg.max() < 190:      # nothing bright enough = header dimmed behind a dialog
        print(src, "no readable header (dimmed behind a dialog): left as is"); return False
    x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    s = ((x1 - x0) / 77.0 + (y1 - y0) / 23.1) / 2
    ys2, xs2 = np.where(d > 25)               # include the soft glow when erasing
    ex0, ex1, ey0, ey1 = xs2.min(), xs2.max(), ys2.min(), ys2.max()
    pad = int(round(10 * s))
    ex0, ex1 = max(ex0 - pad, 1), min(ex1 + pad, xs_lim - 1)
    ey0, ey1 = max(ey0 - pad, 0), ey1 + pad
    left, right = a[:, ex0 - 1].astype(float), a[:, ex1 + 1].astype(float)
    t = np.linspace(0, 1, ex1 - ex0 + 1)[None, :, None]
    for y in range(ey0, ey1 + 1):             # repaint header background, row by row, blended left->right
        a[y, ex0:ex1 + 1] = np.round(left[y] * (1 - t[0]) + right[y] * t[0])
    out = Image.fromarray(a.astype(np.uint8), "RGB").convert("RGBA")
    dark = a[int(ys_lim * 0.5), 2].mean() < 128      # header background luminance
    lg = LOGO["dark" if dark else "light"]
    h = int(round(28 * s))
    lw = int(round(lg.width * h / lg.height))
    lg = lg.resize((lw, h), Image.LANCZOS)
    cy = (y0 + y1) / 2
    px = int(round(x0 - LOGO_PAD * h))
    py = int(round(cy - h / 2))
    out.alpha_composite(lg, (px, py))
    res = out.convert("RGB")
    if str(dst).lower().endswith(".png"):
        res.save(dst)
    else:
        res.save(dst, quality=92)
    print(Path(src).name, "scale", round(s, 3), "old logo", (x0, y0, x1, y1), "erased", (ex0, ey0, ex1, ey1),
          "new logo", (px, py, px + lw, py + h), "theme", "dark" if dark else "light")
    return True

args = sys.argv[1:]
for i in range(0, len(args), 2):
    process(args[i], args[i + 1])
