# SpinList User Manual

**Version 1.0 (pilot) · macOS 12 or later · Apple Silicon and Intel**

SpinList prepares DJ USB drives without rekordbox. Bring in your music (or your existing rekordbox library), organise playlists, analyse tempo, key, beat grid and energy, and export a stick that Pioneer DJ / AlphaTheta players read: `export.pdb` for all CDJs and the newer OneLibrary database for CDJ-3000X, OPUS-QUAD, XDJ-AZ and OMNIS-DUO, with analysis files and artwork. It checks the drive before and after exporting, and every export can be undone.

[TOC]

## Install

1. Pick the right download: Apple menu > **About This Mac**. "Chip: Apple M..." → the **arm64** DMG; "Processor: Intel..." → the **intel** DMG.
2. Open the `.dmg` and drag **SpinList** into **Applications**. (If the DMG was damaged in transfer, use the `.zip` instead.)
3. The pilot isn't notarised by Apple yet, so macOS refuses the first time. Once only:
   - **macOS 15 or later:** after the warning, open **System Settings > Privacy & Security**, find "SpinList was blocked", click **Open Anyway** and confirm.
   - **macOS 14 or earlier:** right-click SpinList > **Open** > **Open**.
4. If macOS asks to let SpinList access removable volumes or a folder, choose **Allow**.

### Free and open source

SpinList is free and open source (GPL-3.0). There is no key, no account and no export limit.

## Bringing in your music

On first launch SpinList offers two ways in (later: sidebar > Tools):

- **Import from Rekordbox** reads a *copy* of your rekordbox library: tracks, cues, playlists and waveforms. rekordbox itself is never changed.
- **Add music folder** scans a folder and adds what it finds.

Audio files are never modified or deleted by importing or analysing.

## The library

![The library](img/library.jpg)

- **Search** at the top (<kbd>/</kbd> jumps there) and filter chips.
- **Sidebar**: All tracks, Recently added, Needs analysis, Needs energy rating, Duplicates, Purchases, Missing files, then your playlists, smart playlists and tools. Counts show what needs attention.
- **Grid**: sort by any column, multi-select, drag tracks to playlists or drag to reorder inside a playlist. Edit ratings, colours, tags and metadata inline.
- **Dock** (bottom): the selected track's waveform and hot cues. <kbd>Space</kbd> previews, <kbd>1</kbd>–<kbd>8</kbd> set or jump to hot cues; click the waveform to seek.
- **Song browser** (<kbd>B</kbd>): a second list beside or above the main view, for dragging songs into the open playlist. It can hide tracks already in the playlist, or show only tracks that fit the key of a match track.

### Analysis

**Analyze now** finds BPM and beat grid, key, waveform and energy for tracks that need it (several at once, in the background). Tracks imported from rekordbox keep rekordbox's own analysis. Analysis is automatic, so check key and BPM by ear on the tracks you rely on, and correct them in the grid if needed. **Rate energy** fills in energy ratings (1-10) in bulk.

**After updating to 1.0.3:** SpinList re-analyses, in the background, the tracks it analysed itself with an earlier version. They get the improved beat grid (beats on time, the "1" in the right place), new automatic cues, and the waveforms CDJs show in their 3-Band display mode. On MP3 and AAC (M4A) files the grids, cues and waveforms also move onto the same timing as rekordbox and the CDJs: before, they sat about 25 ms (MP3) and 48 ms (AAC) early, because macOS skips the silent start these formats begin with and players don't. Hot cues you set yourself in SpinList's player on MP3 and AAC tracks move later by the same amount, once, so they land where you heard them; the message says how many, and its **Undo cue move** button puts them all back exactly. Tracks imported from rekordbox are never touched, and neither are cues you set or changed yourself, or rekordbox's cues. A small progress line shows at the bottom right while it works; you can keep working, and if you quit, it carries on next time. Tracks on a drive that isn't connected are updated when it is. When it's done, a message says how many tracks were improved. **USB sticks you exported before keep the old grids until you export to them again.**

## Playlists, smart playlists and sets

- **New playlist**, rename, and drag to add or reorder.
- **New smart playlist** with rules on any field: for example "key is compatible with 8A", a BPM range, tags or date added. **Edit smart rules...** changes them. Smart playlists export as normal playlists.
- **Mixes well with**: select a track to see what fits after it, by key, BPM and energy, with a short reason ("Great fit", "Workable").
- **Auto-sequence** reorders a playlist for smooth key, BPM and energy transitions. The **Energy curve** shows the flow.
- **New set**: build a set track by track from suggestions, then save it to playlists.

![A playlist with its energy curve](img/playlist.jpg)

## Sending to USB

![The export dialog](img/usb.jpg)

