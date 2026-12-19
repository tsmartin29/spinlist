"""Musical key helpers: normalise anything to Camelot, harmonic-compatibility."""
import re

_OPEN = {"C": "8B", "Db": "3B", "C#": "3B", "D": "10B", "Eb": "5B", "D#": "5B", "E": "12B", "F": "7B",
         "Gb": "2B", "F#": "2B", "G": "9B", "Ab": "4B", "G#": "4B", "A": "11B", "Bb": "6B", "A#": "6B", "B": "1B",
         "Cm": "5A", "C#m": "12A", "Dbm": "12A", "Dm": "7A", "D#m": "2A", "Ebm": "2A", "Em": "9A", "Fm": "4A",
         "F#m": "11A", "Gbm": "11A", "Gm": "6A", "G#m": "1A", "Abm": "1A", "Am": "8A", "A#m": "3A",
         "Bbm": "3A", "Bm": "10A"}
_CAM = re.compile(r"^(1[0-2]|[1-9])([ABab])$")

CAMELOT_TO_NAME = {v: k for k, v in reversed(list(_OPEN.items())) if k in
                   ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B",
                    "Cm", "C#m", "Dm", "Ebm", "Em", "Fm", "F#m", "Gm", "G#m", "Am", "Bbm", "Bm")}


def to_camelot(k):
    if not k:
        return None
    k = str(k).strip()
    m = _CAM.match(k)
    if m:
        return f"{int(m.group(1))}{m.group(2).upper()}"
    k = k.replace("♯", "#").replace("♭", "b").replace(" minor", "m").replace(" major", "").replace("min", "m").replace("maj", "")
    k = k[:1].upper() + k[1:]
    return _OPEN.get(k)


def compatible(k):
    """Camelot keys that mix harmonically with k, most-to-least energetic-neutral: same, ±1, relative."""
    c = to_camelot(k)
    if not c:
        return []
    n, l = int(c[:-1]), c[-1]
    up, dn = n % 12 + 1, (n - 2) % 12 + 1
    other = "B" if l == "A" else "A"
    return [c, f"{up}{l}", f"{dn}{l}", f"{n}{other}"]


def energy_shift(a, b):
    """+1 if b is a semitone-energy boost from a (e.g. 8A -> 9A), -1 for down, 0 otherwise."""
    ca, cb = to_camelot(a), to_camelot(b)
    if not ca or not cb or ca[-1] != cb[-1]:
        return 0
    d = (int(cb[:-1]) - int(ca[:-1])) % 12
    return 1 if d == 1 else -1 if d == 11 else 0
