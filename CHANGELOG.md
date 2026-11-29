# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [3.1.0] - 2026-11-29 — New look, faster, secure SSD erase, reference tools

### Added
- **Complete visual redesign** ("modern workshop" direction): warm graphite, copper and sage, Instrument Sans / Plus Jakarta Sans / JetBrains Mono (bundled, SIL OFL), side navigation with the three modes (Recover, Organise & search, Erase an SSD), page headers, cards with soft top lighting, status-coloured logs (OK / FIX / DUP / WARN / ERR), mosaic colours taken from the theme, **dark and light themes** following the system, phone-friendly layout. Same features, same element IDs, online version included.
- **Erase an SSD** (`turbo/sanitize.py`, interface mode, `mosaik turbo effacer`): permanent secure erase using the drive's own commands — NVMe sanitize (crypto / block erase) and secure format, ATA sanitize (crypto scramble / block erase) and Secure Erase, then secure discard or zero-fill as fallbacks. Safeguards: Linux + root, whole disks only, system disk, mounted volumes, active swap, open LVM/RAID/encrypted volumes and recovery folders on that disk refused; refused while a recovery or sort runs; plan first, exact phrase `EFFACER <serial>`, single-use 10-minute token, drive re-identified just before erasing; 64-sample before/after verification and an erasure certificate (JSON + TXT).
- **GNU ddrescue** is used to clone a failing drive when installed (fast pass, then 3 retries, direct access, resumable `.map`); the mosaic follows the map live. The built-in engine remains the fallback.
- **SMART health** (smartctl) before reading a disk: failure announced, pending / uncorrectable / reallocated sectors, NVMe wear; the interface recommends and ticks cloning on a weakening drive.
- Tool inventory in `/api/info`; the Linux one-line installer offers ddrescue, smartmontools, nvme-cli and hdparm.

### Changed
- **Sorting 30–45 % faster with identical output** (15,000 files, 1.6 GB: 9.9 s → 6.8 s): duplicate lookup indexed by (size, quick hash) instead of comparing every same-size file; printable-text check computed in C for ASCII (identical to `str.isprintable`); one task on hard drives and USB sticks (parallel reads made the head seek: 4.2 s vs 7.8 s measured); concurrent writes limited by destination (1 on HDD/USB/unknown, 2 on SSD, 4 on NVMe); moves on the same file system use a rename; copies use reflink on Btrfs/XFS when possible.

### Fixed
- Selecting a disk in the Recover screen no longer affects disks listed in other screens.

## [3.0.2] - 2026-11-24

### Fixed
- Windows checks the elevation of the running process and tests read access by opening the selected source read-only. Device errors now include the system message.

## [3.0.1] - 2026-11-22 — Linux package

### Added
- **Linux package** attached to each release: `Mosaik-linux.tar.gz` (sources ready to install with `sh install.sh`, Python 3.8+ only).

### Fixed
- Linux package: Unix line endings and executable permissions (the first upload, built on the Windows runner, had CRLF line endings and `install.sh` failed).
- The Linux (`install.sh`) and Windows (`install-windows.ps1`) installers now copy the `turbo/` package: the **Organise & search** mode and `mosaik turbo` failed with `No module named 'turbo'` after installation.

## [3.0.0] - 2026-11-22 — Organise & search (Mosaïk Turbo)

### Added
- New **Organise & search** mode and `mosaik turbo` command (`run`, `search`, `open`), package `turbo/`:
  - `dense_logger` (one line = one event: OK, FIX, DUP, WARN, ERR), `perf` (adaptive parallelism by CPU, RAM and medium),
  - `crypto_lock` (read-only unlock of LUKS, BitLocker, VeraCrypt; locked volumes reported without blocking),
  - `mounter` (read-only mounts: local devices, images via loop, LVM, SMB/CIFS, NFS, SFTP),
  - `fs_universal` (filesystem switch: mount → TSK / 7-Zip extraction → sector reading; built-in Commodore 64 .d64 reader),
  - `repair_runner` (fsck tools with timeout, non-modifying by default, repair refused on devices),
  - `sector_reader` (sector reads 512/4096/65536, offsets, retries, ddrescue-compatible .map resume),
  - `classifier` (magic-byte identification, extension fixes, funnel deduplication into `_Doublons/`),
  - `index_locator` (SQLite WAL index, live existence check, open in file manager), `reporter` (HTML/JSON/TXT).
- Interface: Standard / Bit-à-Bit switch, RO badge, expert drawer, live CLI command generator, KPI counters, search with EXISTE · OUVRIR / MANQUANT.

### Changed
- Recovery log lines now use the dense format `[HH:MM:SS] [STATUS] [MODULE] message`.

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
