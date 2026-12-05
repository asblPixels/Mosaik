<div align="center">

<img src="assets/mosaik-256.png" width="220" alt="Mosaïk logo">

# 🧩 Mosaïk

### Get your files back — even fragmented.

**A visual, free and open-source data recovery workshop for Windows (.exe) and Linux (any distribution)**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-6.0.0-26EFC5.svg)](CHANGELOG.md)
[![Online](https://img.shields.io/badge/online-no%20install-26EFC5.svg)](https://asblpixels.github.io/Mosaik/)
[![Platform](https://img.shields.io/badge/platform-Linux%20%26%20Windows-blue.svg)](#️-supported-systems)
[![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen.svg)](#️-supported-systems)
[![GUI](https://img.shields.io/badge/GUI-web%20browser-teal.svg)](#-usage)
[![The Sleuth Kit](https://img.shields.io/badge/forensics-The%20Sleuth%20Kit-orange.svg)](https://www.sleuthkit.org/)
[![CI](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml/badge.svg)](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml)

<br>

[🇬🇧 English](README.md) · [🇫🇷 Français](README.fr.md)

<br>

### [⬇ Download for Windows (.exe)](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik.exe) · [🐧 Download for Linux (.tar.gz)](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik-linux.tar.gz)

<br>

<img src="docs/screenshot-analyse.png" width="900" alt="Mosaïk scanning: the disk mosaic and recovered files">

</div>

---

## 📖 About

**Mosaïk** is a free, open-source file recovery tool for Linux and Windows. It brings back deleted or lost photos, documents, music and videos from hard drives, SSDs, USB sticks and memory cards — **even when they are fragmented**, i.e. stored as several non-contiguous fragments on the medium.

While scanning, the disk is drawn as a **mosaic** that lights up as it goes: you can see where the images, documents, empty areas, damaged sectors and re-assembled files are. Recovered files appear live, with photo previews.

> **Origin**: This project is created and maintained by **[asblPixels](https://github.com/asblPixels)** as part of its open-source software initiative, based on an idea by **Mr Stéphane Quain**, who took part in the project and leads its beta testing. It is released under the MIT License and is free to use, modify and distribute.

### 🧽 New in 4.2 — Secure erase on Windows

Secure erase now works in `Mosaik.exe` on **Windows 10 and 11**, with nothing to install (Windows API only):

| Drive | Method offered | Guarantee |
|---|---|---|
| NVMe SSD that reports Sanitize (Windows 10 21H1 or later) | **Controller erase** (`IOCTL_STORAGE_REINITIALIZE_MEDIA` → NVMe Sanitize, crypto or block erase): every cell, spare areas included | total |
| Hard drive, USB stick, memory card, any drive | **Full overwrite**: zeros, or random then zeros, with progress, speed, time left and a stop button | high (hard drive) |
| SSD (overwrite) | Same overwrite, but the controller's spare areas are not guaranteed: Mosaïk says so and recommends NVMe sanitize when available | limited |
| SATA SSD | ATA Secure Erase is not offered on Windows (often blocked): use the manufacturer's tool or the BIOS/UEFI secure erase | — |

Before writing, Mosaïk locks and dismounts every volume of the drive and takes it offline, then brings it back online at the end. Same safeguards as on Linux: whole physical drive only; system and boot drives refused, as well as the drive holding Mosaïk, the output folder or a page file, or with a volume that cannot be locked; exact operations shown before starting; typed phrase "EFFACER &lt;serial number&gt;"; sample-based verification and an **erasure certificate** (JSON + TXT). Every `Mosaik.exe` build is tested on a real VHDX virtual disk before release.

### 🚀 New in 4.0 — complete redesign: the whole recovery workflow in one free tool

<img src="docs/screenshot-outils.png" width="900" alt="Mosaïk 4.0: choosing the tool, step 2 of the guided workflow">

**New interface** in a "modern Office" style, from the same family as Plume (Pixel's ASBL's word processor): sidebar, **3-step guided workflow** (choose the disk → choose the tool → start), tool cards, readable progress (speed, time left, files found, duplicates, unreadable sectors), **previews** of recovered files (photos, audio, video, PDF), **light and dark themes**. Every button, option and setting shows **hover help** in plain French (also with the keyboard): what it does, when to use it, the possible risk. The interface is in French.

What usually takes several separate programs is done here in one free, MIT-licensed tool:

| Tool | What it does | Usually done with |
|---|---|---|
| 🧩 **Recover my files** | Deleted files with their name, then deep signature search; duplicates skipped (SHA-256), automatic `Category/EXTENSION` sorting | PhotoRec + Recuva |
| 🗑️ **Deleted files** | Built-in engine, **nothing to install, on Windows and Linux**: NTFS (MFT, original names and folders, dates, fragmented files, re-allocated clusters flagged), FAT12/16/32 (long names rebuilt), exFAT. ext2/3/4, HFS+, APFS… through The Sleuth Kit when installed | Recuva, The Sleuth Kit |
| 🔍 **Deep search** | 40+ formats by signature, including **RAW photos**, Office 97-2003, Outlook mail, 7-Zip/RAR; re-assembly of fragmented **PNG, JPEG, Office/ZIP and GZIP** | PhotoRec |
| 💿 **Disk image** | Sector-by-sector copy: **healthy areas first**, trimming then scraping of bad areas, **sector map** (.map, ddrescue format), **resume after interruption**, `.img` or **compressed `.img.gz`** (standard gzip, random-access by Mosaïk), **SHA-256 / MD5** hashes and **verification**, then recovery **from the image** | GNU ddrescue, Clonezilla |
| 🧭 **Partitions** | MBR (logical partitions included) and GPT analysis (CRC32, backup header, overlaps, overflows), **lost partition search** (NTFS, FAT, exFAT, ext2/3/4, NTFS and FAT32 backup boot sectors), repair: GPT restored from its backup, new MBR or new GPT — **always on a copy or exported as files, never written to the disk** | TestDisk |
| ❤️ **Disk health** | SMART (smartctl) or Windows reliability counters, **explained in plain words**, with a verdict and advice ("make an image first") | smartctl, CrystalDiskInfo |
| 🧽 **Secure erase** | Controller commands (NVMe/ATA) or full overwrite, strong confirmation and certificate — **Linux and Windows** | vendor tools |
| 📄 **Client report** | Self-contained HTML page to print or **save as PDF** from the browser: health, partitions, image and hashes, recovered files | — |

| Home | Scan in progress | Lost partitions |
|---|---|---|
| <img src="docs/screenshot-accueil.png" width="290" alt="Step 1: choose the disk"> | <img src="docs/screenshot-analyse.png" width="290" alt="Progress: speed, time left, mosaic"> | <img src="docs/screenshot-partitions.png" width="290" alt="Recovered partitions and repair"> |
| **Disk health** | **Recovery settings** | **Dark theme** |
| <img src="docs/screenshot-sante.png" width="290" alt="SMART health explained"> | <img src="docs/screenshot-setup.png" width="290" alt="Methods, file types, destination"> | <img src="docs/screenshot-sombre.png" width="290" alt="Recovered files gallery, dark theme"> |

**Always read-only**: the analysed disk is never written to, except by the explicitly confirmed secure erase.

### ⚡ New in 3.1 — Faster, secure SSD erase, reference tools

| | |
|---|---|
| 🎨 **New interface** | Complete visual redesign: warm graphite, copper and sage, side navigation between the three modes, status-coloured logs, **dark and light themes** following the system, phone-friendly. |
| 🚀 **Sorting 30–45 % faster** | Duplicates indexed by size and fingerprint (each file hashed only once), faster text detection, sequential reading on hard drives and USB sticks, writes paced to the destination disk, instant moves on the same disk, instant copies (reflink) on Btrfs / XFS. **Identical output, file for file.** |
| 🧽 **Erase an SSD** | **Permanent** secure erase before giving away, selling or recycling a drive: NVMe sanitize, ATA sanitize / Secure Erase, using the safest method the drive offers. Safeguards: system disk and mounted volumes refused, plan first, typed phrase "EFFACER &lt;serial number&gt;", 64-sample verification and an **erasure certificate**. Linux, administrator rights. |
| 🧰 **Reference tools** | **GNU ddrescue** to clone a failing drive (when installed), **SMART** (smartctl) to check the drive's health before reading it: if the drive is weakening, Mosaïk recommends and ticks cloning. |

### 🗂️ New in 3.0 — Organise & search (Mosaïk Turbo)

After a raw recovery you often end up with thousands of renamed, mixed files (`f123456.doc`, `.bin`, no extension). **Organise & search** puts them back in order automatically:

1. **Source**: folder of recovered files, disk, partition, image (.img, .dd, .iso), **LVM** volume, encrypted volume (**LUKS, BitLocker, VeraCrypt**, with the key) or network share (**SMB/CIFS, NFS, SFTP**). Everything is opened **read-only (RO)**.
2. **Sort & index**: real type identified by magic bytes, extension fixed, files sorted by category, **funnel deduplication** (size → 64 KB quick hash → full hash) with copies isolated in `_Doublons/`, then a **SQLite** index.
3. **Search & report**: instant search (`invoice 2023`, `ext:pdf`, `cat:Images`, `>10M`), **EXISTE · OUVRIR** badge that opens the file manager on the right folder, or **MANQUANT**; **HTML, JSON and TXT** report.

**Bit-by-bit mode (expert)**: sector size (512, 4096, 65536), start/end offsets (decimal or hex), retries, **ddrescue-compatible .map** file to resume after an interruption, re-read of bad areas only, filesystem check/repair (repair on images only), and the **equivalent command line** generated live.

**Dense log**: one line = one complete event, `[HH:MM:SS] [STATUS] [MODULE] message | metrics` with `OK`, `FIX`, `DUP`, `WARN`, `ERR`. **Adaptive performance**: parallelism tuned to CPU, RAM and medium (full speed on NVMe, throttled on USB sticks, HDDs and network shares).

```bash
sudo mosaik turbo run --source /dev/sdb1 --dest /media/external/Sorted
mosaik turbo search "invoice ext:pdf" --dest ~/Sorted
```

### 🌐 Online version (2.1)

Mosaïk also runs **directly in your browser**, no download needed: **[https://asblpixels.github.io/Mosaik/](https://asblpixels.github.io/Mosaik/)**

- 💽 Scans a **disk image** (.img, .dd, .raw, .iso…) with **the same engine** as the installed version: signature carving, fragmented-file re-assembly, mosaic, previews.
- 🔒 **Nothing is uploaded**: the Python engine runs inside your browser (WebAssembly, Pyodide bundled with the site, no third-party service).
- ⬇️ Download each recovered file with one click, or everything as a **.zip** with the report.
- 💻 Works on Windows, macOS, Linux and ChromeOS, in recent Firefox, Chrome, Edge and Safari.

> ⚠️ **Browser limitation**: for security reasons, no website can read a disk, USB stick or SD card directly. To scan a plugged-in device, **install Mosaïk** (Windows or Linux) or create an image of the device first. The Sleuth Kit (original names) and "failing drive" mode require the installed version.

### 🆕 What's new in 2.0 — major update

| | |
|---|---|
| ⚡ **Speed** | Damaged areas are no longer re-read sector by sector: they are skipped exponentially (ddrescue method) and never read twice. On a simulated 20 MB bad zone: **~34 min → 1.7 s**. 16 MB read-ahead, empty areas skipped instantly, time-boxed fragment search. |
| 🪟 **Windows port** | Mosaïk now runs on **Windows 10 and 11**: physical drives and volumes (C:, D:…), double-click install, Start menu and Desktop shortcuts. |

Details in the [CHANGELOG](CHANGELOG.md).

### ✨ Why Mosaïk?

Existing recovery tools are either **command-line only** (PhotoRec, foremost, scalpel, The Sleuth Kit) or **paid and Windows-only**. None of them show what is happening, and most give up on **fragmented** files.

Mosaïk aims to be **the simplest possible tool**:

- 🖱️ **Three questions, one button**: which disk? what to look for? where to save? → *Start recovery*.
- 👀 **See everything**: the disk mosaic, the progress, photos coming back one by one.
- 🧩 **Fragmented files are re-assembled** and every reconstruction is validated (CRC, format structure).
- 🐧🪟 **Runs everywhere**: Windows 10/11 and every Linux distribution (Fedora, Ubuntu, Debian, Mint, Arch, Manjaro, openSUSE…). Python 3 is all it needs.

### 🆘 Who is it for?

```
  🗑️ Deleted files   💾 Formatted stick   📷 Unreadable SD card   🔊 Clicking drive
                 ╲              │                  │                   ╱
                  ╰─────────────┴──► 🧩 Mosaïk ◄───┴──────────────────╯
                                         │
                      📁 Photos · Documents · Music · Videos recovered
```

- 👨‍👩‍👧 **Families** who lost their photos.
- 🛠️ **Repair shops and repair cafés** helping the public.
- 🏫 **Schools and trainers** teaching data recovery visually.
- 🔎 **Technicians** who want The Sleuth Kit with a simple interface.

## 🎯 Features

### 🧩 Signature carving and fragment re-assembly

- 🔍 **Signature search**: finds files even when the file system is gone (formatted disk, deleted partition, corrupted partition table).
- 🧩 **Fragmented file re-assembly** ("gap carving"): when a file is cut, Mosaïk looks for its continuation further on the disk and **verifies** the result:
  - **PNG**: CRC check of every chunk → **certain** re-assembly;
  - **Word, Excel, PowerPoint, LibreOffice, ZIP, EPUB**: CRC check of every inner file → **certain** re-assembly;
  - **JPEG**: structure and restart-marker analysis → **likely** re-assembly, check by opening the photo.
- 🖼️ **Usable partial photos**: a photo missing its end is closed properly so it displays up to the lost area.
- ⚡ **Fast**: sector-aligned scanning, pure Python, no external library.

### 🏷️ The Sleuth Kit integration (original names)

When [The Sleuth Kit](https://www.sleuthkit.org/sleuthkit/desc.php) is installed, Mosaïk uses it automatically:

- 🗂️ **Deleted files with their original name and folder** (`Photos/Holidays 2023/beach.jpg` instead of `jpg_0001a000.jpg`), with their **original dates**.
- ℹ️ Without The Sleuth Kit, Mosaïk 4.0's **built-in engine** already recovers deleted files with their name on **NTFS, FAT12/16/32 and exFAT** (Windows and Linux, nothing to install).
- 💽 **Partitions**: DOS/MBR, GPT, BSD, Mac and Sun tables.
- 📂 **File systems**: NTFS, FAT12/16/32, exFAT, ext2/ext3/ext4, HFS+, APFS, ISO 9660, UFS 1/2, YAFFS2.
- 🕵️ **NTFS Alternate Data Streams** (data hidden inside a file).
- 🕒 **Timeline** of all file activity (`chronologie.csv`, open it in any spreadsheet).
- 🧱 **Forensic images**: E01 (EnCase), VHD, VMDK and AFF, on top of raw `.img` / `.dd` images.

### 🩺 Failing drives

- 💿 **"Copy first" mode**: the disk is read **only once** into an image; unreadable areas are skipped, then retried sector by sector (ddrescue method). A tired drive is stressed as little as possible.
- 🗺️ **"Disk image" tool**: healthy areas first, trimming then time-bounded scraping of bad areas, GNU ddrescue-format `.map` saved continuously, **exact resume after a power cut**, `.img` or `.img.gz` (independent gzip blocks + `.idx` index: readable by `gunzip` and random-access by Mosaïk), `.sha256` and `.json` files (hashes, unreadable areas), **verification** by re-reading.
- 🟥 **Bad sectors** are shown in red on the mosaic.

### 🔐 Hashes and hash databases

- #️⃣ **MD5** and **SHA-256** of every recovered file (in `rapport.csv`).
- 📚 Optional **hash database** (NIST NSRL, HashKeeper, `md5sum` / `sha256sum` output): known files (system files, software) are flagged so you can set them aside.

### 🛡️ Safety

- 🔒 The source disk is opened **read-only** — nothing is ever written to it.
- 🚫 Mosaïk **refuses to save onto the disk being scanned**, even behind LVM, RAID or LUKS.
- 🏠 The interface is reachable **only from the computer itself** (`127.0.0.1`), protected by a random token and against DNS rebinding.
- 👤 The browser opens under **your own account**, never as root; recovered files belong to you.
- 🧯 Malicious file names (`../../etc/passwd`) are neutralised.

## 📋 Formats found by signature

| Family | Formats | Fragment re-assembly |
|---|---|---|
| 📷 Images | JPEG, PNG, GIF, BMP, WEBP, HEIC, AVIF, TIFF, Photoshop (PSD / PSB) | ✅ PNG (certain) · ✅ JPEG (likely) |
| 📸 RAW photos | Canon CR2 and CR3, Nikon NEF, Sony ARW, Adobe DNG, Olympus ORF, Panasonic RW2, Pentax PEF, Samsung SRW, Fujifilm RAF… | — |
| 📄 Documents | PDF, DOCX, XLSX, PPTX, ODT, ODS, ODP, EPUB, **DOC, XLS, PPT** (Office 97-2003), RTF | ✅ modern Office / LibreOffice formats (certain) |
| ✉️ Mail | Outlook **PST / OST**, **MSG** messages | — |
| 🗜️ Archives | ZIP, JAR, APK, **7-Zip, RAR 4 and 5, GZIP / TAR.GZ, BZIP2, XZ** | ✅ ZIP (certain) · ✅ GZIP (certain: final CRC32) |
| 🎵 Audio | MP3 (ID3), WAV, M4A, **FLAC, Ogg Vorbis / Opus, AIFF, WMA** | — |
| 🎬 Video | MP4, MOV, AVI, 3GP, M4V, **MKV, WebM, WMV, FLV, Ogg Theora** | — |
| 🗃️ Databases | SQLite (browser history, messaging apps, contacts) | — |

With The Sleuth Kit, **every type of deleted file** is recovered with its name, whatever its format.

## 🖼️ Screenshots

| Choosing the tool | Scan |
|---|---|
| <img src="docs/screenshot-outils.png" width="440" alt="Tool cards, step 2"> | <img src="docs/screenshot-analyse.png" width="440" alt="Disk mosaic and progress"> |
| **Disk health** | **Recovered files (dark theme)** |
| <img src="docs/screenshot-sante.png" width="440" alt="SMART health explained"> | <img src="docs/screenshot-sombre.png" width="440" alt="Gallery and previews"> |

The interface is in French; English is planned.

## 🖥️ Supported systems

| Component | Requirement |
|---|---|
| **OS** | Any Linux distribution (Fedora, RHEL, Ubuntu, Debian, Mint, Arch, Manjaro, openSUSE, Gentoo, Void, NixOS, Alpine…) **or Windows 10 / 11** |
| **Python** | 3.8 or newer (already installed on nearly every distribution) |
| **Libraries** | **None** — Python standard library only |
| **Interface** | Any web browser (Firefox, Chromium, Chrome, Epiphany…); text mode for headless systems |
| **Desktop** | GNOME, KDE Plasma, Xfce, Cinnamon, MATE, LXQt… X11 and Wayland |
| **Architecture** | x86_64, ARM (Raspberry Pi), etc. |
| **Privileges** | Admin password to read a disk (pkexec, sudo or doas; UAC prompt on Windows); none to scan an image file |
| **Optional** | `sleuthkit` for original names on ext2/3/4, HFS+, APFS…, timeline and E01/VHD/VMDK images; `smartmontools` for full disk health |
| **Disk space** | Room for the recovered files; "failing drive" mode: plus the size of the disk |

## 🚀 Installation

### ⚡ One-line install

```bash
curl -fsSL https://raw.githubusercontent.com/asblPixels/Mosaik/main/scripts/install-linux.sh | bash
```

The script:
1. detects your distribution;
2. checks Python 3 and offers to install **The Sleuth Kit**;
3. downloads Mosaïk;
4. adds **Mosaïk** to the applications menu.

> ℹ️ While the repository is **private**, this command needs GitHub authentication — use the manual install below.

### 🪟 Windows 10 / 11

1. **[Download Mosaik.exe](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik.exe)** (a single file, nothing else to install).
2. **Double-click** it and accept the administrator prompt: it is required to read a disk.
3. Mosaïk opens in your browser.

The executable is built and tested automatically on a real Windows machine before each release ([Releases](https://github.com/asblPixels/Mosaik/releases)).
If something goes wrong, the log is in `%LOCALAPPDATA%\Mosaik\mosaik.log`.

<details><summary>Alternative: installer with Python</summary>

Download the ZIP (**Code → Download ZIP**), extract it, then double-click `scripts\install-windows.bat`: it installs Python if needed (winget) and creates Start menu and Desktop shortcuts.
</details>

> Optional: for original file names, install [The Sleuth Kit for Windows](https://www.sleuthkit.org/sleuthkit/download.php) and add its `bin` folder to the PATH.

### 🐧 Linux — Step 1 — Download

```bash
git clone https://github.com/asblPixels/Mosaik.git
cd Mosaik
```

> No `git`? Download the ZIP (**Code → Download ZIP**) and extract it.

### Step 2 — (Optional, recommended) Install The Sleuth Kit

| Distribution | Command |
|---|---|
| Fedora / RHEL / CentOS | `sudo dnf install sleuthkit` |
| Debian / Ubuntu / Mint | `sudo apt install sleuthkit` |
| Arch / Manjaro / EndeavourOS | `sudo pacman -S sleuthkit` |
| openSUSE | `sudo zypper install sleuthkit` |
| Gentoo | `sudo emerge app-forensics/sleuthkit` |
| Void | `sudo xbps-install sleuthkit` |
| NixOS | `nix-env -iA nixpkgs.sleuthkit` |

### Step 3 — Install

```bash
./install.sh
```

No admin rights needed: Mosaïk installs into your home folder (`~/.local`), with its icon in the applications menu.

### Step 4 — Launch

Search for **Mosaïk** in the applications menu, or type:

```bash
mosaik
```

Without installing, from the downloaded folder: `python3 mosaik.py`.

### Check that everything works

```bash
python3 --version                       # 3.8 or newer
command -v fls icat mmls && echo "The Sleuth Kit OK"
mosaik --version
```

### Uninstall

```bash
./uninstall.sh
```

Files you already recovered are kept.

## 🎬 Usage

1. **Launch Mosaïk.** Your admin password is requested (required to read a disk), then the browser opens.
2. **Step 1 — Choose the disk.** Click the disk or partition, or type the path of an image. Pick the **whole disk** if the partition was deleted or reformatted. Disks in use are flagged. Disk health is read in the background: if the drive is weakening, the "Disk image" tool is recommended.
3. **Step 2 — Choose the tool**: *Recover my files* (most complete), *Deleted files*, *Deep search*, *Disk image*, *Partitions* or *Disk health*. Hover a card to know when to use it.
4. **Step 3 — Start.** Check the settings (file types, duplicates, destination folder **on another disk**…) and start. Follow the speed, time left and recovered files; click a file to preview it.
5. At the end: **Client report** for a summary page to print or save as PDF.

### Mosaic colours

| Colour | Meaning |
|---|---|
| ⬛ Dark grey | Not read yet |
| 🟦 Blue grey | Empty / data without a recognised file |
| 🔵 Blue | Images |
| 🟡 Yellow | Documents |
| 🟢 Green | Audio |
| 🩷 Pink | Video |
| 🟣 Purple | Archives |
| 🟠 Orange | Re-assembled fragmented file |
| 🔴 Red | Unreadable area (bad sectors) |

### What you get

Files are saved in `~/Mosaik-recuperation/mosaik-YYYYMMDD-HHMMSS/`:

```
mosaik-20261116-220315/
├── Noms d'origine/        deleted files with original name and folder (built-in engine or The Sleuth Kit)
│   └── partition1_NTFS/Users/Marie/Photos/holidays.jpg
├── Images/JPG/ …          photos and pictures found by signature, sorted by extension
├── Photos RAW/NEF/ …      camera RAW photos
├── Documents/PDF/ …       PDF, Word, Excel, LibreOffice, RTF, SQLite…
├── Mails/PST/ …           Outlook mailboxes and messages
├── Audio/  Vidéos/  Archives/
├── rapport.csv            full list: status, fragments, offset, MD5, SHA-256
├── chronologie.csv        file activity timeline (created, modified, accessed)
├── partitions.txt         detected partitions and file systems
└── LISEZMOI.txt           how to read the results
```

| Status | Meaning |
|---|---|
| **complet** | Found in one piece |
| **reconstruit** | Fragmented file, fragments re-assembled and validated |
| **partiel** | Part is missing; the beginning is often usable |
| **intact** | Read through the file system, location certain |
| **probable** | Deleted file found with its name; open it to check |
| **écrasé ?** | Some of its clusters were reused since deletion |

### Advanced settings

| Setting | Default | Purpose |
|---|---|---|
| Deep search | off | Also search between sectors (slower; old memory cards) |
| Cluster size | 4096 bytes | Granularity of fragment search |
| Max distance between fragments | 1024 clusters (4 MB) | How far to look for the rest of a cut file |
| Minimum size | 2048 bytes | Skips thumbnails and crumbs |
| Hash database | — | NSRL / md5sum file to flag known files |

### Text mode (servers, live USB, headless)

```bash
sudo mosaik --cli /dev/sdb --sortie /media/external/recovery
sudo mosaik --cli /dev/sdb --cloner --sortie /media/external/recovery   # failing drive
mosaik --cli disk.E01 --types jpg,png,pdf --hachages NSRLFile.txt       # forensic image
```

| Option | Purpose |
|---|---|
| `--cli SOURCE` | Disk, partition or image to scan |
| `--sortie FOLDER` | Where to save files |
| `--types LIST` | `jpg,png,gif,bmp,tiff,raf,psd,pdf,zip,ole,rtf,pst,sevenz,rar,gz,bz2,xz,riff,mp4,mkv,asf,flv,mp3,flac,ogg,aiff,sqlite` |
| `--cloner` | Copy the failing drive to an image first |
| `--profond` | Search outside sector boundaries |
| `--sans-tsk` | Don't use The Sleuth Kit |
| `--sans-signatures` | Original names only (The Sleuth Kit) |
| `--hachages FILE` | Hash database (NSRL, md5sum…) |
| `--sans-root` | Don't ask for admin rights (to scan an image) |
| `--version` | Show version |

### Disk image, partitions and health (command line)

```bash
sudo mosaik turbo image /dev/sdb /media/external/Images --compresser   # run the same command again to resume
sudo mosaik turbo partitions /dev/sdb --rechercher                      # --profonde: sector by sector
sudo mosaik turbo sante /dev/sdb                                        # exit code: 0 good, 1 watch, 2 critical
mosaik --cli /media/external/Images/image-sdb.img.gz --sortie ~/Recup   # recover from the compressed image
```

### Secure SSD erase (command line)

```bash
sudo mosaik turbo effacer                       # list drives, with what forbids erasing them
sudo mosaik turbo effacer /dev/nvme0n1          # plan only: methods, exact commands — nothing is erased
sudo mosaik turbo effacer /dev/nvme0n1 --confirmer "EFFACER S4EWNX0R123456"   # PERMANENT erase
```

The erasure certificate (JSON + TXT) is saved in `~/Mosaik-effacements/`. If an ATA Secure Erase is interrupted, unlock the drive with `hdparm --security-disable mosaik /dev/sdX`.

## 💡 Tips to maximise your chances

- 🛑 **Stop using the affected disk** as soon as you notice the loss: every new write can overwrite your files. Don't install Mosaïk on it.
- 💾 **Always recover to another disk** (Mosaïk refuses otherwise anyway).
- 🔊 Clicking, slow or error-prone drive: tick **"The disk is damaged"** so it is read only once.
- ⚡ **SSDs**: TRIM often wipes deleted data for good. Act fast, unplug the SSD if you can.
- 🧊 Drive that doesn't spin or isn't detected at all: mechanical or electronic failure — no software can help. Don't open it.

## 🗂️ Project structure

```
Mosaik/
├── mosaik.py                 # Entry point (thin): `python3 mosaik.py`, `mosaik turbo …`
├── mosaik_app/               # Application: carving engine, recovery, disks, local web server (api/),
│                             #   window and lifecycle, command line — map in CONTRIBUTING.md
├── ui.html · ui/             # Interface: structure (ui.html), style (ui/mosaik.css), scripts (ui/js/), no dependency
├── turbo/                    # Engines: partitions (MBR/GPT), fs_undelete (NTFS/FAT/exFAT), imager (disk image),
│                             #   health (SMART), client_report, sanitize (erase); Organise & search
├── install.sh / uninstall.sh # Per-user install
├── scripts/
│   ├── install-linux.sh      # One-line installer (all distributions)
│   └── install-windows.bat   # Windows installer (double-click) + .ps1
├── web/                      # Online version: browser bridge (web.js) and Web Worker engine
├── docs/                     # Site published by GitHub Pages (built by tools/build_web.py) + screenshots
├── packaging/
│   └── mosaik.desktop        # Applications menu entry
├── assets/                   # Logo, icons (SVG + PNG 16→512), social preview
├── assets/fonts/             # Bundled Poppins font (SIL OFL 1.1)
├── tools/brand.py            # Generates logo and icons (Pixel's colours, Poppins)
├── tests/                    # pytest: carving, deleted files, partitions, disk image, interface, server
├── .github/                  # CI, issue templates
├── CHANGELOG.md · CONTRIBUTING.md · LICENSE
└── README.md · README.fr.md
```

## 🧪 Tests

```bash
pip install pillow pytest
python3 -m pytest tests
```

The tests build synthetic volumes (FAT16, exFAT, NTFS, MBR, GPT), an image with more than twenty file formats including a fragmented GZIP, a disk with simulated bad sectors for the disk image (map, resume, compression, verification), check that every interactive element of the interface has its hover help, and drive the local server through its API. The original test (`test_recuperation.py`) builds a disk image containing photos, a PDF and a Word document — **three of them fragmented** (JPEG, PNG, DOCX) among junk data — runs Mosaïk and checks that every file is recovered **byte-for-byte identical**.

## 🐛 Troubleshooting

### "Lecture impossible de /dev/sdX" (cannot read)
Mosaïk has no admin rights. Start it from the menu (the password is requested) or with `sudo mosaik`.

### The browser doesn't open
Copy the `http://127.0.0.1:…/?t=…` link printed in the terminal into your browser.

### The disk is not listed
Click **↻ Actualiser** (refresh). Check it is detected: `lsblk`. If not, the problem is hardware (cable, power, USB adapter).

### "The output folder is on the disk being recovered"
That's a safety feature: choose a folder on another disk.

### The Sleuth Kit shows as "absent"
Install your distribution's `sleuthkit` package (see step 2), then restart Mosaïk.

### A "reconstruit" photo shows a grey or shifted band
JPEG re-assembly is likely, not certain. Keep the photo: the top part is almost always right. Also try increasing the *max distance between fragments*.

### Scanning is slow
Since 2.0, damaged areas are skipped quickly. Speed then mostly depends on the medium: a USB 2.0 stick reads ~20 MB/s (1 TB ≈ 14 h), a USB 3.0 drive ~120 MB/s (1 TB ≈ 2 h 30). To go faster: untick formats you don't need and, if The Sleuth Kit is installed, untick signature search to recover only deleted files with their names (a few minutes).

### Windows: "Windows protected your PC" (SmartScreen)
Click **More info → Run anyway**: the script is not digitally signed, like most open-source software.

### Windows: the disk is not listed
Mosaïk was not allowed to run as administrator. Start it again and accept the User Account Control (UAC) prompt.

## 🤝 Need a hand?

Mosaïk is made by **Pixel's ASBL**, a nonprofit digital-inclusion workshop.
Rather not do it yourself, or the disk no longer responds? Contact us: we recover your data or guide you step by step.

📞 +32 456 96 03 28 · ✉️ info@asblpixels.be · 🌐 [asblpixels.be](https://www.asblpixels.be) · [Facebook](https://www.facebook.com/asblpixels)

⭐ **Like the project? Star the repo** — it's the easiest way to help other people find it.

## 🙏 Acknowledgements

This project builds on the remarkable work of:

- **[The Sleuth Kit](https://www.sleuthkit.org/)** (Brian Carrier and contributors) — partition and file system analysis.
- **[PhotoRec / TestDisk](https://www.cgsecurity.org/)** (Christophe Grenier) — the reference for signature carving and an inspiration.
- **[GNU ddrescue](https://www.gnu.org/software/ddrescue/)** — the method for imaging failing drives.
- **[NIST NSRL](https://www.nist.gov/itl/ssd/software-quality-group/national-software-reference-library-nsrl)** — the reference hash database.
- Research on **fragmented file carving** (Garfinkel; Pal & Memon; DFRWS).
- **[Python](https://www.python.org/)** and the whole open-source community.

## 📚 Sources & references

- The Sleuth Kit — description and tools: https://www.sleuthkit.org/sleuthkit/desc.php
- The Sleuth Kit — documentation: https://wiki.sleuthkit.org/
- PNG specification (W3C): https://www.w3.org/TR/png/
- JPEG (ITU-T T.81): https://www.w3.org/Graphics/JPEG/itu-t81.pdf
- ZIP format (PKWARE APPNOTE): https://pkware.cachefly.net/webdocs/casestudies/APPNOTE.TXT
- SQLite file format: https://www.sqlite.org/fileformat.html
- ISO base media file format (MP4/MOV/HEIC): ISO/IEC 14496-12
- Simson Garfinkel, *Carving contiguous and fragmented files with fast object validation*, DFRWS 2007
- A. Pal, N. Memon, *The evolution of file carving*, IEEE Signal Processing Magazine, 2009

## 👨‍💻 Creators

**Mosaïk** is created and maintained by **[asblPixels](https://github.com/asblPixels)** as part of its open-source software initiative.

| Role | Person |
|---|---|
| 💡 Original idea | **Mr Stéphane Quain** |
| 🤝 Project participation | **Mr Stéphane Quain** |
| 🧪 Beta testing | **Mr Stéphane Quain** |
| 🛠️ Development and maintenance | [asblPixels](https://github.com/asblPixels) |

Contributions, bug reports and feature requests are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).

## 📜 License

This project is licensed under the **MIT License** — see [LICENSE](LICENSE). The Sleuth Kit is a separate project (IBM Public License / CPL / GPL depending on modules), used only if installed. The [Poppins](https://github.com/itfoundry/Poppins) font is bundled under the SIL Open Font License 1.1 ([assets/fonts/OFL.txt](assets/fonts/OFL.txt)).

## ⚠️ Legal note

Mosaïk is intended to recover **your own data**, or data belonging to someone who **gave you permission**.

- ✅ Your own disks, sticks and memory cards, or those of a relative / customer with their consent.
- ⚠️ Recovering data from a device you don't own without permission is illegal (privacy, GDPR).
- ⚠️ No software can guarantee recovery: overwritten or TRIM-erased data is gone for good.
- ❌ Mosaïk is not a certified forensic tool; for legal proceedings, hire a certified expert.

---

<div align="center">

Made with ❤️ by [asblPixels](https://github.com/asblPixels) · Open Source · MIT License

</div>
