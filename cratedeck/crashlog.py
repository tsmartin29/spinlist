"""Crash and error reports, kept on this Mac. Nothing is ever uploaded automatically.

When something unexpected fails, a small report is saved. The app then offers to copy it (or open an email to support) so the person
decides whether to send it. Reports are scrubbed on a best-effort basis: quoted text, folder paths and email addresses are removed and
messages are cut short. Only the newest 25 are kept."""
import json
import os
import pathlib
import platform
import re
import sys
import threading
import time
import traceback

from . import db

KEEP = 25
MAX_MSG = 300
MAX_STACK = 3500
PATH_RE = re.compile(r"(?:/[^\s'\"():,;<>\]\[{}]+){2,}")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_lock = threading.Lock()
VERSION = "?"


def _dir():
    d = db.HOME / "crashes"
    d.mkdir(parents=True, exist_ok=True)
    return d


QUOTED_RE = re.compile(r"""(['"])(?:(?!\1).){0,400}\1""")
ROOTED_RE = re.compile(r"(?:/Users|/Volumes|/private|/var|/tmp|/Library|/Applications|/System|/opt|/home|~)/[^\n]*")


def scrub(text, limit=MAX_MSG):
    """Best effort: quoted text (where file names, titles and values live) becomes '...', paths and emails are removed, length is capped.
    Free text inside an error message can still in theory carry something personal, so the app tells people to read a report before sending."""
    s = str(text or "")
    s = QUOTED_RE.sub("'…'", s)
    s = ROOTED_RE.sub("<path>", s)
    s = PATH_RE.sub("<path>", s)
    s = EMAIL_RE.sub("<email>", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def _scrub_stack(tb_text):
    """Keep the function names and line numbers (useful), drop everything that could be personal."""
    out = []
    for line in tb_text.splitlines():
        m = re.match(r'\s*File "([^"]+)", line (\d+), in (.+)', line)
        if m:
            f = m.group(1)
            short = "cratedeck/" + f.split("cratedeck/")[-1] if "cratedeck/" in f else pathlib.Path(f).name
            out.append(f"{short}:{m.group(2)} in {m.group(3)}")
        elif line.strip() and not line.startswith(" "):
            out.append(scrub(line))
    return "\n".join(out)[:MAX_STACK]


def record(kind, exc, context=""):
    """Save a report. Never raises (a crash reporter that crashes is worse than none)."""
    try:
        tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        rep = dict(id=time.strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(3).hex(), at=time.strftime("%Y-%m-%d %H:%M:%S"), kind=str(kind)[:30],
                   where=scrub(context, 80), type=type(exc).__name__, message=scrub(exc), stack=_scrub_stack(tb), version=VERSION,
                   macos=platform.mac_ver()[0], arch=platform.machine(), python=platform.python_version(), seen=False)
        with _lock:
            (_dir() / f"{rep['id']}.json").write_text(json.dumps(rep))
            old = sorted(_dir().glob("*.json"), key=lambda f: f.stat().st_mtime_ns)
            for f in old[:max(0, len(old) - KEEP)]:
                f.unlink(missing_ok=True)
        return rep["id"]
    except Exception:
        return None


def list_reports(only_unseen=False):
    out = []
    for f in sorted(_dir().glob("*.json"), key=lambda f: f.stat().st_mtime_ns, reverse=True):
        try:
            r = json.loads(f.read_text())
        except Exception:
            continue
        if only_unseen and r.get("seen"):
            continue
        out.append(r)
    return out


def bundle(ids=None):
    """Plain-text report for an email to support."""
    reps = [r for r in list_reports() if ids is None or r["id"] in ids][:10]
    if not reps:
        return "No problems have been recorded."
    head = [f"SpinList {VERSION} problem report", f"macOS {platform.mac_ver()[0]} ({platform.machine()}), Python {platform.python_version()}",
            "Folder paths, file names and quoted text were removed. Please read this before you send it.", ""]
    for r in reps:
        head += [f"[{r['at']}] {r['kind']} / {r['where']}", f"{r['type']}: {r['message']}", r["stack"], ""]
    return "\n".join(head)


def mark_seen(ids=None):
    n = 0
    for f in _dir().glob("*.json"):
        try:
            r = json.loads(f.read_text())
            if (ids is None or r["id"] in ids) and not r.get("seen"):
                r["seen"] = True
                f.write_text(json.dumps(r))
                n += 1
        except Exception:
            continue
    return n


def clear():
    n = 0
    for f in _dir().glob("*.json"):
        f.unlink(missing_ok=True)
        n += 1
    return n


def install_hooks(version):
    """Catch anything that escapes a request handler: unhandled errors in the main thread and in background threads."""
    global VERSION
    VERSION = version
    prev_exc, prev_thr = sys.excepthook, threading.excepthook

    def hook(t, e, tb):
        record("unhandled", e, "main")
        prev_exc(t, e, tb)

    def thook(args):
        record("thread", args.exc_value, args.thread.name if args.thread else "thread")
        prev_thr(args)

    sys.excepthook = hook
    threading.excepthook = thook
