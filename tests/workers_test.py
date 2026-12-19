"""workers.pool_size (1.1.1): never more workers than the cores, the memory free right now and the hard caps allow (4 when the person is waiting,
2 for the background re-analysis, 1 while a DJ or music program is open), never fewer than 1; every pool in the engine asks it.
Run: .venv/bin/python tests/workers_test.py"""
import os, pathlib, re, sys, tempfile
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
os.environ["CRATEDECK_HOME"] = tempfile.mkdtemp(prefix="sl_workers_")
os.environ.pop("SPINLIST_WORKERS", None)
ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)

from cratedeck import workers as W


def setup(cpus, avail_gb, apps=()):
    os.cpu_count = lambda: cpus
    W.available_gb = lambda: avail_gb
    W.busy_apps = lambda: list(apps)


def main():
    real_cpu, real_avail, real_apps = os.cpu_count, W.available_gb, W.busy_apps
    try:
        # the Mac that ran out of memory on 19 Oct: 12 cores, 24 GB, plenty free
        setup(12, 20.0)
        check("12 cores, plenty of memory: 4 workers when the person is waiting", W.pool_size("analyze") == 4, W.pool_size("analyze"))
        check("... and 2 for the background re-analysis", W.pool_size("reanalysis", background=True) == 2)
        check("the cap holds on a 64-core machine with 200 GB", (setup(64, 200.0), W.pool_size("analyze"))[1] == 4)
        check("the background cap holds on a 64-core machine with 200 GB", W.pool_size("reanalysis", background=True) == 2)
        # laptops
        setup(8, 3.0)
        check("8 GB laptop with 3 GB free: 1 worker", W.pool_size("analyze") == 1, W.pool_size("analyze"))
        setup(8, 10.0)
        check("10 GB free: 2 workers (8 GB / 4 GB)", W.pool_size("analyze") == 2, W.pool_size("analyze"))
        setup(10, 14.5)
        check("14.5 GB free: 3 workers (12.5 GB / 4 GB)", W.pool_size("analyze") == 3, W.pool_size("analyze"))
        setup(10, 6.0)
        check("6 GB free: 1 worker; the same 6 GB gives the background pass 1", W.pool_size("analyze") == 1 and W.pool_size("reanalysis", background=True) == 1)
        setup(8, 0.2)
        check("nearly no memory free: still 1 worker, never 0", W.pool_size("analyze") == 1 and W.pool_size("reanalysis", background=True) == 1)
        setup(2, 16.0)
        check("2 cores: 1 worker", W.pool_size("analyze") == 1)
        setup(1, 16.0)
        check("1 core: 1 worker", W.pool_size("analyze") == 1)
        # small jobs
        setup(12, 20.0)
        check("2 tracks: 2 workers", W.pool_size("analyze", 2) == 2)
        check("1 track: 1 worker", W.pool_size("analyze", 1) == 1)
        check("0 tracks: still a valid number", W.pool_size("analyze", 0) == 1)
        # DJ or music program open
        setup(12, 20.0, ["rekordbox"])
        check("rekordbox open: the background pass gets 1 worker", W.pool_size("reanalysis", background=True) == 1)
        check("... but something the person started still gets 4", W.pool_size("analyze") == 4)
        setup(12, 20.0, ["Live"])
        check("Ableton Live open: the background pass gets 1 worker", W.pool_size("reanalysis", background=True) == 1)
        # lighter kinds fit more per GB
        setup(12, 6.0)
        check("auto cues (light) fit 4 workers in 6 GB free; analysis fits 1", W.pool_size("autocue") == 4 and W.pool_size("analyze") == 1,
              (W.pool_size("autocue"), W.pool_size("analyze")))
        # sweep: never outside [1, cap], never above cores - 1 once there are 2+ cores
        bad = []
        for cpus in (1, 2, 3, 4, 6, 8, 10, 12, 14, 16, 24, 64):
            for gb in (0, .5, 1, 2, 3, 4, 6, 8, 12, 16, 32, 128):
                for kind in W.PER_WORKER_GB:
                    for bg in (False, True):
                        setup(cpus, gb)
                        n = W.pool_size(kind, None, bg)
                        cap = W.BACKGROUND_CAP if bg else W.FOREGROUND_CAP
                        if not (1 <= n <= cap and n <= max(1, cpus - 1) and (n == 1 or n * W.PER_WORKER_GB[kind] <= gb - W.RESERVE_GB + 1e-9)):
                            bad.append((cpus, gb, kind, bg, n))
        check("sweep of cores x memory x kind x foreground/background stays inside the limits", not bad, bad[:5])
        # override
        os.environ["SPINLIST_WORKERS"] = "3"; setup(12, 20.0)
        check("SPINLIST_WORKERS=3 sets the size (still no more than the jobs there are)", W.pool_size("analyze") == 3 and W.pool_size("analyze", 2) == 2)
        os.environ["SPINLIST_WORKERS"] = "junk"
        check("a junk SPINLIST_WORKERS is ignored", W.pool_size("analyze") == 4)
        os.environ.pop("SPINLIST_WORKERS")
        # memory_tight
        setup(12, 1.2); check("under 1.5 GB free: memory is tight", W.memory_tight())
        setup(12, 3.0); check("3 GB free: memory is not tight", not W.memory_tight())
        # the process list
        check("DJ and music programs are recognised", all(W.is_busy_app(n) for n in ("rekordbox", "Live", "Serato DJ Pro", "djay Pro", "Traktor Pro 3", "Logic Pro X", "VirtualDJ", "Ableton Live 12 Suite")))
        check("ordinary programs are not", not any(W.is_busy_app(n) for n in ("Safari", "Finder", "python3", "SpinList", "Mail", "Chrome", "livekit", "delivery")))
        os.cpu_count, W.available_gb, W.busy_apps = real_cpu, real_avail, real_apps
        check("the real memory figure is a sensible number on this Mac", 0.2 < W.available_gb() < 4096, W.available_gb())
        check("the real process list can be read", isinstance(W.busy_apps(), list))
        # the background re-analysis asks for the polite number, once per batch, and never more than half the cores
        from cratedeck import reanalysis
        setup(12, 20.0); check("re-analysis default: 2 workers on a roomy 12-core Mac", reanalysis.default_workers() == 2)
        setup(12, 20.0, ["rekordbox"]); check("re-analysis default: 1 while rekordbox is open", reanalysis.default_workers() == 1)
        setup(3, 20.0); check("re-analysis default: at most half the cores (3 cores -> 1)", reanalysis.default_workers() == 1)
    finally:
        os.cpu_count, W.available_gb, W.busy_apps = real_cpu, real_avail, real_apps
    # every pool in the engine asks workers.pool_size (or is a single worker): no more cpu_count() - 1 sizing
    src = sorted(p for p in (HERE.parent / "cratedeck").rglob("*.py"))
    offenders = []
    for p in src:
        for no, line in enumerate(p.read_text().splitlines(), 1):
            if "Pool(" in line and not line.strip().startswith("#") and "ThreadPool" not in line:
                if not ("pool_size" in line or re.search(r"Pool\(1[,)]", line) or "Pool(workers," in line):
                    offenders.append(f"{p.name}:{no}: {line.strip()[:90]}")
            if re.search(r"cpu_count\(\)[^\n]*-\s*1", line) and "workers.py" not in p.name:
                offenders.append(f"{p.name}:{no}: {line.strip()[:90]}")
    check("no pool is sized from the core count alone", not offenders, offenders)
    print(f"\n{ok} checks passed, {fail} failed."); sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
