"""Update checker for SpinList (v1: notify + verified download; the person installs the DMG themselves).

Trust model: the update manifest is a small JSON file signed with the vendor's Ed25519 UPDATE key.
The matching public key is shipped inside the app (resources/update_pub.txt), so a hacked web host cannot push a fake update: a
manifest that is not signed by us is ignored. The download's SHA-256 is inside the signed manifest, so a swapped DMG is caught.

Privacy: a check is one plain HTTPS GET of the manifest (no account, no library data, no identifiers beyond the app version in the
User-Agent). Automatic checks can be turned off in settings; the person can always check by hand.

Disabled until resources/update_config.json has a manifest_url (your website is not live yet)."""
import base64
import hashlib
import json
import os
import pathlib
import platform
import re
import tempfile
import time
import urllib.parse
import urllib.request

from . import db, ed25519, msgs
from .msgs import Msg

RES = pathlib.Path(__file__).parent / "resources"
MAX_MANIFEST = 64 * 1024
MAX_DOWNLOAD = 800 * 1024 * 1024
LOOPBACK = ("127.0.0.1", "localhost")


class UpdateError(Exception):
    pass


def config():
    try:
        return json.loads((RES / "update_config.json").read_text())
    except Exception:
        return {}


def _pub():
    try:
        return bytes.fromhex((RES / "update_pub.txt").read_text().strip())
    except Exception:
        return b""


def _b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def canonical(manifest):
    body = {k: v for k, v in manifest.items() if k != "sig"}
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def sign_manifest(secret, manifest):
    """Vendor side (tools/publish_update.py)."""
    m = {k: v for k, v in manifest.items() if k != "sig"}
    m["sig"] = _b64(ed25519.sign(secret, b"BPUPD1|" + canonical(m)))
    return m


def verify_manifest(manifest, pub=None):
    pub = pub if pub is not None else _pub()
    try:
        return bool(pub) and ed25519.verify(pub, b"BPUPD1|" + canonical(manifest), _unb64(manifest.get("sig", "")))
    except Exception:
        return False


def parse_version(v):
    m = re.fullmatch(r"(\d{1,4})\.(\d{1,4})\.(\d{1,4})(?:-([0-9A-Za-z.]{1,20}))?", str(v or "").strip())
    if not m:
        raise UpdateError(Msg("bad version", "updater.err.bad_version"))
    a, b, c, pre = m.groups()
    return (int(a), int(b), int(c), 0 if pre else 1, pre or "")          # a pre-release (1.0.0-beta1) sorts before its release


def newer(candidate, current):
    return parse_version(candidate) > parse_version(current)


def _https_ok(url):
    u = urllib.parse.urlparse(str(url or ""))
    return (u.scheme == "https" and bool(u.hostname)) or (u.scheme == "http" and u.hostname in LOOPBACK)


def _fetch(url, limit, timeout=10, version="0"):
    if not _https_ok(url):
        raise UpdateError(Msg("Updates are only fetched over HTTPS.", "updater.err.https"))
    req = urllib.request.Request(url, headers={"User-Agent": "SpinList/" + version})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise UpdateError(Msg("The update file is larger than expected.", "updater.err.too_big"))
    return data


def _arch():
    return "arm64" if platform.machine() in ("arm64", "aarch64") else "x86_64"


def _pick(m):
    """Choose this Mac's download from a signed manifest."""
    per = m.get("downloads") or {}
    d = per.get(_arch())
    if not d:
        raise UpdateError(Msg("No download for this Mac's chip in that update.", "updater.err.no_chip"))
    if not (_https_ok(d.get("url")) and re.fullmatch(r"[0-9a-f]{64}", str(d.get("sha256", "")))) or not isinstance(d.get("size"), int):
        raise UpdateError(Msg("The update listing is malformed.", "updater.err.malformed"))
    return d


def status(con, current):
    cfg = config()
    return dict(enabled=bool(cfg.get("manifest_url")), auto=bool(db.get_setting(con, "update_auto", True)), current=current,
                last_check=db.get_setting(con, "update_last", 0), available=db.get_setting(con, "update_available", None))