1. Plug in a USB drive (exFAT or FAT32). **Do your first export to a spare stick**, not the one you play from.
2. Click **Send to USB** (top right).
3. **Choose the drive**, then **pick playlists** (Select all / None).
4. **How:**
   - **Copy audio to stick (standard)**: copies the music onto the drive.
   - **Use files already on the stick**: for drives that already hold your music; SpinList references those files instead of copying them again.
   - **Remove macOS "._" junk files** (recommended).
   - **Deep verify**: reads every file back after export; slower, but catches flaky drives.
5. Press **Check first** to run USB Doctor (below), then **Export**.
   - **Playlists that would disappear from the stick.** Send to USB rewrites the stick's whole playlist list from what you ticked. If the stick already has playlists you didn't tick, the check names them with a ⚠ warning ("... aren't ticked, so the player won't list them after this export"), and **Export** asks again, listing them, before anything is written.
   - **To keep them:** tick them in the list and press **Check first** again.
   - **To add without removing anything:** cancel, and instead drag songs or playlists onto the drive in the sidebar. That only adds; everything already on the drive stays.
   - If you go ahead anyway, their audio files stay on the stick, and **Undo** in the export dialog brings the old playlist list back.
6. Eject with **Eject safely**, then plug the drive into your player.

Exports are incremental: only what changed is copied. The drive's previous database is backed up automatically, and **Undo** in the export dialog restores it instantly if anything looks wrong.

### USB Doctor

**Check first** looks for missing or zero-byte files, an unsupported file system, free space, paths that are too long, illegal characters, unanalysed tracks, macOS junk files and duplicates, before anything is written. After export it verifies what it wrote ("Every file read back OK" when Deep verify is on).

### Export all new tracks

From **Library health**: reads what's already on the stick (stick-only tracks are adopted, nothing is orphaned), keeps those exactly as they are, analyses what's new, ranks energy across your whole library and **recommends playlists** by energy tier (Warm-up 1-3, Groove 4-5, Build 6-7, Peak 8-10) × tempo window × key range, each ordered for smooth mixing. Check or rename them, then click Export.

## Library health and tools

![Library health](img/health.jpg)

**Library health** shows what needs attention, with one-click fixes that are safe by design (a snapshot is taken first, and audio files are never deleted):

| Fix | What it does |
|---|---|
| **Delete empty files** | Finds 0-byte audio files and moves them to the Trash (never a permanent delete), removing them from SpinList |
| **Merge duplicates...** | Strict matching (same artist, full title including version, length within 2 s). Keeps the best copy (analysed, has cues, in playlists, lossless, on your drive) and moves playlists, cues and ratings onto it |
| **Relink missing files** | Finds files that moved and points SpinList at them |
| **Export all new tracks** | See above |

Every merge, cleanup and relink is verified and logged in the history.

**Purchases** (sidebar): paste a list of tracks you bought (Artist - Title (Mix)) and SpinList shows which ones aren't in your library yet, which you have, and which are a different mix.

## Deleting tracks

Select tracks and press <kbd>Delete</kbd> (or the toolbar's **Delete...**, or right-click > Delete from library...). Choose each time:

- **Remove from SpinList only** (default): the audio files stay where they are.
- **Also move the audio files to the Trash**: recoverable from the Trash; never a permanent delete.

Either way the tracks leave your playlists (the order stays intact) and their cues and tags go. A full snapshot is taken first, and the notice that appears has **Undo**, which puts everything back, including files from the Trash. The last 20 deletions can be undone.

## Help, privacy and support

- **Help & support > Compatibility report...**: fill in your player model, firmware and drive format, tick what worked, and press **Copy report** to paste into a message.
- **Help & support > Copy diagnostics**: versions and drive types only, no track titles or file names.
- **Check for updates** looks for a newer version. SpinList also checks by itself once a day when you're online (you can switch this off in its settings); the check sends nothing about you or your library.
- Everything stays on your Mac. SpinList doesn't upload your music, library or usage anywhere. Crash reports are stored locally and never sent automatically.

| What | Where |
|---|---|
| Library, snapshots and history | `~/Library/Application Support/BoothProof` |
| App | `/Applications/SpinList.app` |

**What to check on your player the first time:** playlists browse and tracks load; waveform and beat grid show; hot cues appear on the pads; artwork shows; key and BPM columns are filled; sync and quantize behave normally; no "file not found" or database errors. Memory cues, loops and tracks that SpinList analysed itself (not imported from rekordbox) are the least-verified areas in this pilot: please report how they behave.

*rekordbox, CDJ, XDJ, OPUS-QUAD and OMNIS-DUO are trademarks of AlphaTheta Corporation. SpinList is not affiliated with or endorsed by AlphaTheta.*
