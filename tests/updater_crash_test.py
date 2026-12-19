"""Tests for the updater (signed manifests, verified downloads) and the crash reporter. Throwaway library, local test web server, test keypair:
the real vendor key and your real library are never used.  Run: .venv/bin/python tests/updater_crash_test.py"""
import hashlib, http.client, http.server, json, os, pathlib, shutil, sys, tempfile, threading, time
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)

def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="bp_upd_")); os.environ["CRATEDECK_HOME"] = str(tmp / "home")
    os.environ["BOOTHPROOF_DOWNLOAD_DIR"] = str(tmp / "Downloads"); os.environ["BOOTHPROOF_NO_REVEAL"] = "1"      # tests must never write to your real Downloads or open Finder
    from cratedeck import db, ed25519, updater, crashlog, server
    con = db.connect()
    sk = os.urandom(32); pub = ed25519.public_key(sk); other_sk = os.urandom(32)
    updater._pub = lambda: pub
    # ------------------------------------------------ versions
    V = updater.newer
    for a, b, want in [("1.0.1", "1.0.0", True), ("1.0.0", "1.0.0", False), ("1.0.0", "1.0.1", False), ("1.0.10", "1.0.9", True), ("1.0.0", "1.0.0-beta1", True), ("1.0.0-beta2", "1.0.0-beta1", True),
                       ("1.0.0-beta1", "1.0.0", False), ("2.0.0", "1.99.99", True), ("1.10.0", "1.9.0", True)]:
        check(f"version {a} newer than {b} is {want}", V(a, b) is want)
    for bad in ("", "1", "1.0", "a.b.c", "1.0.0.0", "1.0.0; rm -rf /", "../1.0.0", None, "1.0.0-" + "x" * 40, "99999.0.0"):
        try: updater.parse_version(bad); good = False
        except updater.UpdateError: good = True
        check(f"bad version refused: {bad!r}", good)
    # ------------------------------------------------ signatures
    dmg = os.urandom(300000); sha = hashlib.sha256(dmg).hexdigest()
    def manifest(version="1.0.1", dl=None, **kw):
        arch = updater._arch(); m = dict(version=version, released="2026-10-01", notes=["Faster analysis", "Delete tracks"], critical=False, min_macos="11", channel="stable",
                                         downloads={arch: dl or dict(url="http://127.0.0.1:0/x.dmg", sha256=sha, size=len(dmg))}); m.update(kw); return m
    m = updater.sign_manifest(sk, manifest())
    check("a correctly signed manifest verifies", updater.verify_manifest(m))
    for field, val in [("version", "9.9.9"), ("notes", ["evil"]), ("critical", True), ("min_macos", "10"), ("channel", "beta"), ("released", "2020-01-01")]:
        t = dict(m); t[field] = val; check(f"tampering with {field} breaks the signature", not updater.verify_manifest(t))
    t = json.loads(json.dumps(m)); t["downloads"][updater._arch()]["url"] = "https://evil.example/x.dmg"; check("tampering with the download url breaks the signature", not updater.verify_manifest(t))
    t = json.loads(json.dumps(m)); t["downloads"][updater._arch()]["sha256"] = "0" * 64; check("tampering with the checksum breaks the signature", not updater.verify_manifest(t))
    t = json.loads(json.dumps(m)); t["downloads"][updater._arch()]["size"] += 1; check("tampering with the size breaks the signature", not updater.verify_manifest(t))
    check("a manifest signed by a different key is refused", not updater.verify_manifest(updater.sign_manifest(other_sk, manifest())))
    for sig in ("", "AAAA", "x" * 200, None, 12, "!!!!"):
        t = dict(m); t["sig"] = sig; check(f"garbage signature refused: {str(sig)[:12]!r}", not updater.verify_manifest(t))
    t = dict(m); t.pop("sig"); check("a missing signature is refused", not updater.verify_manifest(t))
    check("with no public key nothing verifies", not updater.verify_manifest(m, pub=b""))
    # ------------------------------------------------ a local test web server
    state = dict(manifest=None, dmg=dmg, status=200, big=False, extra_bytes=0)
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            if self.path.startswith("/update.json"):
                if state["status"] != 200: return self.send_error(state["status"])
                body = state["manifest"] if isinstance(state["manifest"], bytes) else json.dumps(state["manifest"]).encode()
                if state["big"]: body = b" " * 70000 + body
            elif self.path.startswith("/x.dmg"):
                body = state["dmg"] + b"\0" * state["extra_bytes"]
            else: return self.send_error(404)
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); port = srv.server_address[1]; threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    def dl_entry(): return dict(url=f"{base}/x.dmg", sha256=sha, size=len(dmg))
    cfg = dict(manifest_url=f"{base}/update.json", channel="stable", check_hours=24); updater.config = lambda: cfg
    def reset(): db.set_setting(con, "update_last", 0); db.set_setting(con, "update_available", None); db.set_setting(con, "update_auto", True)
    # ------------------------------------------------ check()
    reset(); cfg["manifest_url"] = ""; r = updater.check(con, "1.0.0"); check("no manifest_url means disabled, quietly", r["state"] == "disabled"); cfg["manifest_url"] = f"{base}/update.json"
    state["manifest"] = updater.sign_manifest(sk, manifest("1.0.1", dl_entry())); reset(); r = updater.check(con, "1.0.0")
    check("a newer signed update is reported", r["state"] == "available" and r["version"] == "1.0.1" and r["sha256"] == sha and r["notes"][0] == "Faster analysis", r)
    check("the offer is remembered", db.get_setting(con, "update_available")["version"] == "1.0.1")
    r = updater.check(con, "1.0.0"); check("a second check within 24h is skipped (rate limit)", r["state"] == "skipped")
    r = updater.check(con, "1.0.0", force=True); check("a manual check ignores the rate limit", r["state"] == "available")
    reset(); db.set_setting(con, "update_auto", False); r = updater.check(con, "1.0.0"); check("automatic checks can be turned off", r["state"] == "skipped")
    r = updater.check(con, "1.0.0", force=True); check("...but a manual check still works when auto is off", r["state"] == "available")
    reset(); r = updater.check(con, "1.0.1"); check("same version means up to date and clears the offer", r["state"] == "uptodate" and db.get_setting(con, "update_available") is None)
    reset(); r = updater.check(con, "2.0.0"); check("ROLLBACK ATTACK: an older signed manifest never downgrades", r["state"] == "uptodate")
    reset(); state["manifest"] = updater.sign_manifest(other_sk, manifest("1.0.1", dl_entry())); r = updater.check(con, "1.0.0"); check("a manifest signed by the wrong key is ignored", r["state"] == "error" and "not signed" in r["message"], r)
    reset(); bad = updater.sign_manifest(sk, manifest("1.0.1", dl_entry())); bad["version"] = "9.9.9"; state["manifest"] = bad; r = updater.check(con, "1.0.0"); check("a tampered manifest is ignored", r["state"] == "error")
    reset(); state["manifest"] = updater.sign_manifest(sk, manifest("1.0.1", dl_entry(), channel="beta")); r = updater.check(con, "1.0.0"); check("a listing for another channel is ignored", r["state"] == "error")
    reset(); state["manifest"] = updater.sign_manifest(sk, manifest("1.0.1", dl_entry(), min_macos="99")); r = updater.check(con, "1.0.0"); check("an update that needs a newer macOS is not offered", r["state"] == "error" and "macOS" in r["message"], r)
    reset(); m2 = manifest("1.0.1", dl_entry()); m2["downloads"] = {"riscv": dl_entry()}; state["manifest"] = updater.sign_manifest(sk, m2); r = updater.check(con, "1.0.0"); check("no download for this chip is a clear error", r["state"] == "error" and "chip" in r["message"], r)
    reset(); m3 = manifest("1.0.1", dict(url="http://evil.example/x.dmg", sha256=sha, size=len(dmg))); state["manifest"] = updater.sign_manifest(sk, m3); r = updater.check(con, "1.0.0"); check("a signed manifest pointing at plain http (non-local) is refused", r["state"] == "error", r)
    reset(); m4 = manifest("1.0.1", dict(url=f"{base}/x.dmg", sha256="nothex", size=len(dmg))); state["manifest"] = updater.sign_manifest(sk, m4); r = updater.check(con, "1.0.0"); check("a malformed checksum is refused", r["state"] == "error", r)
    reset(); state["manifest"] = b"this is not json"; r = updater.check(con, "1.0.0"); check("garbage instead of JSON is an error, not a crash", r["state"] == "error")
    reset(); state["manifest"] = b"[1,2,3]"; r = updater.check(con, "1.0.0"); check("JSON of the wrong shape is an error", r["state"] == "error")
    reset(); state["manifest"] = updater.sign_manifest(sk, manifest("1.0.1", dl_entry())); state["big"] = True; r = updater.check(con, "1.0.0"); check("an oversize manifest is refused", r["state"] == "error"); state["big"] = False
    reset(); state["status"] = 404; r = updater.check(con, "1.0.0"); check("a 404 is a quiet error", r["state"] == "error"); state["status"] = 500; r = updater.check(con, "1.0.0", force=True); check("a 500 is a quiet error", r["state"] == "error"); state["status"] = 200
    reset(); cfg["manifest_url"] = "http://example.com/update.json"; r = updater.check(con, "1.0.0"); check("a non-HTTPS manifest URL is refused without any network request", r["state"] == "error" and "HTTPS" in r["message"], r)
    cfg["manifest_url"] = "file:///etc/passwd"; r = updater.check(con, "1.0.0", force=True); check("a file:// manifest URL is refused", r["state"] == "error")
    cfg["manifest_url"] = "ftp://x/y"; r = updater.check(con, "1.0.0", force=True); check("an ftp:// manifest URL is refused", r["state"] == "error")
    cfg["manifest_url"] = f"{base}/update.json"; cfg["manifest_url"] = "http://127.0.0.1:1/update.json"; r = updater.check(con, "1.0.0", force=True); check("an unreachable server is a quiet error", r["state"] == "error"); cfg["manifest_url"] = f"{base}/update.json"
    # ------------------------------------------------ download()
    dest = tmp / "Downloads"
    reset(); state["manifest"] = updater.sign_manifest(sk, manifest("1.0.1", dl_entry())); updater.check(con, "1.0.0")
    seen = []; p = updater.download(con, progress=lambda a, b, m: seen.append((a, b)), dest_dir=dest)
    check("download saves the DMG, byte for byte", pathlib.Path(p).read_bytes() == dmg and p.endswith(".dmg") and "1.0.1" in p, p)
    check("download reports progress up to the full size", seen and seen[-1][0] == len(dmg))
    check("no .part files are left behind", not list(dest.glob("*.part")))
    p2 = updater.download(con, dest_dir=dest); check("downloading twice never overwrites the first file", p2 != p and pathlib.Path(p).exists() and pathlib.Path(p2).exists())
    state["dmg"] = dmg[:-1] + bytes([dmg[-1] ^ 1]); n_before = len(list(dest.iterdir()))
    try: updater.download(con, dest_dir=dest); good = False
    except updater.UpdateError as e: good = "checksum" in str(e)
    check("a DMG that was swapped (one byte different) is rejected and deleted", good and len(list(dest.iterdir())) == n_before)
    state["dmg"] = dmg; state["extra_bytes"] = 5000
    try: updater.download(con, dest_dir=dest); good = False
    except updater.UpdateError: good = True
    check("a download bigger than the signed size is discarded", good and not list(dest.glob("*.part"))); state["extra_bytes"] = 0
    state["dmg"] = dmg[:1000]
    try: updater.download(con, dest_dir=dest); good = False
    except updater.UpdateError: good = True
    check("a truncated download is rejected", good and not list(dest.glob("*.part"))); state["dmg"] = dmg
    db.set_setting(con, "update_available", None)
    try: updater.download(con, dest_dir=dest); good = False
    except updater.UpdateError as e: good = "No update" in str(e)
    check("download with no pending update is a clear error", good)
    db.set_setting(con, "update_available", dict(version="1.0.1", url="https://x/y.dmg", sha256="zz", size=1))
    try: updater.download(con, dest_dir=dest); good = False
    except updater.UpdateError: good = True
    check("a corrupted saved offer is refused", good)
    for evil in ("../../evil", "1.0.0/../../x", "1.0.0; touch x", "1.0", ""):
        db.set_setting(con, "update_available", dict(version=evil, url=f"{base}/x.dmg", sha256=sha, size=len(dmg)))
        try: updater.download(con, dest_dir=dest); good = False
        except updater.UpdateError: good = True
        check(f"a hostile version string is refused: {evil!r}", good)
    check("...and nothing was written outside the download folder", not (tmp / "evil").exists() and not (tmp.parent / "evil").exists())
    db.set_setting(con, "update_available", None)
    # ------------------------------------------------ crash reports
    for i in range(30): crashlog.record("test", ValueError(f"boom {i}"), "unit")
    check("only the newest 25 reports are kept", len(crashlog.list_reports()) == 25)
    crashlog.clear(); check("clear removes all", crashlog.list_reports() == [])
    SECRET = "Secret Artist - Secret Title"
    for label, exc in [("quoted filename with spaces", FileNotFoundError(2, f"No such file or directory: '/Volumes/DJ STICK/Music/{SECRET}.mp3'")),
                       ("double-quoted", KeyError(f'"{SECRET}"')), ("unquoted rooted path with spaces", RuntimeError(f"decode failed for /Users/tommy/Music/{SECRET}.wav at byte 4")),
                       ("email", RuntimeError("license for tommy@example.com failed")), ("tilde path", RuntimeError(f"cannot read ~/Music/{SECRET}.aif")), ("sql value", RuntimeError(f"constraint failed: tracks.title = '{SECRET}'"))]:
        try: raise exc
        except Exception as e: crashlog.record("test", e, "unit")
    blob = json.dumps(crashlog.list_reports()) + crashlog.bundle()
    check("no part of a title, artist, path or email survives in reports", not any(x in blob for x in ("Secret", "tommy", "/Volumes", "/Users", "DJ STICK", "example.com")), [x for x in ("Secret", "tommy", "/Volumes", "/Users", "example.com") if x in blob])
    r0 = crashlog.list_reports()[0]; check("a report keeps the useful parts: type, function and line", r0["type"] and "unit" in r0["where"] and r0["version"] is not None and ":" in r0["stack"])
    check("the stack shows code locations only (no absolute paths)", "/Users" not in r0["stack"] and "/var/" not in r0["stack"] and "updater_crash_test.py:" in r0["stack"], r0["stack"][:200])
    check("unseen reports are listed", len(crashlog.list_reports(only_unseen=True)) == 6); crashlog.mark_seen(); check("mark_seen hides them from the banner", crashlog.list_reports(only_unseen=True) == [] and len(crashlog.list_reports()) == 6)
    long = RuntimeError("x" * 5000); crashlog.record("test", long, "y" * 500); check("very long messages and contexts are cut", all(len(r["message"]) <= 300 and len(r["where"]) <= 80 for r in crashlog.list_reports()))
    orig = crashlog._dir
    crashlog._dir = lambda: (_ for _ in ()).throw(OSError("disk full")); check("record() never raises even if the disk is full", crashlog.record("test", ValueError("x"), "y") is None); crashlog._dir = orig
    crashlog.clear(); crashlog.install_hooks("9.9.9")
    def boom(): raise RuntimeError("thread exploded")
    t = threading.Thread(target=boom, name="bg-worker"); t.start(); t.join(); time.sleep(0.2)
    check("an unhandled error in a background thread is recorded", any(r["kind"] == "thread" and "bg-worker" in r["where"] for r in crashlog.list_reports()))
    check("the report carries the app version", all(r["version"] == "9.9.9" for r in crashlog.list_reports()))
    # ------------------------------------------------ HTTP layer
    sv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler); sp = sv.server_address[1]; threading.Thread(target=sv.serve_forever, daemon=True).start()
    def api(method, path, body=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", sp, timeout=20); h = {"Content-Type": "application/json"}
        if host: h["Host"] = host
        c.request(method, path, json.dumps(body) if body is not None else None, h); r = c.getresponse(); d = r.read(); c.close()
        try: return r.status, json.loads(d)
        except ValueError: return r.status, d
    crashlog.clear()
    s, j = api("GET", "/api/track/not-a-number"); check("a server error returns a message, not a hang", s == 500 and "error" in j, (s, j))
    s, j = api("GET", "/api/crashes"); check("...and it was recorded as a crash report", s == 200 and len(j) == 1 and j[0]["kind"] == "request", (s, j))
    s, j = api("GET", "/api/crash-report"); check("the report text is available for copying", s == 200 and "problem report" in j["text"] and "support_email" in j, (s, j))
    s, j = api("POST", "/api/crashes/seen", {}); s2, j2 = api("GET", "/api/crashes"); check("marking seen clears the banner list", j["marked"] == 1 and j2 == [])
    s, j = api("GET", "/api/crashes?all=1"); check("...but the history is still there", len(j) == 1)
    s, j = api("POST", "/api/crashes/clear", {}); check("clearing works", j["cleared"] == 1)
    s, j = api("GET", "/api/update"); check("update status endpoint works", s == 200 and "enabled" in j and j["current"] == server.VERSION and j["auto"] is True, (s, j))
    s, j = api("POST", "/api/update/check", {}); check("update check endpoint returns a state", s == 200 and j["state"] in ("available", "uptodate", "error", "disabled"), (s, j))
    s, j = api("POST", "/api/update/auto", {"on": False}); s2, j2 = api("GET", "/api/update"); check("automatic checks can be toggled over the API", j["auto"] is False and j2["auto"] is False)
    s, j = api("POST", "/api/update/auto", {"on": "false"}); check("a string 'false' is not treated as true", j["auto"] is False)
    db.set_setting(con, "update_available", None)
    s, j = api("POST", "/api/update/download", {}); jid = j["job"]; time.sleep(1.2); s, jj = api("GET", "/api/jobs/" + jid); check("download with nothing pending fails inside the job with a clear message", jj["state"] == "error" and "No update" in jj["message"], jj)
    s, j = api("POST", "/api/crashes/clear", {}, host="evil.example"); check("foreign Host refused", s == 403)
    sv.shutdown(); srv.shutdown(); shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{ok} checks passed, {fail} failed."); sys.exit(1 if fail else 0)

if __name__ == "__main__":
    main()
