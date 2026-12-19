"""i18n tests (19 Oct 2026): the string tables and the i18n layer.
  - cratedeck/ui/i18n.js unit tests (node tests/i18n_unit.js)
  - lang/en.json and lang/es.json: same keys, same kinds (text / plural), same {slots} and HTML tags, valid {@terms}
  - every tx()/txh() key used in the UI exists; keys nothing uses are reported
  - Spanish: glossary terms only through {@tokens} (so one edit in @terms changes them everywhere), no "vosotros", no untranslated English
Run: .venv/bin/python tests/i18n_test.py        (exits non-zero on any failure)"""
import json, pathlib, re, subprocess, sys
ROOT = pathlib.Path(__file__).resolve().parent.parent
UI = ROOT / "cratedeck" / "ui"
LANG = UI / "lang"
en = json.loads((LANG / "en.json").read_text(encoding="utf-8"))
es_all = json.loads((LANG / "es.json").read_text(encoding="utf-8"))
terms = es_all.get("@terms", {})
es = {k: v for k, v in es_all.items() if k != "@terms"}
fails = []
def fail(msg): fails.append(msg)

# English words / names that may stay in Spanish text (see GLOSSARY_es.md "Se quedan en inglés")
ALLOWED_ENGLISH = set(w.lower() for w in """
SpinList ClubPlugins rekordbox Rekordbox Serato CDJ CDJs XDJ OPUS-QUAD OMNIS-DUO OneLibrary Pro DJ Link Camelot Master Tempo AlphaTheta Pioneer macOS Mac Finder Wi-Fi Ethernet
MP3 WAV AIFF FLAC M4A AAC ALAC ID3 exFAT FAT32 HFS APFS USB BPM CSV PDF ZIP DMG ms dB RMS VU LD-1 MT RGB
nederlands italiano smart aqua compatible color audio zoom beta instrumental crates crate acapella firmware pid english español atmos ableton live traktor virtual dj engine denon
sqlite integrity_check cue cues hot memory loop loops grid grids playlist playlists stem stems remixer key Key Peak Reset sleek
Auto-cue Auto Link Export Set pdb db Ember Prism Aurora Neon Mono Sunset Ocean Forest Lava Candy Cyber Gold Rose Thermal Spectrum Mint Violet Copper Glacier Infrared
beat beats breakdown build drop outro mix mixes tempo DJ DJs Matching Bitrate Default Trash PIONEER Library Preferences Downloads Applications
""".split())
# ordinary English words that must not appear in Spanish text (words that are also Spanish, like "no", "color", "error", "total", are left out on purpose)
ENGLISH_STOP = set("""
the and your you yours are was were this that these those with from have had will would could should been being does did not but for into onto over under about after before
while when where which what who whom whose than then them they their there here also just only very more most some any each every other another such same both either neither
can may might must shall please click select choose open close save cancel delete remove add apply done undo redo copy paste import export file files folder folders drive drives
track tracks song songs playlist playlists library start stop play pause next back loading working failed warning ready wrong missing found check checked checking
make made sure use used using need needs needed want wants unable cannot cant dont doesnt isnt arent wont already again still never always every first last all none
new old more less many much few little big small high low fast slow long short quick settings setting option options help support report send sent sending
""".split()) - {"no", "color"}
BAD_PLURAL_KEYS = {"zero", "one", "two", "few", "many", "other"}

def variants(v):
    return [v] if isinstance(v, str) else [v[c] for c in sorted(v)]
def slots(s):
    s = s.replace("{{", "").replace("}}", "")
    return set(re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", s))
def tags(s):
    return sorted(re.findall(r"<[^>]+>", s))
def plain(s):
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"&\w+;", " ", s)
    s = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", " ", s)          # e-mail addresses
    s = re.sub(r"\{@?[A-Za-z_]+\}", " ", s)
    return s

# ---- i18n.js unit tests
r = subprocess.run(["node", str(ROOT / "tests" / "i18n_unit.js")], capture_output=True, text=True)
print(r.stdout.strip() or r.stderr.strip())
if r.returncode: fail("i18n.js unit tests failed")

