"""Route modules: each feature area adds its API in its own file instead of editing server.py.

Any module named cratedeck/routes_<area>.py is found automatically (first request) and may define:

    get(con, parts, q)                 -> JSON-able object, or None when the path isn't its own      (GET /api/...)
    mutate(con, method, parts, body)   -> JSON-able object, or None                                  (POST/PATCH/PUT/DELETE)
    before(con, method, parts, body)   -> None, or a callable(result) run after the request succeeded (any mutating request,
                                          including server.py's own routes; e.g. undo history records before/after state)

`parts` is the URL path split on "/" (parts[0] == "api"); `q` the query string as a dict. Raise ValueError/PermissionError for a
plain message (server.py turns them into {"error": ...}). Long work: `from . import server; server.start_job(kind, fn)`.
Modules are tried in name order; server.py's own routes always win."""
import importlib
import pkgutil
import threading
import traceback

_MODS = None
_LOCK = threading.Lock()


def modules():
    global _MODS
    if _MODS is None:
        with _LOCK:
            if _MODS is None:
                from . import __path__ as pkg_path
                found = []
                for m in sorted(pkgutil.iter_modules(pkg_path), key=lambda m: m.name):
                    if m.name.startswith("routes_"):
                        try:
                            found.append(importlib.import_module(f"{__package__}.{m.name}"))
                        except Exception:              # one broken module never takes the app down
                            traceback.print_exc()
                _MODS = found
    return _MODS


def get(con, parts, q):
    for m in modules():
        fn = getattr(m, "get", None)
        if fn:
            r = fn(con, parts, q)
            if r is not None:
                return r
    return None


def mutate(con, method, parts, body):
    for m in modules():
        fn = getattr(m, "mutate", None)
        if fn:
            r = fn(con, method, parts, body)
            if r is not None:
                return r
    return None


def before(con, method, parts, body):
    """Callbacks to run with the result once the request has succeeded."""
    out = []
    for m in modules():
        fn = getattr(m, "before", None)
        if fn:
            try:
                cb = fn(con, method, parts, body)
            except Exception:
                traceback.print_exc()
                cb = None
            if cb:
                out.append(cb)
    return out


def after(callbacks, result):
    for cb in callbacks:
        try:
            cb(result)
        except Exception:
            traceback.print_exc()
