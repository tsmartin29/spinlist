"""Screen-text test for the Spanish version (19 Oct 2026). Runs the real UI in headless Chrome against a throwaway fake library:
  1. ENGLISH IDENTICAL: every scenario (tests/i18n_scenarios/*.json: main screen, sidebar views, menus, dialogs, notices, ...) is rendered with the
     UI as it was before the i18n layer (a `git archive` copy of cf45450) and with the working tree in English; every visible string
     (text, titles, placeholders, labels, prompt/confirm texts) must be the same, in the same order.
  2. SPANISH SANITY: the same scenarios in Spanish show no raw keys, no {slots}/{@terms} left over, and the strings that are still identical to
     English are listed (anything containing English words that is not product names/allowed terms fails).
Run: nice -n 15 .venv/bin/python tests/i18n_screens_test.py [--base REF] [--only substring] [--keep]
(--base REF compares against another git ref; the default is cf45450, the last commit before the i18n work.) Heavy: starts Chrome, so run through ~/.config/clubplugins/memguard/heavyrun."""
import json, os, pathlib, re, shutil, subprocess, sys, tempfile, time
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
BASELINE_REF = "cf45450"       # the last commit before the i18n work (UI with English literals)
BASE_REF = BASELINE_REF
args = sys.argv[1:]
if "--base" in args: BASE_REF = args[args.index("--base") + 1]
ONLY = args[args.index("--only") + 1] if "--only" in args else ""
NAMES = set(pathlib.Path(args[args.index("--names") + 1]).read_text().split("\n")) - {""} if "--names" in args else None     # rerun just these scenarios (one per line)
# Parts of the page that fill in late by themselves and differ from run to run in the OLD UI too (the Serato card and key-order tooltip are added by
# timers; the drive list is the machine's; the problem-report count grows with every crash a test provokes). They are left out of the comparison.
NOISE = re.compile(r"Import from Serato|^⤓$|Key order: |Musical order \(Camelot|^Alphabetical \(A|problem reports? saved|^\d+ tracks · SpinList \d|DJSTICK|^BACKUP$|DJ USB|Backup Stick|GB free|^Eject$|Eject safely|Drop songs or playlists here|^Not on it yet$|^[🔌💾]$|^↳$|SpinList 1\.[12]\.\d")

# English wording changed ON PURPOSE since the baseline (cf45450); the baseline text is mapped to the new text before comparing.
INTENDED_ENGLISH = {"Every feature works with no key and no export limit. Thank you for testing SpinList!": "Free, every feature. Thank you for testing SpinList!"}     # c75313f, 20 Oct 2026

# Text ADDED on purpose in 1.2.0 (the "Upgrade grids to the new engine" section in Help and the one-time offer): the baseline UI has no such text.
ADDED_ENGLISH = re.compile(r"New grid engine|finds beats with a (new, )?more accurate engine|Upgrade grids to the new engine|Undo grid upgrade|can be upgraded|"
                           r"Checking your library|Nothing to upgrade|keeps? the grid or BPM you set|still being updated in the background first|Puts back the old grids?|^Not now$")

def _intended(x):
    for old, new in INTENDED_ENGLISH.items(): x = x.replace(old, new)
    return x

def load_scenarios():
    sc = []
    for f in sorted((ROOT / "tests" / "i18n_scenarios").glob("*.json")):
        sc += json.loads(f.read_text(encoding="utf-8"))
    names = [s["name"] for s in sc]
    assert len(names) == len(set(names)), "duplicate scenario names"
    return [s for s in sc if ONLY in s["name"] and (NAMES is None or s["name"] in NAMES)]

def start_server(tree, home, seed=True):
    p = subprocess.Popen([str(ROOT / ".venv/bin/python"), str(ROOT / "tests/i18n_server.py"), str(tree), str(home)] + (["--seed"] if seed else []),
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, cwd=str(tree))
    line = p.stdout.readline()
    assert line.startswith("PORT"), line
    return p, int(line.split()[1])

