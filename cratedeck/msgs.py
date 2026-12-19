"""Stable message codes for text the person reads in the window (19 Oct 2026, Spanish version).

A Msg is a plain str (the English text, exactly as before) that also carries a stable `code` and the `params` the text was built from.
Old code and old clients keep using it as a string; the window looks the code up in ui/lang/<language>.json ("msg.<code>") and fills the
params, falling back to the English text. Nothing here changes a file written to a drive, the database or the analysis.

    raise PermissionError(Msg("This drive is read-only.", "usb.read_only", name=name))      # str(e) is unchanged
    job.update(**msgs.fields("message", Msg(f"Writing {n} tracks", "export.writing", n=n)))  # message + message_code + message_params
    result["warnings"] = list(items); result.update(msgs.list_fields("warnings", items))     # warnings_msgs = [{code, params}, ...]

Rules for params: JSON-safe values only (str, int, float, bool); put the exact numbers/names in, never pre-formatted text; the window formats them.
Every code used here needs a matching "msg.<code>" key in ui/lang/en.json (whose text is the English text with {param} slots) and es.json.
"""


class Msg(str):
    """The English text plus (code, params). Behaves as the str everywhere."""

    def __new__(cls, text, code=None, **params):
        o = super().__new__(cls, text)
        o.code = code
        o.params = params
        return o

    def __reduce__(self):                    # survives copy/pickle
        return (_rebuild, (str(self), self.code, self.params))


def _rebuild(text, code, params):
    return Msg(text, code, **params)


def of(x):
    """The Msg inside x (a Msg, or an exception whose first argument is one), else None."""
    if isinstance(x, Msg):
        return x
    a = getattr(x, "args", None)
    if a and isinstance(a[0], Msg):
        return a[0]
    return None


def fields(name, x, prefix="", limit=None):
    """{name: text, name_code: ..., name_params: {...}} -- the code fields are left out when x has no code (so old shapes are unchanged).
    prefix: English-only technical text put in front of the message in `name` (e.g. "ValueError: "); a coded message also gets it as name_prefix,
    because the code's text does not contain it. limit: cut the plain text to that many characters (the code's text is not cut)."""
    out = {name: (prefix + str(x))[:limit]}
    m = of(x)
    if m is not None and m.code:
        out[name + "_code"] = m.code
        out[name + "_params"] = dict(m.params)
        if prefix:
            out[name + "_prefix"] = prefix
    return out


def put(d, name, x, prefix="", limit=None):
    """Set d[name] (+ code fields) to message x. Code fields left by an earlier message in d are removed first, so a plain-text message
    never shows a stale translation. Returns d."""
    for k in (name + "_code", name + "_params", name + "_prefix"):
        d.pop(k, None)
    d.update(fields(name, x, prefix, limit))
    return d


def copy(dst, src, name):
    """Copy the message dst[name] <- src[name] together with its code fields (an uncoded source clears them in dst). Returns dst."""
    for k in (name + "_code", name + "_params", name + "_prefix"):
        dst.pop(k, None)
        if k in src:
            dst[k] = src[k]
    dst[name] = src.get(name, "")
    return dst


def put_list(d, name, items):
    """Set d[name + "_msgs"] for the list d[name] (removing a stale one). Returns d."""
    d.pop(name + "_msgs", None)
    d.update(list_fields(name, items))
    return d


def list_fields(name, items):
    """{name_msgs: [{code, params} | {} ...]} parallel to a list of messages `items`; {} when none of them has a code."""
    ms = [of(i) for i in items]
    if not any(m is not None and m.code for m in ms):
        return {}
    return {name + "_msgs": [dict(code=m.code, params=dict(m.params)) if m is not None and m.code else {} for m in ms]}
