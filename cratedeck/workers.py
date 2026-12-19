"""How many worker processes SpinList may start, decided in ONE place (1.1.1).

Why: an analysis worker holds 1.5 to 4 GB (more on a long mix), and every pool used to be sized from
the number of CPU cores alone. On a 12-core Mac that was up to 11 workers, around 16 GB, on laptops that often have 8 or 16 GB and
rekordbox or Ableton Live open next to SpinList.

pool_size(kind, tasks, background) returns the smallest of
  * the cores that can be spared (all but one),
  * a hard cap: 4 workers for something the person started and is waiting for, 2 for the automatic background re-analysis,
  * how many workers fit in the memory that is free right now, minus a reserve for the Mac and the other apps,
  * the number of jobs there are to do;
and never less than 1. While a DJ program or a music program is open, background work gets 1 worker.

The SPINLIST_WORKERS environment variable (a number) overrides the answer, for tests and for support.
"""
import os
import re
import subprocess
import sys
import time

# Peak memory of one worker process, in GB. Measured on 19 Oct 2026 with `footprint` on 20 demo tracks (17 of 5 to 6 minutes, 3 of
# about 9.5 minutes), 4 workers each: analysis workers peaked at 2.5 to 3.2 GB, re-analysis workers at 2.4 to 4.0 GB, grid check
# workers at up to 3.2 GB, auto-cue workers at 0.6 GB. A worker that only sees 5-minute tracks stays near 1.5 GB. With the stereo decode in the
# working tree on the same day a worker reached 5.4 to 5.6 GB on the 9.5-minute tracks. Rounded to what the longest tracks need.
PER_WORKER_GB = {
    "analyze": 4.0,        # decode + beat grid + key + waveforms
    "reanalysis": 4.0,     # the same analysis, run in the background
    "gridcheck": 3.5,      # decodes the track again to compare the grid with the audio
    "autocue": 0.8,        # reads the stored analysis only
    "energy": 1.5,         # loudness / drum / brightness features of the first 4 minutes (not measured separately)
}
DEFAULT_PER_WORKER_GB = 4.0
MIN_FREE_GB = 1.5            # below this the background re-analysis pauses (it resumes by itself)
RESERVE_GB = 2.0            # always left for macOS and the person's other programs
MAX_TASKS_PER_WORKER = 4      # a worker process is replaced after this many tracks: one worker alone climbed from 1.5 GB to 5.6 GB over 20 tracks
FOREGROUND_CAP = 4
BACKGROUND_CAP = 2
BUSY_APP_CAP = 1            # background work while a DJ or music program is open

# Programs that need the memory and the processor to stay smooth: the process names `ps` shows (lower case).
_BUSY_EXACT = {"live", "djay pro", "djay", "traktor", "reaper", "bitwig studio", "fl studio", "studio one", "cubase", "pro tools", "mixxx",
               "virtualdj", "virtual dj", "serato dj pro", "serato dj lite", "rekordbox", "logic pro", "logic pro x", "garageband", "maschine 3", "maschine 2"}
_BUSY_PART = ("rekordbox", "serato dj", "traktor", "ableton", "virtualdj", "djay", "logic pro")

_cache = {}


def cores():
    return max(1, (os.cpu_count() or 2))


def _override():
    v = os.environ.get("SPINLIST_WORKERS", "").strip()
    return max(1, int(v)) if v.isdigit() else None


def available_gb():
    """Memory a new process could use right now without pushing the Mac into swap: free + inactive + speculative + purgeable pages
    (macOS) or the kernel's own figure. If nothing can be read, 4 GB: low enough to keep the pools small."""
    now = time.time()
    hit = _cache.get("ram")
    if hit and now - hit[0] < 3:
        return hit[1]
    gb = None
    try:
        import psutil
        gb = psutil.virtual_memory().available / 2 ** 30
    except Exception:
        pass
    if gb is None and sys.platform == "darwin":
        try:
            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=3).stdout
            page = int(re.search(r"page size of (\d+) bytes", out).group(1))
            pages = 0
            for name in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"):
                m = re.search(rf"^{name}:\s+(\d+)", out, re.M)
                pages += int(m.group(1)) if m else 0
            gb = pages * page / 2 ** 30
        except Exception:
            gb = None
    if gb is None:
        try:
            gb = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_AVPHYS_PAGES") / 2 ** 30
        except (ValueError, OSError, AttributeError):
            gb = 4.0
    _cache["ram"] = (now, gb)
    return gb


def is_busy_app(name):
    """True for the process name of a DJ or music program."""
    low = name.strip().lower()
    return low in _BUSY_EXACT or any(p in low for p in _BUSY_PART)


def busy_apps():
    """Names of the DJ or music programs that are open right now (empty list when none, or when the list of processes can't be read)."""
    now = time.time()
    hit = _cache.get("apps")
    if hit and now - hit[0] < 5:
        return hit[1]
    found = []
    try:
        out = subprocess.run(["ps", "-axco", "comm"], capture_output=True, text=True, timeout=3).stdout
        found = [name for name in {ln.strip() for ln in out.splitlines()[1:]} if is_busy_app(name)]
    except Exception:
        found = []
    found = sorted(found)
    _cache["apps"] = (now, found)
    return found


def memory_tight():
    """True when the Mac is already short of memory (under MIN_FREE_GB could be used without swapping): background work waits."""
    return available_gb() < MIN_FREE_GB


def pool_size(kind="analyze", tasks=None, background=False):
    """How many worker processes to start for `kind` of job. tasks: how many jobs there are (None = unknown). background: automatic
    work nobody is waiting for. Always at least 1."""
    n = _override()
    if n is None:
        per = PER_WORKER_GB.get(kind, DEFAULT_PER_WORKER_GB)
        by_cpu = cores() - 1
        by_ram = int(max(0.0, available_gb() - RESERVE_GB) // per)
        cap = BACKGROUND_CAP if background else FOREGROUND_CAP
        if background and busy_apps():
            cap = BUSY_APP_CAP
        n = min(by_cpu, by_ram, cap)
    if tasks is not None:
        n = min(n, max(1, int(tasks)))
    return max(1, int(n))
