# SpinList

SpinList is a free DJ library manager for the Mac. It takes your music and playlists in and gives you a USB stick that Pioneer CDJs and XDJs read like a rekordbox export, without rekordbox.

At my first gig on CDJs, my USB stick didn't work because it was formatted exFAT and the players needed FAT32. I played off someone else's stick.

Later, after I paid for a premium rekordbox subscription, almost half my library was lost to file-path errors. I spent more than 48 hours trying to restore it before a gig.

So I built SpinList. It is free, and the source is here under the GPL-3.0 licence.

Built while running ClubPlugins.

## What it does

- It imports your library from rekordbox (from a copy of its database; rekordbox itself is never changed), from Serato, or from any folder of music.
- It analyses every track for tempo, beat grid, key, energy and the CDJ waveforms, including the 3-band waveforms on newer players.
- It writes a CDJ-ready stick: `export.pdb` for every CDJ, `exportLibrary.db` (OneLibrary) for the CDJ-3000X, Opus Quad, XDJ-AZ and Omnis-Duo, plus the analysis files and artwork. Exports are incremental, so only what changed is copied.
- It checks a stick before and after export: missing or empty files, the drive format, free space, over-long paths, unanalysed tracks and macOS junk files.
- It has smart playlists, harmonic and tempo matching, auto-sequencing of a playlist, a duplicate finder and file relinking.
- The interface is in English, Spanish, Dutch and Italian.

Everything runs on your own Mac. The only network request SpinList makes on its own is a daily check of a signed update file, and you can turn it off.

## Install from source

You need a Mac with macOS 12 or later and Python 3.11.

```bash
git clone https://github.com/tsmartin29/spinlist.git
cd spinlist
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m cratedeck
```

SpinList opens in your browser at http://127.0.0.1:8765 and only listens on your own machine. You can also double-click `SpinList.command`, which sets up the Python environment the first time and then starts the app.

To build the Mac app and a disk image, run `ARCH=arm64 app_build/build_release.sh` (or `ARCH=x86_64` for Intel Macs). The script needs [uv](https://github.com/astral-sh/uv) and Xcode's command-line tools. Without a Developer ID it signs the app ad hoc, so it runs on the Mac that built it.

## Running the tests

The tests are plain Python scripts in `tests/`. Each one runs on its own in a throwaway library and never touches your real one:

```bash
.venv/bin/python tests/removal_test.py
```

## Things that are not in this repository

- **The trained key-detection network.** I trained it on the GiantSteps key clips, which are Beatport previews, and that audio carries no licence that lets me redistribute a model trained on it under the GPL. Without the weights file, SpinList uses its key-profile method instead. If you train weights on data you are allowed to use, put them at `cratedeck/resources/keynet_weights.npz` and the network turns back on.
- **The ClubSplit stem-separation model.** Stem splitting is switched off by default and needs the separate, private ClubSplit model to do real separation.

## Rekordbox template files

`cratedeck/resources/exportExt.pdb` and the four `*SETTING.DAT` files in the same folder are small template files that rekordbox itself wrote. SpinList copies them onto every stick because CDJs expect them there. They hold player settings and default My Tag lists, not music or personal data. They are included only so SpinList can work with Pioneer players. I did not write them, so the GPL licence on my code does not extend to them.

## Updates

The official builds check `https://clubplugins.com/spinlist/update.json`, a manifest signed with my update key. The app only accepts a manifest whose signature matches the public key in `cratedeck/resources/update_pub.txt`, and it checks every download against the SHA-256 in that signed manifest. If you ship your own builds, put your own public key and manifest address in `cratedeck/resources/update_config.json`, or remove `manifest_url` to turn update checks off. `tools/publish_update.py` makes a signing key and signs a manifest.

## Third-party software

SpinList uses numpy, Pillow, pyrekordbox, tinytag, sqlcipher3, psutil and their dependencies, the Beat This! beat-tracking model from JKU Linz (MIT), and Signalsmith Stretch (MIT). The full list and every licence text are in `THIRD_PARTY_NOTICES.txt` and `LICENSES/`.

Pioneer DJ, AlphaTheta, rekordbox, CDJ, XDJ, Serato and Engine DJ are trademarks of their owners. SpinList is an independent project and is not affiliated with or endorsed by any of them. The names appear only to describe compatibility.

## Licence

Copyright (c) 2026 Tommy Martin. SpinList is free software under the GNU General Public License, version 3 or later. See `LICENSE`.