def check(con, current, force=False):
    """Returns dict(state='disabled'|'uptodate'|'available'|'skipped'|'error', ...). Never raises. Rate-limited unless force=True."""
    cfg = config()
    if not cfg.get("manifest_url"):
        return dict(state="disabled", **msgs.fields("message", Msg("Updates are not set up yet.", "updater.disabled")))
    now = time.time()
    if not force and not db.get_setting(con, "update_auto", True):
        return dict(state="skipped", **msgs.fields("message", Msg("Automatic update checks are off.", "updater.auto_off")))
    if not force and now - db.get_setting(con, "update_last", 0) < float(cfg.get("check_hours", 24)) * 3600:
        return dict(state="skipped", **msgs.fields("message", Msg("Checked recently.", "updater.checked_recently")), available=db.get_setting(con, "update_available", None))
    try:
        raw = _fetch(cfg["manifest_url"], MAX_MANIFEST, version=current)
        m = json.loads(raw)
        if not isinstance(m, dict) or not verify_manifest(m):
            raise UpdateError(Msg("The update listing is not signed by SpinList, so it was ignored.", "updater.err.unsigned"))
        if m.get("channel", "stable") != cfg.get("channel", "stable"):
            raise UpdateError(Msg("That listing is for a different release channel.", "updater.err.channel"))
        db.set_setting(con, "update_last", now)
        if not newer(m["version"], current):
            db.set_setting(con, "update_available", None)
            return dict(state="uptodate", current=current)
        d = _pick(m)
        if m.get("min_macos") and tuple(int(x) for x in str(m["min_macos"]).split(".")[:2] if x.isdigit()) > tuple(int(x) for x in platform.mac_ver()[0].split(".")[:2] if x.isdigit()):
            raise UpdateError(Msg(f"That version needs macOS {m['min_macos']} or newer.", "updater.err.min_macos", version=str(m["min_macos"])))
        info = dict(version=m["version"], released=m.get("released", ""), notes=[str(x)[:200] for x in (m.get("notes") or [])][:12],
                    notes_es=[str(x)[:200] for x in (m.get("notes_es") or [])][:12], critical=bool(m.get("critical")),
                    size=d["size"], url=d["url"], sha256=d["sha256"])
        db.set_setting(con, "update_available", info)
        return dict(state="available", **info)
    except UpdateError as e:
        return dict(state="error", **msgs.fields("message", e))
    except Exception:
        return dict(state="error", **msgs.fields("message", Msg("Could not check for updates right now.", "updater.err.cant_check")))


def download(con, progress=None, dest_dir=None):
    """Download the DMG offered by the last check into Downloads, verify its SHA-256 against the SIGNED manifest, and return its path.
    A file that fails verification is deleted."""
    info = db.get_setting(con, "update_available", None)
    if not info:
        raise UpdateError(Msg("No update is waiting. Check for updates first.", "updater.err.none_waiting"))
    if not _https_ok(info["url"]) or not re.fullmatch(r"[0-9a-f]{64}", info["sha256"]):
        raise UpdateError(Msg("The saved update listing is not valid. Check for updates again.", "updater.err.saved_invalid"))
    try:
        parse_version(info["version"])                      # the file name is built from it, so it must be a real version and nothing else
    except UpdateError:
        raise UpdateError(Msg("The saved update listing is not valid. Check for updates again.", "updater.err.saved_invalid"))
    dest_dir = pathlib.Path(dest_dir or os.environ.get("BOOTHPROOF_DOWNLOAD_DIR") or "~/Downloads").expanduser()
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = "SpinList-" + info["version"] + "-" + _arch() + ".dmg"
    final = dest_dir / name
    fd, tmp = tempfile.mkstemp(suffix=".part", dir=str(dest_dir))
    os.close(fd)
    h = hashlib.sha256()
    total = 0
    try:
        req = urllib.request.Request(info["url"], headers={"User-Agent": "SpinList"})
        with urllib.request.urlopen(req, timeout=30) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                total += len(chunk)
                if total > min(MAX_DOWNLOAD, int(info["size"]) + 1024):
                    raise UpdateError(Msg("The download is larger than the signed listing says. It was discarded.", "updater.err.dl_too_big"))
                h.update(chunk)
                f.write(chunk)
                if progress:
                    progress(total, int(info["size"]), Msg("Downloading update", "updater.downloading"))
        if total != int(info["size"]) or h.hexdigest() != info["sha256"]:
            raise UpdateError(Msg("The download did not match its signed checksum, so it was deleted. Nothing was installed.", "updater.err.checksum"))
        if final.exists():
            final = dest_dir / (final.stem + "-" + str(int(time.time())) + final.suffix)
        os.chmod(tmp, 0o644)
        os.replace(tmp, final)
        return str(final)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