# ---- same keys, same kinds
for k in sorted(set(en) - set(es)): fail(f"key missing in es.json: {k}")
for k in sorted(set(es) - set(en)): fail(f"key only in es.json: {k}")
for k in sorted(set(en) & set(es)):
    a, b = en[k], es[k]
    if isinstance(a, str) != isinstance(b, str):
        a, b = {"other": a} if isinstance(a, str) else a, {"other": b} if isinstance(b, str) else b      # a language may need a plural where the other has one text
        if "other" not in a or "other" not in b: fail(f"{k}: plural entry without 'other'"); continue
    if isinstance(a, dict):
        if not set(a) <= BAD_PLURAL_KEYS | {str(i) for i in range(0, 100)}: fail(f"{k}: odd plural categories {sorted(a)}")
        if "other" not in a and "one" not in a: fail(f"{k}: English plural needs other/one")
        if "other" not in b: fail(f"{k}: Spanish plural needs other")
    sa = set().union(*[slots(x) for x in variants(a)])
    sb = set().union(*[slots(x) for x in variants(b)])
    if sa != sb: fail(f"{k}: slots differ en {sorted(sa)} vs es {sorted(sb)}")
    ta = sorted(sum([tags(x) for x in variants(a)], [])); tb = sorted(sum([tags(x) for x in variants(b)], []))
    if set(ta) != set(tb): fail(f"{k}: HTML tags differ en {sorted(set(ta))} vs es {sorted(set(tb))}")
    for x in variants(a):
        if "{@" in x: fail(f"{k}: English text uses a {{@term}}")
    if k.endswith("_html") is False and any(re.search(r"<[a-z]", x) for x in variants(a)) and not re.search(r"_html$|\.html$", k):
        fail(f"{k}: markup in a key that does not end in _html")

# ---- terms
tokens_used = set()
for k, v in es.items():
    for x in variants(v):
        for m in re.findall(r"\{@([A-Za-z_]+)\}", x):
            tokens_used.add(m[0].lower() + m[1:])
            if m[0].lower() + m[1:] not in terms: fail(f"{k}: unknown term {{@{m}}}")
for t in terms:
    if t not in tokens_used: print(f"note: term @{t} is not used by any string")
# literal glossary words outside @terms (a changed term would miss them)
LITERAL = {}
for name in ("track", "tracks", "song", "songs", "playlist", "playlists", "cue", "cues", "hot_cue", "hot_cues", "memory_cue", "memory_cues", "loop", "loops",
             "grid", "grids", "beat_grid_long", "waveform", "waveforms", "key", "keys", "library", "folder", "folders", "stem", "stems"):
    if name in terms: LITERAL[name] = terms[name]
lit_re = {n: re.compile(r"(?<![\w@{-])" + re.escape(v) + r"(?![\w}-])", re.I) for n, v in LITERAL.items()}
for k, v in es.items():
    for x in variants(v):
        s = re.sub(r"\{@?[A-Za-z_]+\}", " ", re.sub(r"<[^>]+>", " ", x))
        for n, rx in lit_re.items():
            if rx.search(s): fail(f"{k}: writes the glossary term '{LITERAL[n]}' directly; use {{@{n}}}  -> {x[:80]}")
# ---- vosotros
VOS = re.compile(r"\b(vosotros|vosotras|vuestr[oa]s?|os|habéis|tenéis|podéis|queréis|sois|estáis|vais|[a-záéíóú]+áis|[a-záéíóú]+éis)\b", re.I)
for k, v in es.items():
    for x in variants(v):
        for m in VOS.finditer(plain(x)):
            w = m.group(0).lower()
            if w in ("os",) or w.endswith(("áis", "éis")) or w in ("vosotros", "vosotras", "habéis", "tenéis", "podéis", "queréis", "sois", "estáis", "vais") or w.startswith("vuestr"):
                fail(f"{k}: 'vosotros' form '{w}' (use tú / ustedes)  -> {x[:80]}")
