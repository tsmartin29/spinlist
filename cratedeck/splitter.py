"""Stem splitting backends: one interface, swappable models.

    backend = splitter.current()
    files = backend.split(path, kinds, out_dir, progress_cb, control)   # {kind: float32 stereo 44.1 kHz WAV in out_dir}

kinds: any of KINDS ("vocals", "drums", "bass", "other", "instrumental"). The stems are on the CDJ's timeline of the original
(MP3/AAC priming put back in front, as analyze.decode does), so the original's beat grid and cues fit them unchanged.

Backends (no Demucs, DrumSep or Spleeter weights):
  * "clubsplit": ClubPlugins' own ClubSplit model. The model and its code are private and NOT part of this repository; the backend
    only runs if SPINLIST_CLUBSPLIT_DIR points at a ClubSplit folder. It runs ClubSplit's own inference entry point
    (train/clubsplit_split.split_file) on the newest finished checkpoint, in a separate low-priority process with ClubSplit's Python
    (SPINLIST_CLUBSPLIT_PY). Read only: nothing in the ClubSplit folder is written. Its six elements are combined: drums = kick + percussion + hats, other = music & synths.
  * "test": a TEST SPLITTER (frequency / centre-channel filters, not a separation). Lets the whole feature be built and tested
    without a model; the UI labels it as such. Its stems add up exactly to the mix.

Every split runs ONE track at a time in a child process at low priority (nice 15), is cancellable, and pauses
(SIGSTOP) while macOS memory is low (kern.memorystatus_level), resuming when it recovers (memguard RULES.md)."""
import json
import os
import pathlib
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time

from .msgs import Msg

KINDS = ("vocals", "drums", "bass", "other", "instrumental")
LABELS = {"vocals": "Vocals", "drums": "Drums", "bass": "Bass", "other": "Melody", "instrumental": "Instrumental"}
SR = 44100
CLUBSPLIT_DIR = pathlib.Path(os.environ.get("SPINLIST_CLUBSPLIT_DIR",
                                            "~/ClubSplit")).expanduser()
CLUBSPLIT_PY = pathlib.Path(os.environ.get("SPINLIST_CLUBSPLIT_PY", "~/ClubSplit/.venv/bin/python")).expanduser()
PAUSE_BELOW, RESUME_AT = 20, 30          # % free memory (kern.memorystatus_level)


class Stopped(Exception):
    """The person cancelled the split."""


class SplitError(Exception):
    """A plain reason the split failed (shown to the person)."""


def memory_free_pct():
    try:
        return int(subprocess.run(["/usr/sbin/sysctl", "-n", "kern.memorystatus_level"], capture_output=True, text=True, timeout=5).stdout.strip())
    except Exception:
        return 100


class Control:
    """Cancel flag + memory-pause state shared between the queue and a running split."""

    def __init__(self):
        self.cancelled = False
        self.paused = False
        self.memory = memory_free_pct

    def cancel(self):
        self.cancelled = True


# ------------------------------------------------------------------ the mix, on the CDJ's timeline
def _wav_data(path):
    """(channels, rate, bits, fmt tag, data offset, data length) of a WAV."""
    with open(path, "rb") as f:
        head = f.read(12)
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            raise SplitError("not a WAV file")
        fmt = None
        while True:
            h = f.read(8)
            if len(h) < 8:
                break
            cid, size = h[:4], struct.unpack("<I", h[4:])[0]
            if cid == b"fmt ":
                raw = f.read(size)
                tag, ch, rate, _, _, bits = struct.unpack("<HHIIHH", raw[:16])
                if tag == 0xFFFE and size >= 26:
                    tag = struct.unpack("<H", raw[24:26])[0]
                if size & 1:
                    f.seek(1, 1)
            elif cid == b"data":
                return ch, rate, bits, tag, f.tell(), size
            else:
                f.seek(size + (size & 1), 1)
    raise SplitError("WAV without audio")


def write_float_wav(path, data):
    """data: float32 array (frames, 2). Plain IEEE-float WAV (tag 3)."""
    import numpy as np
    d = np.ascontiguousarray(data, dtype="<f4").tobytes()
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 36 + len(d)) + b"WAVE")
        f.write(b"fmt " + struct.pack("<IHHIIHH", 16, 3, 2, SR, SR * 8, 8, 32))
        f.write(b"data" + struct.pack("<I", len(d)))
        f.write(d)


