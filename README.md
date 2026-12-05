<div align="center">

<img src="assets/mosaik-256.png" width="160" alt="Mosaïk logo">

# Mosaïk 8

**Find, recover and permanently erase. Free, open source, no subscription.**

Windows (.exe) and Linux · [🇫🇷 Français](README.fr.md)

[![MIT License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-8.0.0-26EFC5.svg)](CHANGELOG.md)
[![CI](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml/badge.svg)](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml)

### [⬇ Windows (.exe)](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik.exe) · [🐧 Linux (.tar.gz)](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik-linux.tar.gz) · [🌐 Online version](https://asblpixels.github.io/Mosaik/)

<img src="docs/v7-analyse.png" width="900" alt="Mosaïk: disk map and recovered files">

</div>

## In one sentence

Mosaïk recovers photos, documents, music and videos lost from a disk, USB stick or memory card, **even when files are fragmented**, and permanently erases a drive with a certificate. The analysed disk is **never written to**.

## One window, every tool

<img src="docs/v7-accueil.png" width="900" alt="Home: every tool, 3-step workflow">

**Home in 3 steps**: pick the tool (all visible, grouped by purpose), pick the disk, start. The "Tâche en cours" page shows the disk map, the log and the recovered files, with previews for photos, audio, video and PDF. The interface is in French.

<img src="docs/v7-reglages.png" width="900" alt="Advanced mode: all settings on one page">

**Advanced mode** (left menu): every setting on one page, in collapsible groups (method, file types, hardware errors, RAID, hex view). S.M.A.R.T. health and read-only mode stay on top.

## What Mosaïk does, exactly

| Need | What Mosaïk does |
|---|---|
| **Deleted files** | Built-in engine: NTFS, FAT12/16/32, exFAT, XFS, Btrfs, F2FS, JFS, HFS, HFS+, MFS, UDF, ISO 9660, iPod. ext2/3/4 and APFS through The Sleuth Kit, **bundled in the exe**. 30+ file systems recognised (ReFS, ZFS, LVM, LUKS…). |
| **Phones and tablets** | Read-only copy of the files an Android or iPhone/iPad exposes (not raw memory or deleted files). |
| **Formatted disk or lost partition** | Signature search for 40+ formats (RAW photos, Office, Outlook mail, 7-Zip/RAR…). **Re-assembles** fragmented PNG, JPEG, Office/ZIP and GZIP and checks the result (CRC). Also finds the **NTFS MFT** without a boot sector. |
| **Clicking or slow drive** | "Image first": healthy areas, then damaged ones, exact resume after a power cut, `.img` or `.img.gz`, SHA-256/MD5 hashes, sector map (ddrescue format). Settings: reverse reading, retries, block size, time limit. |
| **Partitions** | MBR/GPT analysis, lost partition search, repairs always on a copy, never on the disk. |
| **Health** | S.M.A.R.T. explained in plain words, with a verdict and advice. |
| **RAID and NAS** | Virtual RAID 0, 1, 5, JBOD rebuild (Synology, QNAP, mdadm), even with a missing member. |
| **Encrypted disks** | BitLocker, LUKS, VeraCrypt unlock with the known key, read-only. |
| **Clone, split, format** | Disk-to-disk copy, verified (SHA-256) image split and rejoin, formatting, each behind a typed confirmation. |
| **Certified erase** | NVMe Sanitize or full overwrite (NIST SP 800-88), sample verification, **PDF certificate with the workshop's name and logo**. System drive refused. |
| **Organise and search** | Sort by real type, duplicates skipped, search index, network sources (SMB, NFS, SFTP). |
| **Monitoring and reports** | CPU, RAM, temperatures with automatic pause; hex view; client report to print or save as PDF; CSV report with hashes. |

## Install

- **Windows 10/11**: download `Mosaik.exe`, double-click, accept the administrator prompt. Nothing else to install.
- **Linux**: `curl -fsSL https://raw.githubusercontent.com/asblPixels/Mosaik/main/scripts/install-linux.sh | bash`, or from source: `./install.sh` then `mosaik`.
- **No install**: the [online version](https://asblpixels.github.io/Mosaik/) scans a disk image in your browser; nothing is uploaded.

Python 3.8+ is enough, no external library. Administrator rights to read a disk (none for an image).

## Use

1. Pick the disk (the **whole** disk if the partition was deleted or formatted), or paste an image path.
2. Adjust if needed: method, file types, hardware errors.
3. **Start**, watch the map, open the recovered files.

Files are written to `~/Mosaik-recuperation/mosaik-YYYYMMDD-HHMMSS/`, sorted by type, with `rapport.csv` and `LISEZMOI.txt`. Statuses: **complet** (whole), **reconstruit** (fragments validated), **partiel**, **intact** (read through the file system), **probable**, **écrasé ?** (overwritten?).

Command line: `sudo mosaik --cli /dev/sdb --sortie /media/external/recovery` (options: `--cloner`, `--profond`, `--types`, `--sans-tsk`…). Tools: `mosaik turbo image | partitions | sante | effacer | run | search`.

## Safety

- Source disk opened **read-only**; Mosaïk refuses to save onto the disk being scanned.
- Interface reachable **only from the computer itself** (127.0.0.1, random token).
- Writes (erase, clone, format): whole drive only, system drive refused, typed phrase required.
- Tool downloads limited to allowed HTTPS addresses, with verified checksums.

## Tips

- As soon as data is lost, **stop using the disk** and always recover **to another disk**.
- Clicking drive: make the image first. SSD: TRIM often wipes data for good, act fast.
- Drive that does not spin or is not detected: hardware failure, no software can help.

## Contribute

Tests: `pip install pillow pytest && python3 -m pytest tests`. Architecture: [CONTRIBUTING.md](CONTRIBUTING.md). History: [CHANGELOG.md](CHANGELOG.md).

Created by **[asblPixels](https://github.com/asblPixels)** (Boussu, Belgium), from an idea by Stéphane Quain. MIT License.
