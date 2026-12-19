"""TEST SPLITTER (child process of splitter.TestBackend): frequency / centre-channel filters, NOT a real separation.

It exists so stem splitting can be built and tested before ClubSplit is ready; the UI labels its stems as test stems.
Short-time Fourier masks (periodic Hann, 50 % overlap, so the frames add back to the input exactly) that sum to one, so the
stems add up to the mix:  bass = below ~180 Hz;  drums = above ~5 kHz;  vocals = 250 Hz - 4 kHz weighted by how centred
(mid vs side) each bin is;  other = the rest;  instrumental = mix - vocals.

usage: python -m cratedeck.splitter_test <mix float wav> <out folder> '<json kinds>'"""
import json
import sys

import numpy as np

from cratedeck.splitter import SR, read_float_wav, write_float_wav

N, HOP = 4096, 2048


def masks(L, R, f):
    bass = np.clip((220 - f) / 70, 0, 1)                         # 1 below 150 Hz, 0 above 220 Hz
    drums = np.clip((f - 4500) / 1500, 0, 1)                     # 0 below 4.5 kHz, 1 above 6 kHz
    band = np.clip((f - 200) / 100, 0, 1) * np.clip((4500 - f) / 1000, 0, 1) * (1 - bass) * (1 - drums)
    M, S = np.abs(L + R), np.abs(L - R)
    centre = (M / (M + S + 1e-9)) ** 2
    vocals = band * centre
    return dict(bass=bass, drums=drums, vocals=vocals, other=1 - bass - drums - vocals)


def main(mix, out, kinds):
    x = read_float_wav(mix)
    n = len(x)
    win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N) / N)).astype(np.float32)   # periodic Hann: frames at HOP add to 1
    f = np.fft.rfftfreq(N, 1 / SR)
    base = [k for k in ("vocals", "drums", "bass", "other") if k in kinds or (k == "vocals" and "instrumental" in kinds)]
    acc = {k: np.zeros((n + 2 * N, 2), np.float32) for k in base}
    pad = np.zeros((n + 2 * N, 2), np.float32)
    pad[N:N + n] = x
    frames = (n + N) // HOP + 1
    for i in range(frames):
        s = i * HOP
        seg = pad[s:s + N]
        if len(seg) < N:
            break
        Lf, Rf = np.fft.rfft(seg[:, 0] * win), np.fft.rfft(seg[:, 1] * win)
        m = masks(Lf, Rf, f)
        for k in base:
            acc[k][s:s + N, 0] += np.fft.irfft(Lf * m[k], N).astype(np.float32)
            acc[k][s:s + N, 1] += np.fft.irfft(Rf * m[k], N).astype(np.float32)
        if i % 200 == 0:
            print(f"P {i} {frames}", flush=True)
    for k in kinds:
        y = (np.asarray(x, np.float32) - acc["vocals"][N:N + n]) if k == "instrumental" else acc[k][N:N + n]
        write_float_wav(f"{out}/{k}.wav", y)
    print(f"P {frames} {frames}", flush=True)


if __name__ == "__main__":
    try:
        main(sys.argv[1], sys.argv[2], json.loads(sys.argv[3]))
    except Exception as e:
        print(f"E test splitter: {e}", flush=True)
        raise
