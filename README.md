<div align="center">

<img src="assets/mosaik-256.png" width="128" alt="Mosaïk logo">

# Mosaïk

### Data Recovery · Disk Acquisition · Diagnostics · Data Erasure

**Free · Open source · No subscription**

Windows 10/11 · French, English and Dutch interface

[Français](README.fr.md) · [Windows download](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik-Setup.exe) · [Changelog](CHANGELOG.md)

[![MIT License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Version](https://img.shields.io/github/v/release/asblPixels/Mosaik)](https://github.com/asblPixels/Mosaik/releases)
[![CI](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml/badge.svg)](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml)

</div>

---

## Overview

Mosaïk is an application for data recovery, storage acquisition, diagnostics and data erasure. It consolidates operations on disks, USB drives, memory cards, disk images and RAID sets within a single interface.

Recovery accesses its source in read-only mode. Cloning, formatting and erasure write to the target device.

**Roadmap (French):** planned work for versions 17 to 19 is in [docs/FEUILLE-DE-ROUTE.md](docs/FEUILLE-DE-ROUTE.md). The download link points to the latest published release; version-specific changes and restrictions are in the [changelog](CHANGELOG.md).

## Interface screenshots

Screenshots of Mosaïk 16.1.0 in French. The home screen groups tools by task; Advanced mode keeps the read-only status and analysis controls together.

<p align="center"><img src="docs/capture-accueil-16-1.png" width="100%" alt="Mosaïk 16.1.0 home screen, tools grouped by task"></p>
<p align="center"><img src="docs/capture-mode-avance-16-1.png" width="100%" alt="Mosaïk 16.1.0 Advanced mode, analysis controls and read-only status"></p>

## Core capabilities

| Area | Capabilities |
|---|---|
| **File recovery** | Deleted files, formatted devices, lost partitions and data that remains accessible on damaged storage. |
| **Formats** | Signature-search catalogue covering 420 formats. File-system recovery is not limited to this catalogue. |
| **Fragmented files** | Support for certain fragmented PNG, JPEG, Office/ZIP and GZIP files. |
| **Disk acquisition** | `.img` and `.img.gz` images, acquisition resume, sector maps and SHA-256/MD5 hashes. |
| **Partitions** | MBR/GPT analysis, lost-partition searches and repair operations on copies. |
| **RAID and NAS** | Virtual RAID 0, 1, 5, 6, 10 and JBOD reconstruction; Synology, QNAP and mdadm support. |
| **Encrypted volumes** | BitLocker, LUKS and VeraCrypt with a known unlock key. |
| **Diagnostics** | S.M.A.R.T. status, health indicators and resource monitoring. |
| **File repair** | Separate repaired copies for supported file structures. |
| **Cloning and preparation** | Disk-to-disk copying, image splitting and rejoining, formatting. |
| **Erasure** | NVMe Sanitize or full overwrite, sample verification and PDF reporting. |
| **Result management** | Tree view, filters, previews, file selection and copying. |

## Storage and volume compatibility

| Category | Stated support |
|---|---|
| **File systems with built-in recovery** | NTFS, FAT12/16/32, exFAT, ext2/3/4, XFS, Btrfs, F2FS, JFS, HFS, HFS+, MFS, APFS, UDF, ISO 9660 and iPod. |
| **Storage recognition** | More than 30 file systems and structures, including ReFS, ZFS, LVM and LUKS. Recognition does not imply full recovery support. |
| **Partition tables** | MBR and GPT. |
| **Acquisition images** | `.img` and `.img.gz`. |
| **Network sources** | SMB, NFS and SFTP. |
| **Phones and tablets** | Copying of accessible files on Android, iPhone and iPad. No deleted-file recovery or raw-memory access. |

RAID availability with missing members depends on the RAID level and remaining redundancy.

## File formats

The signature-search catalogue includes **420 formats** across 16 categories.

| Category | Count | Category | Count |
|---|---:|---|---:|
| Images | 63 | Audio | 60 |
| Documents | 38 | Games | 35 |
| Text and Web | 35 | Video | 33 |
| Archives | 29 | Programs | 23 |
| CAD and 3D | 22 | RAW photos | 21 |
| Disk images | 15 | Email | 11 |
| Fonts | 11 | Backups and keys | 9 |
| Windows artefacts | 9 | Databases | 6 |

The supported-format count does not constitute a recovery guarantee.

**File repair:** JPEG, PNG, MP4/MOV, Office/ODF, ZIP and PDF, subject to supported structures. Results are saved as separate copies.

## Interface and operation monitoring

- Home organized by tool, device and operation.
- Advanced view with settings grouped by area.
- Disk map, execution log and result list.
- Photo, audio, video and PDF previews.
- Tree view, filters and selective extraction.
- Photo organization by date or camera and identification of visually similar images.
- Hex view, byte-range selection and `.mosaik` sessions.
- CPU, memory and temperature monitoring with automatic pausing.
- Printable client reports, PDF exports and CSV reports with hashes.

## Erasure and traceability

| Item | Characteristics |
|---|---|
| **Operations** | NVMe Sanitize or full overwrite, depending on the device and available capabilities. |
| **Documentation reference** | NIST SP 800-88. |
| **Verification** | Sample verification. |
| **Output document** | PDF certificate customizable with the workshop’s name and logo. |
| **Restriction** | System-drive erasure refused. |
| **Confirmation** | Target validation before applicable operations. |

The certificate documents the operation performed. It does not constitute independent certification of compliance.

## Installation and operating conditions

**Windows 10/11:** download [Mosaik-Setup.exe](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik-Setup.exe) and run the installer. The runtime is included.

Raw disk access may require elevated privileges. Disk-image access requires file-read permissions.

Recovery results must be saved to another physical drive. Their availability and integrity depend on factors including device condition, overwrites, encryption and TRIM.

## Documentation and license

[Recovery guide — French](docs/RECUPERATION.md) · [Full changelog](CHANGELOG.md) · [MIT License](LICENSE)

Design and development: **Mehdy Sghaiar — [Pixel’s ASBL](https://github.com/asblPixels)**, Boussu, Belgium.

Fragmented-file scanning concept and beta testing: **Stéphane Quain**.