# ---- untranslated English
for k in sorted(set(en) & set(es)):
    for a, b in zip(variants(en[k]), variants(es[k])):
        words = re.findall(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ_'-]*", plain(b))
        eng = [w for w in words if len(w) >= 3 and w.lower() not in ALLOWED_ENGLISH]
        if a == b and eng:
            fail(f"{k}: Spanish text is identical to English  -> {b[:80]}")
            continue
        stop = [w for w in words if w.lower() in ENGLISH_STOP and w.lower() not in ALLOWED_ENGLISH]
        if stop:
            fail(f"{k}: English words in Spanish text {stop[:4]}  -> {b[:80]}")

# ---- Dutch (20 Oct 2026): lang/nl.json must follow the same rules as Spanish (keys, kinds, slots, tags, no untranslated English, no {@terms}); informal "je"
NL_FILE = LANG / "nl.json"
if NL_FILE.exists():
    nl = json.loads(NL_FILE.read_text(encoding="utf-8"))
    # Dutch words that are also on the English stop list (UI verbs Dutch apps keep, or plain Dutch words)
    NL_OK = {"open", "start", "stop", "play", "pause", "back", "help", "check", "send", "import", "export", "copy", "paste", "apply", "cancel", "report", "support", "settings", "next", "fast", "slow", "short", "quick", "little", "big", "small", "sure", "track", "tracks", "was", "had", "were"}   # "track" is the DJ word Dutch DJs use; was/had/were are Dutch words too
    for k in sorted(set(en) - set(nl)): fail(f"key missing in nl.json: {k}")
    for k in sorted(set(nl) - set(en)): fail(f"key only in nl.json: {k}")
    for k in sorted(set(en) & set(nl)):
        a, b = en[k], nl[k]
        if isinstance(a, str) != isinstance(b, str):
            a, b = {"other": a} if isinstance(a, str) else a, {"other": b} if isinstance(b, str) else b
        if isinstance(a, dict) and "other" not in b: fail(f"{k}: Dutch plural needs other")
        sa = set().union(*[slots(x) for x in variants(a)]); sb = set().union(*[slots(x) for x in variants(b)])
        if sa != sb: fail(f"{k}: slots differ en {sorted(sa)} vs nl {sorted(sb)}")
        ta = sorted(sum([tags(x) for x in variants(a)], [])); tb = sorted(sum([tags(x) for x in variants(b)], []))
        if set(ta) != set(tb): fail(f"{k}: HTML tags differ en {sorted(set(ta))} vs nl {sorted(set(tb))}")
        for x in variants(b):
            if "{@" in x: fail(f"{k}: nl.json does not use {{@terms}}")
        for x, y in zip(variants(a), variants(b)):
            words = re.findall(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ_'-]*", re.sub(r"[“\"][^”\"]*[”\"]", " ", plain(y)))     # quoted UI labels and rule names may stay English
            stop = [w for w in words if w.lower() in ENGLISH_STOP and w.lower() not in ALLOWED_ENGLISH and w.lower() not in NL_OK]
            if len(stop) >= 2: fail(f"{k}: English words in Dutch text {stop[:4]}  -> {y[:80]}")
            if re.search(r"(?<![}\d])\b(u|uw)\b", re.sub(r"<[^>]+>", " ", y)) and not re.search(r"\bu\.s\.", plain(y).lower()): fail(f"{k}: formal 'u/uw' in Dutch text (use je/jouw)  -> {y[:80]}")
    print(f"nl.json: {len(nl)} keys checked")

# ---- Italian (20 Oct 2026): lang/it.json follows the same rules as Dutch (keys, kinds, slots, tags, no untranslated English, no {@terms}); informal "tu", English loanwords never take an English plural -s
IT_FILE = LANG / "it.json"
if IT_FILE.exists():
    it = json.loads(IT_FILE.read_text(encoding="utf-8"))
    # English UI words that Italian apps keep as they are (file, stop, play...)
    IT_OK = {"open", "start", "stop", "play", "pause", "back", "help", "check", "send", "import", "export", "copy", "paste", "apply", "cancel", "report", "support", "settings", "next", "fast", "slow", "short", "quick", "little", "big", "small", "sure", "track", "file", "undo", "redo", "folder", "drive", "library"}
    IT_PLURAL = re.compile(r"\b(playlists|loops|cues|stems|tracks|crates|presets|plug-ins|drops|files)\b")      # loanwords stay invariable in Italian: "le playlist", "i loop", "i file"
    IT_IMPERSONAL = re.compile(r"\b(Fare clic|fare clic|È possibile|è possibile|Selezionare|Premere|Fai clic su)\b")   # tu register: "Scegli", "Premi", "Puoi"; "Fare clic" is the formal/impersonal form
    for k in sorted(set(en) - set(it)): fail(f"key missing in it.json: {k}")
    for k in sorted(set(it) - set(en)): fail(f"key only in it.json: {k}")
    for k in sorted(set(en) & set(it)):
        a, b = en[k], it[k]
        if isinstance(a, str) != isinstance(b, str):
            a, b = {"other": a} if isinstance(a, str) else a, {"other": b} if isinstance(b, str) else b
        if isinstance(a, dict) and "other" not in b: fail(f"{k}: Italian plural needs other")
        sa = set().union(*[slots(x) for x in variants(a)]); sb = set().union(*[slots(x) for x in variants(b)])
        if sa != sb: fail(f"{k}: slots differ en {sorted(sa)} vs it {sorted(sb)}")
        ta = sorted(sum([tags(x) for x in variants(a)], [])); tb = sorted(sum([tags(x) for x in variants(b)], []))
        if set(ta) != set(tb): fail(f"{k}: HTML tags differ en {sorted(set(ta))} vs it {sorted(set(tb))}")
        for x in variants(b):
            if "{@" in x: fail(f"{k}: it.json does not use {{@terms}}")
        for x, y in zip(variants(a), variants(b)):
            words = re.findall(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ_'-]*", re.sub(r"[“\"][^”\"]*[”\"]", " ", plain(y)))     # quoted UI labels and rule names may stay English
            stop = [w for w in words if w.lower() in ENGLISH_STOP and w.lower() not in ALLOWED_ENGLISH and w.lower() not in IT_OK]
            if len(stop) >= 2: fail(f"{k}: English words in Italian text {stop[:4]}  -> {y[:80]}")
            m = IT_PLURAL.search(re.sub(r"[“\"][^”\"]*[”\"]", " ", plain(y)))
            if m: fail(f"{k}: English plural '{m.group(0)}' in Italian text (loanwords are invariable)  -> {y[:80]}")
            m = IT_IMPERSONAL.search(plain(y))
            if m: fail(f"{k}: impersonal/formal '{m.group(0)}' in Italian text (use tu)  -> {y[:80]}")
    print(f"it.json: {len(it)} keys checked")

# ---- keys used by the code
src = {}
for f in sorted(UI.glob("*.js")) + [UI / "index.html"]:
    if ".bak" in f.name or ".2026" in f.name: continue
    src[f.name] = f.read_text(encoding="utf-8")
used = set(); dyn_prefix = set()
CALL = re.compile(r"\btx[hls]?\(\s*([\"'`])")
for name, text in src.items():
    if name == "i18n.js": continue
    for m in CALL.finditer(text):
        q = m.group(1); i = m.end(); j = i
        while j < len(text) and text[j] != q:
            if text[j] == "\\": j += 1
            j += 1
        lit = text[i:j]; after = text[j + 1:j + 12].lstrip()
        if "${" in lit: dyn_prefix.add(lit.split("${")[0]); continue
        if after.startswith("+"): dyn_prefix.add(lit); continue
        if re.fullmatch(r"[a-z0-9_]+(\.[a-z0-9_]+)+", lit): used.add(lit)
    for m in re.finditer(r"data-i18n(?:-[a-z-]+)?=\"([^\"]+)\"", text): used.add(m.group(1))
    for m in re.finditer(r"[\"'`]((?:app|app2|br|lh|wv|dk|xp|st|pl|par|se|ud|gv|sl|th|sb|kf|idx|cdj|common|lang)\.[a-z0-9_.]+)[\"'`]", text): used.add(m.group(1))   # keys kept in tables / passed around
for name in sorted((ROOT / "cratedeck").glob("*.py")) + sorted((ROOT / "cratedeck" / "prolink").glob("*.py")):
    if ".bak" in name.name or ".2026" in name.name or name.name == "msgs.py": continue
    for m in re.finditer(r"\bMsg\(.*?,\s*[\"']([a-z0-9_.]+)[\"']", name.read_text(encoding="utf-8"), re.S):
        used.add("msg." + m.group(1))
missing = sorted(k for k in used if k not in en)
missing = [k for k in missing if not k.endswith((".", "_"))]
for k in missing: fail(f"code uses key that is not in en.json: {k}")
unused = sorted(k for k in en if k not in used and not any(k.startswith(p) for p in dyn_prefix if p) and not k.startswith(("common.", "lang.", "cdj.lab.", "app.smart.op.")))
print(f"{len(en)} keys; {len(used)} referenced literally; {len(unused)} not referenced literally" + (": " + ", ".join(unused[:12]) + (" ..." if len(unused) > 12 else "") if unused else ""))
if len(unused) > 40: fail(f"{len(unused)} keys nothing uses (dead strings?)")

if fails:
    print(f"\n{len(fails)} problem(s):")
    for f in fails[:80]: print(" -", f)
    if len(fails) > 80: print(f" ... and {len(fails) - 80} more")
    sys.exit(1)
print("i18n tables OK")
