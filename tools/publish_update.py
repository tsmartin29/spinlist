#!/usr/bin/env python3
"""Vendor side: sign an update manifest for SpinList's updater. Nothing is uploaded; you host the output yourself.
  python3 tools/publish_update.py init
  python3 tools/publish_update.py publish --version 1.0.1 --notes "Faster analysis" --notes "Delete tracks" [--notes-es "Rápido"] \
      --arm64 dist/SpinList-1.0.1-arm64.dmg --x86_64 dist/SpinList-1.0.1-intel.dmg --base-url https://downloads.getspinlist.com/ [--critical] [--min-macos 12]
Writes dist/update.json. Upload update.json and the DMGs to your site, then set manifest_url in cratedeck/resources/update_config.json.
BACK UP the update signing key. If you lose it, already-installed apps can never be updated."""
import argparse, hashlib, json, os, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from cratedeck import ed25519, updater
VENDOR = pathlib.Path("~/Library/Application Support/CrateDeck-Vendor").expanduser()
PRIV = VENDOR / "update_private.key"
PUB = pathlib.Path(__file__).resolve().parent.parent / "cratedeck/resources/update_pub.txt"

def secret():
    if not PRIV.exists(): sys.exit("No update signing key yet. Run: python3 tools/publish_update.py init")
    return bytes.fromhex(PRIV.read_text().strip())

def entry(path, base):
    p = pathlib.Path(path).expanduser()
    if not p.is_file(): sys.exit(f"File not found: {p}")
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""): h.update(chunk)
    return dict(url=base.rstrip("/") + "/" + p.name, sha256=h.hexdigest(), size=p.stat().st_size)

def main():
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest="cmd", required=True); sub.add_parser("init")
    p = sub.add_parser("publish"); p.add_argument("--version", required=True); p.add_argument("--notes", action="append", default=[]); p.add_argument("--notes-es", action="append", default=[], help="the same notes in Spanish (notes_es); shown to people using SpinList in Spanish"); p.add_argument("--released", help="release date YYYY-MM-DD (default: today)"); p.add_argument("--arm64"); p.add_argument("--x86_64")
    p.add_argument("--base-url", required=True); p.add_argument("--critical", action="store_true"); p.add_argument("--min-macos", default="12"); p.add_argument("--channel", default="stable"); p.add_argument("--out", default="dist/update.json")
    a = ap.parse_args()
    if a.cmd == "init":
        if PRIV.exists(): sys.exit(f"An update signing key already exists at {PRIV}. Refusing to overwrite it.")
        VENDOR.mkdir(parents=True, exist_ok=True); sk = os.urandom(32); PRIV.write_text(sk.hex()); os.chmod(PRIV, 0o600); PUB.write_text(ed25519.public_key(sk).hex())
        print(f"Update signing key: {PRIV}  (BACK THIS UP)\nPublic key written to {PUB}\nRebuild the app so it ships with this public key."); return
    if not (a.arm64 or a.x86_64): sys.exit("Give at least one of --arm64 / --x86_64.")
    if not a.base_url.startswith("https://"): sys.exit("--base-url must start with https://")
    updater.parse_version(a.version)
    m = dict(version=a.version, released=a.released or __import__("datetime").date.today().isoformat(), notes=a.notes[:12], **(dict(notes_es=a.notes_es[:12]) if a.notes_es else {}), critical=a.critical, min_macos=a.min_macos, channel=a.channel, downloads={})
    if a.arm64: m["downloads"]["arm64"] = entry(a.arm64, a.base_url)
    if a.x86_64: m["downloads"]["x86_64"] = entry(a.x86_64, a.base_url)
    signed = updater.sign_manifest(secret(), m)
    assert updater.verify_manifest(signed), "self-check failed: the signature does not verify against the shipped public key. Rebuild after init."
    out = pathlib.Path(a.out); out.parent.mkdir(parents=True, exist_ok=True); out.write_text(json.dumps(signed, indent=1))
    print(f"Signed manifest written to {out} (verifies against the shipped public key).")

if __name__ == "__main__": main()
