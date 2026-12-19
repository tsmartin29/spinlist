"""Artwork edits: give songs your own cover (drop or paste a picture), no cover, or back to the one in the file.

The audio file is never changed: the picture is kept in <library>/covers/<hash>.jpg (at most 1000 x 1000) and the song's
`artwork` column says which ("user:<hash>", "none", or empty = the file's own cover). The next export puts it on the stick
(exporter.user_cover). Undo / redo: history.py (the column is part of the track's undo step)."""
import base64
import hashlib
import io
import os
import pathlib
import time

from . import db, exporter
from .msgs import Msg

MAX_SIDE = 1000
MAX_BYTES = 30 * 1024 * 1024
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".tif", ".tiff", ".bmp"}


def _dir():
    d = db.HOME / "covers"
    d.mkdir(parents=True, exist_ok=True)
    return d


def store(raw):
    """Normalise a picture to a JPEG in the covers folder. Returns the artwork value ("user:<hash>")."""
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError(Msg("That picture is empty or too big (30 MB at most).", "artwork.err.size"))
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
    except Exception:
        raise ValueError(Msg("That file isn't a picture SpinList can read (use JPEG or PNG).", "artwork.err.format"))
    im = im.convert("RGB")
    w, h = im.size
    side = min(w, h)
    im = im.crop(((w - side) // 2, (h - side) // 2, (w - side) // 2 + side, (h - side) // 2 + side))   # covers are square
    if side > MAX_SIDE:
        im = im.resize((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    data = buf.getvalue()
    h = hashlib.blake2b(data, digest_size=10).hexdigest()
    f = _dir() / f"{h}.jpg"
    if not f.is_file():
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, f)
    return "user:" + h


def from_request(body):
    """The new artwork value from {image: data URL or base64} | {path: picture file} | {clear: true} | {none: true}."""
    if body.get("clear"):
        return None
    if body.get("none"):
        return "none"
    if body.get("path"):
        p = pathlib.Path(str(body["path"])).expanduser()
        if p.suffix.lower() not in IMAGE_EXT or not p.is_file():
            raise ValueError(Msg("Drop a picture file (JPEG, PNG...).", "artwork.err.drop"))
        return store(p.read_bytes())
    img = body.get("image") or ""
    if "," in img[:100]:
        img = img.split(",", 1)[1]
    try:
        raw = base64.b64decode(img, validate=False)
    except Exception:
        raise ValueError(Msg("That picture couldn't be read.", "artwork.err.read"))
    return store(raw)


def set_for(con, ids, value):
    ids = [int(i) for i in ids if isinstance(i, int) and not isinstance(i, bool)]
    if not ids:
        raise ValueError(Msg("Select at least one track first.", "removal.err.select_one"))
    with con:
        con.executemany("update tracks set artwork=?, updated=? where id=?", [(value, time.time(), i) for i in ids])
    return dict(ok=True, n=len(ids), artwork=value)


def preview(con, tid, size=240):
    """A small JPEG data URL of the cover the song will have on the stick (its own setting, else the file's), or ''."""
    r = con.execute("select path, artwork from tracks where id=?", (tid,)).fetchone()
    if not r:
        return dict(image="", source="none")
    if r["artwork"] == "none":
        return dict(image="", source="none")
    if r["artwork"] and r["artwork"].startswith("user:"):
        f = db.HOME / "covers" / f"{r['artwork'][5:]}.jpg"
        raw, source = (f.read_bytes() if f.is_file() else None), "user"
    else:
        raw, source = exporter.extract_artwork(r["path"]), "file"
    if not raw:
        return dict(image="", source="none")
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        im.thumbnail((size, size))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
    except Exception:
        return dict(image="", source="none")
    return dict(image="data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(), source=source)
