"""Child process: split one song with ClubSplit's own inference entry point (<ClubSplit folder>/train/clubsplit_split.split_file),
then combine its six elements into the stems SpinList asked for. Runs with ClubSplit's Python (torch, soundfile); reads the
checkpoint and code only, never writes into the ClubSplit folder. Progress lines 'P <done> <total>' (one per network segment).

usage: clubsplit_helper.py <checkpoint.pt> <ClubSplit train folder> <mix 44.1 kHz WAV> <out folder> '<json kinds>' [cpu|mps]"""
import json
import os
import sys
import tempfile


def main(ckpt, train_dir, mix, out, kinds, device):
    sys.path.insert(0, train_dir)
    import numpy as np
    import soundfile as sf
    import torch
    torch.set_num_threads(4)                     # memguard RULES.md: threads <= 4
    import clubsplit_split as cs
    from clubsplit_model import ELEMENTS

    info = sf.info(mix)
    total = info.frames
    real_read = cs.sf.read

    def read(path, start=0, frames=-1, **kw):    # each network segment is one read: report it as progress
        print(f"P {min(start, total)} {total}", flush=True)
        return real_read(path, start=start, frames=frames, **kw)
    cs.sf.read = read
    tmp = tempfile.mkdtemp(prefix="clubsplit_out_")
    cs.split_file(ckpt, mix, tmp, device)
    el = {e: sf.read(os.path.join(tmp, f"{e}.flac"), dtype="float32", always_2d=True)[0] for e in ELEMENTS}
    groups = dict(vocals=["vocals"], drums=["kick", "perc", "hats"], bass=["bass"], other=["music"],
                  instrumental=[e for e in ELEMENTS if e != "vocals"])
    for k in kinds:
        y = sum(el[e] for e in groups[k])
        sf.write(os.path.join(out, f"{k}.wav"), y.astype(np.float32), info.samplerate, subtype="FLOAT")
    for e in ELEMENTS:
        os.remove(os.path.join(tmp, f"{e}.flac"))
    os.rmdir(tmp)
    print(f"P {total} {total}", flush=True)


if __name__ == "__main__":
    a = sys.argv[1:]
    try:
        main(a[0], a[1], a[2], a[3], json.loads(a[4]), a[5] if len(a) > 5 else "cpu")
    except Exception as e:
        print(f"E ClubSplit: {type(e).__name__}: {e}", flush=True)
        raise
