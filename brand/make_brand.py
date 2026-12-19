"""Builds every SpinList logo asset from brand/source/spinlist_logo_2026-10-11_black.png
(the new logo, 11 Oct 2026: blue hexagon mark, white "Spin", blue "List", on black).
The 1 Oct logo and its assets are kept in brand/_bak_2026-10-11_before_new_logo/.

Outputs (brand/):
  spinlist_logo.png        full logo, transparent, for light backgrounds ("Spin" near-black)
  spinlist_logo_dark.png   full logo, transparent, for dark backgrounds ("Spin" white, as drawn)
  spinlist_wordmark.png / spinlist_wordmark_dark.png   text only
  spinlist_mark.png        hexagon symbol only, transparent
  spinlist_app_icon_1024.png   macOS app icon (blue mark on a rounded black tile inside the safe area)
  favicon_64.png, favicon_32.png, og_1200x630.png

Run:  .venv/bin/python brand/make_brand.py
"""
import pathlib

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

here = pathlib.Path(__file__).resolve().parent
src = Image.open(here / "source" / "spinlist_logo_2026-10-11_black.png").convert("RGB")
rgb = np.asarray(src).astype(np.float64)

# Un-multiply black: alpha = brightest channel, colour = rgb / alpha. Kills the near-black background noise.
alpha = rgb.max(axis=2) / 255.0
alpha[alpha < 0.05] = 0
col = np.clip(rgb / np.maximum(alpha, 1e-6)[..., None], 0, 255)
full = Image.fromarray(np.dstack([col, alpha * 255.0]).round().astype(np.uint8), "RGBA")

INK = np.array([13.0, 15.0, 20.0])  # "Spin" on light backgrounds


def trim(im, pad=0):
    box = im.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    box = (max(box[0] - pad, 0), max(box[1] - pad, 0), min(box[2] + pad, im.width), min(box[3] + pad, im.height))
    return im.crop(box)


def to_light(im):
    """'Spin' is white; turn neutral light pixels to near-black ink, leave the blues alone."""
    a = np.asarray(im).astype(np.float64)
    c = a[..., :3]
    neutral = (c.max(axis=2) - c.min(axis=2)) < 60
    out = c.copy()
    out[neutral] = INK
    return Image.fromarray(np.dstack([out, a[..., 3]]).round().astype(np.uint8), "RGBA")


GAP = 490  # blank column between the symbol (x 147-461) and the wordmark (x 519-1629)
logo_dark = trim(full, 4)
logo = trim(to_light(full), 4)
mark = trim(full.crop((0, 0, GAP, full.height)), 4)
word_dark = trim(full.crop((GAP, 0, full.width, full.height)), 4)

logo.save(here / "spinlist_logo.png")
logo_dark.save(here / "spinlist_logo_dark.png")
to_light(word_dark).save(here / "spinlist_wordmark.png")
word_dark.save(here / "spinlist_wordmark_dark.png")

# Square mark (centred) for icons.
side = max(mark.size)
sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
sq.paste(mark, ((side - mark.width) // 2, (side - mark.height) // 2), mark)
sq = sq.resize((1024, 1024), Image.LANCZOS)
sq.save(here / "spinlist_mark.png")


def tile(size, radius_frac=0.2237, inset=0.17):
    """Black rounded square (soft top-lit gradient, hairline edge) with the blue mark centred."""
    t = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, size - 1, size - 1), int(size * radius_frac), fill=255)
    y = np.linspace(0, 1, size)[:, None]
    g = (26 - 22 * y) * np.ones((1, size))  # #1a1a1a at the top to #040404 at the bottom
    face = Image.fromarray(np.dstack([g, g, g + 2, np.full((size, size), 255.0)]).clip(0, 255).astype(np.uint8), "RGBA")
    t.paste(face, (0, 0), m)
    if size >= 128:
        edge = Image.new("L", (size, size), 0)
        w = max(1, size // 256)
        ImageDraw.Draw(edge).rounded_rectangle((0, 0, size - 1, size - 1), int(size * radius_frac), outline=255, width=w)
        t.paste((255, 255, 255, 34), (0, 0), edge)
    inner = int(size * (1 - 2 * inset))
    mk = sq.resize((inner, inner), Image.LANCZOS)
    t.alpha_composite(mk, ((size - inner) // 2, (size - inner) // 2))
    return t


# macOS app icon: 824px tile in the 1024 canvas (Apple grid) with a soft drop shadow.
S, inner = 1024, 824
t = tile(inner)
icon = Image.new("RGBA", (S, S), (0, 0, 0, 0))
off = (S - inner) // 2
sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
sh.paste((0, 0, 0, 110), (off, off + 12), t.getchannel("A"))
icon = Image.alpha_composite(icon, sh.filter(ImageFilter.GaussianBlur(16)))
icon.alpha_composite(t, (off, off))
icon.save(here / "spinlist_app_icon_1024.png")

tile(512, inset=0.14).save(here / "spinlist_tile_512.png")
tile(64, inset=0.1).save(here / "favicon_64.png")
tile(32, inset=0.08).save(here / "favicon_32.png")

# Open Graph card: the logo on black, as drawn, 1200x630.
og = Image.new("RGBA", (1200, 630), (0, 0, 0, 255))
w = 940
lg = logo_dark.resize((w, int(logo_dark.height * w / logo_dark.width)), Image.LANCZOS)
og.alpha_composite(lg, ((1200 - w) // 2, (630 - lg.height) // 2))
og.convert("RGB").save(here / "og_1200x630.png")
print("brand assets built in", here)