def read_float_wav(path):
    import numpy as np
    ch, rate, bits, tag, off, n = _wav_data(path)
    if tag != 3 or bits != 32:
        raise SplitError("expected a float WAV")
    return np.memmap(path, dtype="<f4", mode="r", offset=off, shape=(n // (4 * ch), ch))


def prepare_mix(path, work):
    """Decode `path` to float stereo 44.1 kHz WAV on the CDJ's timeline (afconvert; MP3/AAC priming put back in front)."""
    from . import analyze
    raw = pathlib.Path(work) / "decoded.wav"
    r = subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", f"LEF32@{SR}", "-c", "2", str(path), str(raw)], capture_output=True, text=True)
    if r.returncode != 0 or not raw.is_file():
        raise SplitError(Msg(f"macOS couldn't read this song: {(r.stderr or r.stdout).strip()[:160]}", "splitter.err.mac_read", detail=(r.stderr or r.stdout).strip()[:160]))
    ch, rate, bits, tag, off, n = _wav_data(raw)
    lead = int(round(analyze.lead_in(path) * SR))
    out = pathlib.Path(work) / "mix.wav"
    with open(raw, "rb") as f, open(out, "wb") as o:
        size = n + lead * 8
        o.write(b"RIFF" + struct.pack("<I", 36 + size) + b"WAVE")
        o.write(b"fmt " + struct.pack("<IHHIIHH", 16, 3, 2, SR, SR * 8, 8, 32))
        o.write(b"data" + struct.pack("<I", size))
        o.write(b"\0" * (lead * 8))
        f.seek(off)
        left = n
        while left:
            b = f.read(min(left, 4 << 20))
            if not b:
                break
            o.write(b)
            left -= len(b)
    raw.unlink()
    return out


# ------------------------------------------------------------------ running a child process: progress, cancel, memory pause
HEAVYRUN = pathlib.Path("~/.config/clubplugins/memguard/heavyrun").expanduser()


def _heavyrun():
    """The heavy-job queue script, if this Mac has one and this process isn't already running inside its turn."""
    if os.environ.get("SPINLIST_HEAVYRUN", "auto") == "0" or not os.access(HEAVYRUN, os.X_OK):
        return None
    try:
        holder = int((HEAVYRUN.parent / "heavy.lock" / "pid").read_text().strip())
    except (OSError, ValueError):
        return str(HEAVYRUN)
    pid = os.getpid()
    for _ in range(40):                                     # is the lock holder one of our ancestors?
        if pid == holder:
            return None
        try:
            pid = int(subprocess.run(["/bin/ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout.strip() or 0)
        except Exception:
            break
        if pid <= 1:
            break
    return str(HEAVYRUN)


def run_child(cmd, progress, control, label):
    """Run `cmd` at low priority (nice 15). Lines 'P <done> <total>' are progress; 'E <message>' an error. Returns when it ends."""
    hr = _heavyrun()
    if hr:                                                  # this Mac's machine-wide heavy-job queue (memguard RULES.md rule 6)
        full = [hr, "SpinList: stem split"] + cmd
        progress(0, 0, Msg("Waiting for the Mac's other heavy job to finish", "splitter.waiting_heavy"))
    else:
        full = ["/usr/bin/nice", "-n", "15"] + cmd         # low priority (nice, not taskpolicy -b, which is ~10x slower)
    env = dict(os.environ, PYTHONPATH=str(pathlib.Path(__file__).resolve().parent.parent), OMP_NUM_THREADS="4", VECLIB_MAXIMUM_THREADS="4")
    proc = subprocess.Popen(full, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True, env=env)
    err, last = [], {"msg": ""}

    def read_out():
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("P "):
                try:
                    a, b = line[2:].split()[:2]
                    progress(float(a), float(b), label)
                except ValueError:
                    pass
            elif line.startswith("E "):
                last["msg"] = line[2:]

    def read_err():
        for line in proc.stderr:
            err.append(line)
            del err[:-30]
    threads = [threading.Thread(target=read_out, daemon=True), threading.Thread(target=read_err, daemon=True)]
    for t in threads:
        t.start()
    check_at = 0
    try:
        while proc.poll() is None:
            if control.cancelled:
                raise Stopped()
            now = time.time()
            if now >= check_at:
                check_at = now + 2
                free = control.memory()
                if not control.paused and free < PAUSE_BELOW:
                    os.killpg(proc.pid, signal.SIGSTOP)
                    control.paused = True
                    progress(0, 0, Msg("Paused: the Mac is low on memory. It continues by itself.", "splitter.paused_memory"))
                elif control.paused and free >= RESUME_AT:
                    os.killpg(proc.pid, signal.SIGCONT)
                    control.paused = False
            time.sleep(0.2)
    except BaseException:
        try:
            os.killpg(proc.pid, signal.SIGCONT)
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(10)
        except Exception:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                pass
        raise
    finally:
        control.paused = False
    for t in threads:
        t.join(2)
    if proc.returncode != 0:
        raise SplitError(last["msg"] or ("".join(err).strip().splitlines() or ["the splitter stopped"])[-1][:200])


def _wait_for_memory(control, progress):
    while control.memory() < RESUME_AT:
        if control.cancelled:
            raise Stopped()
        control.paused = True
        progress(0, 0, Msg("Waiting: the Mac is low on memory. It starts by itself.", "splitter.waiting_memory"))
        time.sleep(3)
    control.paused = False


# ------------------------------------------------------------------ backends
def _made_none(kind):
    # LABELS: vocals / drums / bass / other = "Melody" / instrumental
    return {"vocals": Msg("the splitter made no vocals stem", "splitter.err.made_none.vocals"),
            "drums": Msg("the splitter made no drums stem", "splitter.err.made_none.drums"),
            "bass": Msg("the splitter made no bass stem", "splitter.err.made_none.bass"),
            "other": Msg("the splitter made no melody stem", "splitter.err.made_none.other"),
            "instrumental": Msg("the splitter made no instrumental stem", "splitter.err.made_none.instrumental")}[kind]


class Backend:
    name, label, test = "", "", False

    def available(self):
        return True

    def info(self):
        return dict(name=self.name, label=self.label, test=self.test, available=self.available())

    def split(self, path, kinds, out_dir, progress=None, control=None):
        """Split `path` into `kinds`. Returns {kind: float WAV path in out_dir}."""
        progress = progress or (lambda *a: None)
        control = control or Control()
        kinds = [k for k in KINDS if k in set(kinds)]
        if not kinds:
            raise SplitError(Msg("Choose at least one stem.", "stems.err.choose_one"))
        out_dir = pathlib.Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        work = pathlib.Path(tempfile.mkdtemp(prefix="spinlist_split_"))
        try:
            _wait_for_memory(control, progress)
            progress(0, 1, Msg("Reading the song", "splitter.reading"))
            mix = prepare_mix(path, work)
            if control.cancelled:
                raise Stopped()
            self._run(mix, kinds, work, progress, control)
            out = {}
            for k in kinds:
                src = work / f"{k}.wav"
                if not src.is_file():
                    raise SplitError(_made_none(k))
                shutil.move(str(src), out_dir / f"{k}.wav")
                out[k] = str(out_dir / f"{k}.wav")
            return out
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _run(self, mix, kinds, work, progress, control):
        raise NotImplementedError


class TestBackend(Backend):
    name, label, test = "test", "Test splitter (filters, not a real separation)", True

    def _run(self, mix, kinds, work, progress, control):
        run_child([sys.executable, "-m", "cratedeck.splitter_test", str(mix), str(work), json.dumps(kinds)], progress, control, Msg("Splitting (test splitter)", "splitter.splitting_test"))


class ClubSplitBackend(Backend):
    name, test = "clubsplit", False

    @property
    def label(self):
        c = self.checkpoint()
        return f"ClubSplit (training checkpoint: {c.stem.rsplit('_', 1)[-1] if c else 'none'})"

    def checkpoint(self):
        """ClubSplit's best checkpoint (checkpoints/train_base/clubsplit_base_best.pt), else its latest safely written one
        (clubsplit_base_latest.pt). Never last.pt, which training rewrites. SPINLIST_CLUBSPLIT_CKPT overrides."""
        env = os.environ.get("SPINLIST_CLUBSPLIT_CKPT")
        if env:
            return pathlib.Path(env) if pathlib.Path(env).is_file() else None
        d = CLUBSPLIT_DIR / "checkpoints" / "train_base"
        for name in ("clubsplit_base_best.pt", "clubsplit_base_latest.pt"):
            if (d / name).is_file():
                return d / name
        return None

    def available(self):
        return CLUBSPLIT_PY.is_file() and (CLUBSPLIT_DIR / "train" / "clubsplit_split.py").is_file() and self.checkpoint() is not None

    def _run(self, mix, kinds, work, progress, control):
        if not self.available():
            raise SplitError(Msg("ClubSplit isn't available on this Mac (model or its Python not found).", "splitter.err.unavailable"))
        helper = pathlib.Path(__file__).with_name("clubsplit_helper.py")
        run_child([str(CLUBSPLIT_PY), "-I", str(helper), str(self.checkpoint()), str(CLUBSPLIT_DIR / "train"), str(mix), str(work), json.dumps(kinds),
                   os.environ.get("SPINLIST_CLUBSPLIT_DEVICE", "cpu")], progress, control, Msg("Splitting (ClubSplit)", "splitter.splitting"))


BACKENDS = {"clubsplit": ClubSplitBackend(), "test": TestBackend()}


def current():
    """SPINLIST_STEMS_BACKEND (clubsplit | test) if set, else ClubSplit when it is available here, else the test splitter."""
    want = os.environ.get("SPINLIST_STEMS_BACKEND", "")
    if want in BACKENDS:
        return BACKENDS[want]
    return BACKENDS["clubsplit"] if BACKENDS["clubsplit"].available() else BACKENDS["test"]


def split(path, stems, out_dir, progress_cb=None, control=None):
    """The interface the rest of SpinList uses."""
    return current().split(path, stems, out_dir, progress_cb, control)
