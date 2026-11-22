# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [2.3.0] - 2026-11-22 — Sorting, deduplication and indexing

### Added
- **`mosaik/turbo/` engine** (standard library only) that turns a raw recovery or any source into a clean, deduplicated, indexed tree with a report:
  - `classifier.py`: real type from magic bytes + extension, wrong/missing extensions fixed (`FIX`), clean tree by category, **funnel deduplication** (exact size → 64 KB quick hash with xxhash/blake2b → full hash) into `_Doublons/`.
  - `index_locator.py`: SQLite index in WAL mode, live existence check on every search (`EXISTE` / `MANQUANT`) and opening the OS file manager on the right folder.
  - `reporter.py`: HTML, JSON and TXT report (volume, MB/s, categories, repairs, locked/skipped items).
  - `mounter.py`: read-only mounts of devices, images (loop RO + partitions), LVM, SMB/CIFS, NFS and SFTP shares; all unmounted at the end.
  - `fs_universal.py`: detection of ext2/3/4, FAT, exFAT, NTFS, HFS/HFS+, APFS, Btrfs, IBM JFS, XFS, F2FS, ISO 9660, squashfs, swap, ReiserFS, BeFS, UFS, Amiga, Commodore 64, GPT/MBR, LVM; strategy RO mount → user-space extraction (`tsk_recover`, `7z`, …) → sector read + signature search.
  - `crypto_lock.py`: LUKS, BitLocker, VeraCrypt unlocked read-only when a key is given, otherwise reported `LOCKED` / `ENCRYPTED` without stopping the pipeline. The key is passed through stdin, never logged.
  - `repair_runner.py`: `e2fsck`, `jfs_fsck`, `xfs_repair`, `ntfsfix`, `fsck.fat`… with a timeout; write-free check by default, repairs only on a copy.
  - `sector_reader.py`: bit-by-bit reading (512 / 4096 / 65536-byte sectors), start/end offsets, retries, bad sectors skipped, **ddrescue-compatible `.map`** resume file. Widening `offset_end` on resume adds the new area as `/` without touching `+` and `-` segments.
  - `adaptive.py`: worker count from CPU, RAM and medium (NVMe, SSD, HDD, USB, network).
  - `dense_logger.py`: one line per event, `[HH:MM:SS] [OK|FIX|DUP|WARN|ERR] [module] message | metrics`.
  - `pipeline.py`, `cli.py`, `server_api.py`: one orchestrator for the command line and the interface.
- **v2 interface** (`mosaik_ui-v2.html`), now the default page: 3-step flow (Source → Sort & Index → Search & Report), **Standard** / **Bit-à-Bit** switch with a low-level drawer (file system incl. JFS, sector size, hex/decimal offsets, retries, `.map`, retry bad areas), `RO` badge, progress and KPI counters, instant search with `EXISTE · OUVRIR` / `MANQUANT`, report and equivalent command generator. The historical recovery (mosaic, signature search, The Sleuth Kit, failing-drive cloning, hash database) is included, and its result can be sorted and indexed automatically. The classic interface remains at `/classique`.
- Commands `mosaik trier` / `mosaik chercher` (aliases `run` / `search`) and `python3 -m mosaik.turbo`.
- Fonts Instrument Sans, Plus Jakarta Sans and JetBrains Mono (SIL OFL 1.1), served locally.
- `tests/test_turbo.py` (25 tests), run by the CI.

### Changed
- Recovery log lines use the same dense format (`[HH:MM:SS] [STATUS] [scan] message`).
- Neutral wording: no organisation name in the interface, logs, generated folders or reports.
- Installers and the Windows build ship the `mosaik/` package and the v2 interface.

## [2.2.0] - 2026-11-17 — Windows: Mosaik.exe

### Added
- **`Mosaik.exe`**: single executable for Windows 10/11, nothing else to install (Python included). Asks for administrator rights at launch (needed to read a disk), embedded icon and interface.
- Automatic build on a real Windows machine (GitHub Actions + PyInstaller), tested before publication (fragmented-file recovery, local interface), then attached to the GitHub release.
- Log file `%LOCALAPPDATA%\Mosaik\mosaik.log` when running without a console, to diagnose problems.

### Changed
- The `.bat` / `.ps1` installer is kept as an alternative; `Mosaik.exe` is now the recommended way on Windows.

## [2.1.0] - 2026-11-16 — Online version

