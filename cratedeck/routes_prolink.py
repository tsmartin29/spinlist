"""LINK EXPORT API (picked up by ext_routes.py).
GET  /api/prolink           status: on/off, interface, players seen, recent log
POST /api/prolink/start     {"interface": "en7"} (optional; the first wired interface otherwise)
POST /api/prolink/stop"""


from . import features, msgs
from .msgs import Msg


def _svc():
    from .prolink.service import SERVICE
    return SERVICE


def get(con, parts, q):
    if parts[:2] != ["api", "prolink"]:
        return None
    if not features.LINK_EXPORT:                    # off in 1.1.0 (features.py): nothing starts, the UI hides the button
        return dict(enabled=False, state="off", running=False)
    return dict(_svc().status(), enabled=True)


def mutate(con, method, parts, body):
    if parts[:2] != ["api", "prolink"] or method != "POST" or len(parts) < 3:
        return None
    if not features.LINK_EXPORT:
        return msgs.fields("error", Msg("LINK EXPORT is not part of this version.", "prolink.err.off"))      # a plain answer, not a crash report
    svc = _svc()
    if parts[2] == "start":
        try:
            svc.start((body or {}).get("interface") or None)
        except RuntimeError as e:
            raise ValueError(msgs.of(e) or str(e))
        except OSError as e:
            raise ValueError(Msg(f"Couldn't open the network ports LINK EXPORT needs ({e.strerror or e}). "
                                 "Is rekordbox, or another SpinList, running on this Mac? Close it and try again.", "prolink.err.ports", error=str(e.strerror or e)))
        return svc.status()
    if parts[2] == "stop":
        svc.stop()
        return svc.status()
    return None
