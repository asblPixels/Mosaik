<div align="center">

<img src="docs/noel.svg" width="900" alt="Joyeuses fêtes">

<img src="assets/mosaik-256.png" width="160" alt="Mosaïk logo">

# Mosaïk — free data recovery and secure erase for Windows

**Find, recover and permanently erase. Free, open source, no subscription.**

Windows 10/11 · [🇫🇷 Français](README.fr.md)

[![MIT License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Version](https://img.shields.io/github/v/release/asblPixels/Mosaik)](CHANGELOG.md)
[![CI](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml/badge.svg)](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml)

### [⬇ Install Mosaïk for Windows](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik-Setup.exe)

</div>

## In one sentence

Mosaïk recovers photos, documents, music and videos lost from a disk, USB stick or memory card, **even when files are fragmented**, and permanently erases a drive with a certificate. Recovery opens the source read-only. Cloning, formatting and erasing write to their target.

## One window, every tool

**Home in 3 steps**: pick the tool (all visible, grouped by purpose), pick the disk, start. The "Tâche en cours" page shows the disk map, the log and the recovered files, with previews for photos, audio, video and PDF. The interface is in French.

**Advanced mode** (left menu): every setting on one page, in collapsible groups (method, file types, hardware errors, RAID, hex view). S.M.A.R.T. health and read-only mode stay on top.

## What Mosaïk does, exactly

| Need | What Mosaïk does |
|---|---|
| **Deleted files** | Built-in engine: NTFS, FAT12/16/32, exFAT, ext2/3/4, XFS, Btrfs, F2FS, JFS, HFS, HFS+, MFS, APFS, UDF, ISO 9660, iPod, no external tool. 30+ file systems recognised (ReFS, ZFS, LVM, LUKS…). |
| **Phones and tablets** | Read-only copy of the files an Android or iPhone/iPad exposes (not raw memory or deleted files). |
| **Formatted disk or lost partition** | Signature search for **420 file formats** (full list below). **Re-assembles** fragmented PNG, JPEG, Office/ZIP and GZIP and checks the result (CRC). Also finds the **NTFS MFT** without a boot sector. |
| **Detected but unstable drive** | "Image first": healthy areas, then damaged ones, resume using the matching image and sector map, `.img` or `.img.gz`, SHA-256/MD5 hashes, sector map (ddrescue format). Settings: reverse reading, retries, block size, time limit. |
| **Partitions** | MBR/GPT analysis, lost partition search, repairs always on a copy, never on the disk. |
| **Health** | S.M.A.R.T. explained in plain words, with a verdict and advice. |
| **RAID and NAS** | Virtual RAID 0, 1, 5, 6, 10, JBOD rebuild (Synology, QNAP, mdadm), with missing members if the RAID level and redundancy allow it. |
| **Encrypted disks** | BitLocker, LUKS, VeraCrypt unlock with the known key, followed by read-only recovery. |
| **Clone, split, format** | Disk-to-disk copy, verified (SHA-256) image split and rejoin, formatting. Cloning and formatting require typed confirmation. |
| **Certified erase** | NVMe Sanitize or full overwrite (NIST SP 800-88), sample verification, **PDF certificate with the workshop's name and logo**. System drive refused. |
| **Organise and search** | Sort by real type, duplicates skipped, search index, network sources (SMB, NFS, SFTP). |
| **Monitoring and reports** | CPU, RAM, temperatures with automatic pause; hex view; client report to print or save as PDF; CSV report with hashes. |

<!-- formats:debut -->
## All 420 file formats found by signature

Complete list, no shortcuts: every extension below is recognised by its signature, even after deletion, formatting or on a damaged disk. Files recovered with their name by the built-in engine (NTFS, FAT, exFAT, ext4, APFS…) are not limited to this list: any file type is recovered.

**Images** (63) : `.ai`, `.avif`, `.blp`, `.bmp`, `.bpg`, `.cin`, `.clip`, `.cpt`, `.cur`, `.dcm`, `.dcx`, `.dds`, `.dpx`, `.emf`, `.eps`, `.exr`, `.fits`, `.flif`, `.gif`, `.hdr`, `.heic`, `.icns`, `.ico`, `.j2k`, `.jb2`, `.jng`, `.jp2`, `.jpg`, `.jpm`, `.jpx`, `.jxl`, `.jxr`, `.ktx`, `.ktx2`, `.miff`, `.mj2`, `.mng`, `.pam`, `.pbm`, `.pcd`, `.pcx`, `.pdn`, `.pfm`, `.pgm`, `.pic`, `.png`, `.ppm`, `.psb`, `.psd`, `.psp`, `.qoi`, `.ras`, `.sgi`, `.svg`, `.tga`, `.tif`, `.vtf`, `.webp`, `.wmf`, `.wpg`, `.xar`, `.xcf`, `.xpm`

**Audio** (60) : `.aac`, `.ac3`, `.adx`, `.aiff`, `.amr`, `.ape`, `.au`, `.bcstm`, `.bcwav`, `.bfstm`, `.bfwav`, `.bnk`, `.brstm`, `.caf`, `.dff`, `.dsf`, `.dts`, `.eac3`, `.flac`, `.flp`, `.fsb`, `.gbs`, `.gsf`, `.hca`, `.it`, `.m4a`, `.med`, `.mid`, `.mmf`, `.mod`, `.mp3`, `.mpc`, `.mtm`, `.mus`, `.ofr`, `.ogg`, `.okt`, `.opus`, `.psf`, `.psf2`, `.qsf`, `.ra`, `.s3m`, `.shn`, `.sid`, `.snsf`, `.spc`, `.ssf`, `.tak`, `.tta`, `.usf`, `.vgm`, `.voc`, `.vqf`, `.w64`, `.wav`, `.wma`, `.wv`, `.xm`, `.xwb`

**Documents** (38) : `.chm`, `.djvu`, `.doc`, `.docm`, `.docx`, `.epub`, `.hlp`, `.indd`, `.lit`, `.mobi`, `.odf`, `.odg`, `.odp`, `.ods`, `.odt`, `.ole`, `.one`, `.onetoc2`, `.pdb`, `.pdf`, `.ppt`, `.pptm`, `.pptx`, `.ps`, `.qxd`, `.rtf`, `.sqlite`, `.tex`, `.vsd`, `.vsdx`, `.wal`, `.wpd`, `.wri`, `.xls`, `.xlsb`, `.xlsm`, `.xlsx`, `.xps`

**Games** (35) : `.adf`, `.bsp`, `.crt`, `.d64`, `.dem`, `.ess`, `.fos`, `.g64`, `.gb`, `.gba`, `.gbc`, `.gcm`, `.mcr`, `.md`, `.mpq`, `.n64`, `.nds`, `.nes`, `.nsp`, `.pak`, `.pck`, `.rpa`, `.sav`, `.stfs`, `.t64`, `.tap`, `.unity3d`, `.v64`, `.vpk`, `.wad`, `.wbfs`, `.wux`, `.xbe`, `.xex`, `.z64`

**Text and web pages** (35) : `.ass`, `.asx`, `.cue`, `.dae`, `.desktop`, `.enex`, `.fb2`, `.fodg`, `.fodp`, `.fods`, `.fodt`, `.gpx`, `.html`, `.ipynb`, `.kml`, `.lrc`, `.m3u`, `.m3u8`, `.mm`, `.nzb`, `.opml`, `.ovf`, `.pls`, `.rss`, `.sla`, `.smi`, `.smil`, `.srt`, `.ssa`, `.torrent`, `.vtt`, `.wpl`, `.xml`, `.xmp`, `.xspf`

**Videos** (33) : `.3gp`, `.avi`, `.bik`, `.bk2`, `.clpi`, `.dav`, `.flc`, `.fli`, `.flv`, `.ifo`, `.ivf`, `.lrv`, `.m2v`, `.m4v`, `.mkv`, `.mov`, `.mp4`, `.mpg`, `.mpls`, `.mts`, `.mxf`, `.nsv`, `.nut`, `.ogv`, `.r3d`, `.rm`, `.smk`, `.swf`, `.ts`, `.webm`, `.wmv`, `.wtv`, `.y4m`

**Archives** (29) : `.3mf`, `.7z`, `.Z`, `.a`, `.ace`, `.alz`, `.apk`, `.appx`, `.arj`, `.bz2`, `.cab`, `.cpio`, `.deb`, `.gz`, `.jar`, `.lz`, `.lz4`, `.lzh`, `.lzma`, `.lzo`, `.rar`, `.rpm`, `.sit`, `.tar`, `.tar.gz`, `.xz`, `.zip`, `.zoo`, `.zst`

**Programs** (23) : `.bat`, `.c`, `.class`, `.core`, `.crx`, `.cs`, `.dex`, `.dll`, `.dylib`, `.efi`, `.elf`, `.exe`, `.luac`, `.macho`, `.o`, `.php`, `.pl`, `.py`, `.sh`, `.sln`, `.so`, `.sys`, `.wasm`

**CAD and 3D** (22) : `.3dm`, `.3ds`, `.blend`, `.c4d`, `.catpart`, `.dwf`, `.dwg`, `.dxf`, `.fbx`, `.gcode`, `.glb`, `.ma`, `.mb`, `.mtl`, `.obj`, `.ply`, `.shp`, `.shx`, `.skp`, `.step`, `.stl`, `.wrl`

**RAW photos** (21) : `.3fr`, `.ari`, `.arw`, `.cine`, `.cr2`, `.cr3`, `.crw`, `.dcr`, `.dng`, `.erf`, `.iiq`, `.mef`, `.mrw`, `.nef`, `.orf`, `.pef`, `.raf`, `.rw2`, `.rwz`, `.srw`, `.x3f`

**Disk images** (15) : `.cramfs`, `.dmg`, `.e01`, `.esd`, `.hdd`, `.iso`, `.qcow`, `.qcow2`, `.squashfs`, `.vdi`, `.vhd`, `.vhdx`, `.vmdk`, `.vmx`, `.wim`

**E-mail** (11) : `.dbx`, `.eml`, `.ics`, `.mbox`, `.msf`, `.msg`, `.nk2`, `.nsf`, `.pst`, `.vcf`, `.wab`

**Fonts** (11) : `.afm`, `.bdf`, `.eot`, `.otf`, `.pcf`, `.pfb`, `.sfd`, `.ttc`, `.ttf`, `.woff`, `.woff2`

**Backups and keys** (9) : `.asc`, `.csr`, `.kdb`, `.kdbx`, `.mbdb`, `.pem`, `.plist`, `.ppk`, `.psafe3`

**Windows artefacts** (9) : `.dat`, `.dmp`, `.evt`, `.evtx`, `.inf`, `.lnk`, `.pf`, `.reg`, `.url`

**Databases** (6) : `.accdb`, `.db`, `.dbf`, `.edb`, `.mdb`, `.sql`

<!-- formats:fin -->

## Install

- **Windows 10/11**: download `Mosaik-Setup.exe`, run it and follow the installer (Program Files, shortcuts, uninstaller). Nothing else to install.

The Windows installer includes the runtime. To run from source, use Python 3.12, the version tested by the build. Raw disk access may require elevation. An image needs ordinary file-read permission.

## Recovery tutorial

1. **Preserve the source.** Stop using it and decline prompts to initialize, repair or format it. Prepare a different physical drive for the results.
2. **Open Home.** Choose the situation that matches yours or select a tool directly. Start with **Deleted files** for a stable drive and recent deletion. Check partitions before a **Deep scan** if a partition disappeared or was formatted. Consider creating a **Disk image** first if the drive is detected but unstable.
3. **Select the source.** Confirm the drive model and capacity, or enter the path to an image. For a missing partition, scan the whole drive or its image. **Advanced mode** provides method, format and read settings.
4. **Choose a destination and start.** Save to a different drive and follow progress in **Current task**.
5. **Verify the output.** Open a sample in its original applications and review the reported status. Keep the source, image and available output reports until the results have been checked.

The [recovery mini-wiki in French](docs/RECUPERATION.md) covers disk imaging, RAID, phones, results and troubleshooting.

On Linux, `sudo mosaik --cli /dev/sdb --sortie /media/external/recovery` starts a recovery to an external drive. First verify that `/dev/sdb` is the source and the destination is on another drive.

## Safety and limitations

- Recovery opens its source read-only. Save results to a different physical drive.
- The native interface listens on `127.0.0.1` and uses a session token for its operations.
- Cloning writes to the destination drive. Formatting and erasing require confirmation. Verify the destination before confirming.
- Success depends on the drive condition, encryption, TRIM and overwrites. For repeated clicking, disconnections or irreplaceable data, consider stopping and consulting a recovery specialist.

## Contribute

Tests: `pip install pillow pytest && python3 -m pytest tests`. Architecture: [CONTRIBUTING.md](CONTRIBUTING.md). History: [CHANGELOG.md](CHANGELOG.md).

Designed and developed by **Mehdy Sghaiar** — **[Pixel's ASBL](https://github.com/asblPixels)** (Boussu, Belgium). Fragmented-file scanning concept and beta testing: Stéphane Quain. MIT License.