### Added
- **Mosaïk online** (GitHub Pages, `docs/`): the same engine (`mosaik.py`) and interface (`ui.html`) run in the browser through Pyodide (Python in WebAssembly) inside a Web Worker. Disk images are read locally (WORKERFS), nothing is uploaded; recovered files are downloaded one by one or as a ZIP built in the browser. Pyodide is bundled with the site (no CDN).
- `tools/build_web.py` builds the site; `web/web.js` replaces the local server API, `web/worker.mjs` runs the engine.

### Changed
- Engine: works without threads or `os.pread` (browser), progress and per-file hooks.
- Interface: relative asset paths, image drop zone and download buttons in online mode.

## [2.0.0] - 2026-11-16 — Major update: speed and Windows port

### Added
- **Windows 10/11 support**: physical drives (`\\.\PhysicalDriveN`) and volumes (`\\.\C:`), drive listing via PowerShell, disk size via `DeviceIoControl`, sector-aligned raw reads, UAC elevation, Windows-safe file names (reserved names, trailing dots).
- Windows installer (`scripts/install-windows.bat` / `.ps1`): finds or installs Python (winget), Start menu and Desktop shortcuts with icon (`assets/mosaik.ico`).
- **Quit** button in the interface (needed on Windows where Mosaïk runs without a console).
- CI now also runs the recovery test on **Windows**.

### Changed — speed
- **Damaged areas no longer read sector by sector**: unreadable zones are handled in 64 KB units, remembered (never re-read) and, after 3 consecutive failures, skipped exponentially (ddrescue method). Simulated 20 MB bad zone at 50 ms per failed read: **~34 min → 1.7 s**.
- **"Failing drive" mode**: second pass now only trims the edges of bad zones (8 consecutive failures per side, 5 min budget) instead of retrying every sector. Same simulation: **~34 min → 7.5 s**.
- **Read-ahead**: the next 16 MB block is read while the current one is analysed (I/O and CPU overlap); empty zones are skipped instantly.
- **Time budget** of 2 s per fragment search (JPEG, PNG, ZIP/Office) so a damaged file can no longer stall the scan.
- PDF end search limited to 96 MB.

### Added (docs)
- English and French READMEs, screenshots, social preview image (`assets/social-preview.png`, 1280×640).
- One-line installer for all distributions (`scripts/install-linux.sh`).
- CI (syntax, lint, shellcheck, recovery test), issue templates, contributing guide.

### Changed
- New visual identity in Pixel's ASBL colours (black, white, turquoise #26EFC5) with Poppins typography; text outlined in SVGs (`tools/brand.py`).
- Poppins font bundled (WOFF2, SIL OFL 1.1) and served locally, so the interface title matches the logo even when Poppins is not installed.
- Vendor IDs such as `0x1af4` are no longer shown as disk names.
- After a scan, reopening the interface shows the results instead of the setup screen.

## [1.0.0] - 2026-11-16

### Added
- **Signature carving** with sector-aligned scanning: JPEG, PNG, GIF, BMP, WEBP, HEIC, PDF, DOCX/XLSX/PPTX, ODT/ODS/ODP, EPUB, ZIP/JAR/APK, MP3, WAV, M4A, MP4, MOV, AVI, 3GP, SQLite.
- **Fragmented file re-assembly** (gap carving): PNG (chunk CRC), ZIP/Office (per-entry CRC with saved decompressor state), JPEG (entropy-data validation and restart markers). Partial JPEGs are closed with an end marker so they display.
- **The Sleuth Kit integration** (optional): partitions (`mmls`), file systems (`fsstat`), deleted files with original names and folders (`fls` + `icat -r`), NTFS alternate data streams, CSV timeline, E01/VHD/VMDK/AFF images (`img_cat`).
- **Failing drive mode**: ddrescue-style imaging (fast pass skipping bad areas, then sector-by-sector retry).
- **MD5 and SHA-256** for every recovered file; optional hash database (NSRL, HashKeeper, md5sum).
- **Visual web interface**: live disk mosaic, progress, photo previews, filters (by type, re-assembled, partial, known).
- **Text mode** (`--cli`) for servers and live USB systems.
- **Safety**: read-only source, refusal to write onto the scanned disk (including LVM/RAID/LUKS), localhost-only server with random token and DNS-rebinding protection, browser opened as the regular user, path-traversal protection.
- Per-user installer, desktop entry, icons (SVG + PNG 16→512), logo.
- Recovery test with fragmented JPEG, PNG and DOCX files (byte-for-byte check).
