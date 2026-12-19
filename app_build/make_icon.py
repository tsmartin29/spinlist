"""Builds app_build/SpinList.icns from the SpinList app icon (brand/spinlist_app_icon_1024.png, made by brand/make_brand.py).
The icon already sits inside the macOS ~80% safe area with a soft shadow, so this only renders the iconset sizes."""
import pathlib
import subprocess

from PIL import Image

here = pathlib.Path(__file__).resolve().parent
brand = here.parent / "brand"
if not (brand / "spinlist_app_icon_1024.png").exists():
    subprocess.run([str(here.parent / ".venv/bin/python"), str(brand / "make_brand.py")], check=True)
img = Image.open(brand / "spinlist_app_icon_1024.png").convert("RGBA")
img.save(here / "icon_1024.png")
iset = here / "SpinList.iconset"
iset.mkdir(exist_ok=True)
for sz in (16, 32, 128, 256, 512):
    img.resize((sz, sz), Image.LANCZOS).save(iset / f"icon_{sz}x{sz}.png")
    img.resize((sz * 2, sz * 2), Image.LANCZOS).save(iset / f"icon_{sz}x{sz}@2x.png")
subprocess.run(["iconutil", "-c", "icns", str(iset), "-o", str(here / "SpinList.icns")], check=True)
print("icon built")
