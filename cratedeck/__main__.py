import os
# One BLAS thread (set before numpy loads). With OpenBLAS's own worker threads, a fork (afconvert, diskutil) on one thread while
# the key detector multiplies matrices on another deadlocks the engine for good (10 Oct 2026: an export stuck on
# "Analyzing new tracks"). One thread is also faster for the key detector here (2.2 s vs 3.9 s a song).
for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
import sys
from .server import main
main(int(sys.argv[1]) if len(sys.argv) > 1 else 8765, open_browser=not os.environ.get("CRATEDECK_NO_BROWSER"))