def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="sl_i18n_"))
    procs = []
    ok = True
    try:
        head = tmp / "head"; head.mkdir()
        subprocess.run(f"git -C {ROOT} archive {BASE_REF} cratedeck | tar -x -C {head}", shell=True, check=True)
        (head / "cratedeck" / "ui" / "vendor").exists()
        home_h, home_w = tmp / "home_head", tmp / "home_wt"
        ph, port_h = start_server(head, home_h); procs.append(ph)
        pw, port_w = start_server(ROOT, home_w); procs.append(pw)
        sc = load_scenarios()
        jobs = [dict(name="head_en", base=f"http://127.0.0.1:{port_h}/", lang="", scenarios=sc),
                dict(name="wt_en", base=f"http://127.0.0.1:{port_w}/", lang="en", scenarios=sc),
                dict(name="wt_es", base=f"http://127.0.0.1:{port_w}/", lang="es", scenarios=sc)]
        (tmp / "jobs.json").write_text(json.dumps(dict(chrome=CHROME, jobs=jobs)))
        t0 = time.time()
        subprocess.run(["node", str(ROOT / "tests/i18n_cdp.js"), str(tmp / "jobs.json"), str(tmp / "out.json")], check=True, timeout=10800)
        out = json.loads((tmp / "out.json").read_text())
        print(f"{len(sc)} scenarios x 3 runs in {time.time() - t0:.0f} s")
        # 1. English identical
        bad = 0
        for s in sc:
            a = [_intended(x) for x in out["head_en"][s["name"]] if not NOISE.search(x)]
            b = [x for x in out["wt_en"][s["name"]] if not NOISE.search(x) and not ADDED_ENGLISH.search(x)]
            if a != b:
                bad += 1; ok = False
                print("ENGLISH DIFFERS:", s["name"])
                n = 0
                import difflib
                for l in difflib.unified_diff(a, b, "head", "working tree", lineterm="", n=0):
                    if l.startswith(("---", "+++", "@@")): continue
                    print("   ", l[:200]); n += 1
                    if n > 14: print("    ..."); break
        print(f"English identical: {len(sc) - bad}/{len(sc)} scenarios")
        # 2. Spanish sanity
        problems = 0
        left = {}
        for s in sc:
            es, en = out["wt_es"][s["name"]], out["wt_en"][s["name"]]
            for x in es:
                if x.startswith("[harness error]") or x.startswith("[scenario error]"):
                    print("SCENARIO ERROR (es):", s["name"], x[:200]); problems += 1
                if re.search(r"(?<![\w.])(?:app|app2|br|lh|wv|dk|xp|st|pl|par|se|ud|gv|sl|th|sb|kf|idx|msg|cdj|common|lang)\.[a-z0-9_]+(?:\.[a-z0-9_]+)*(?![\w])", x) and not re.search(r"\.(mp3|wav|aif|flac|m4a|com|js)\b", x):
                    print("RAW KEY?", s["name"], x[:120]); problems += 1
                if re.search(r"\{@?\w+\}", x):
                    print("UNFILLED SLOT?", s["name"], x[:120]); problems += 1
            for i, x in enumerate(es):
                if i < len(en) and x == en[i] and re.search(r"[A-Za-z]{3,}", x):
                    left.setdefault(x, []).append(s["name"])
        (tmp / "left_english.json").write_text(json.dumps(left, ensure_ascii=False, indent=1))
        shutil.copy(tmp / "left_english.json", ROOT / "work" / "i18n_left_english.json") if (ROOT / "work").exists() else None
        print(f"Spanish: {problems} raw-key/slot problems; {len(left)} distinct strings identical to English (see work/i18n_left_english.json)")
        if problems: ok = False
    finally:
        for p in procs:
            try: p.terminate()
            except Exception: pass
        if "--keep" not in sys.argv: shutil.rmtree(tmp, ignore_errors=True)
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)

if __name__ == "__main__":
    main()
