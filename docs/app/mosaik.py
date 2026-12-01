#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Mosaïk — récupérateur visuel de fichiers pour disques endommagés ou fragmentés.
Pixel's ASBL — https://www.asblpixels.be

Aucune dépendance : uniquement la bibliothèque standard de Python 3 (>= 3.8).
Fonctionne sur toutes les distributions Linux et sur Windows 10/11.
L'interface s'ouvre dans le navigateur web (serveur local accessible uniquement depuis cette machine).

Principe de sécurité : le disque source n'est JAMAIS écrit. Il est ouvert en
lecture seule ; les fichiers retrouvés sont enregistrés ailleurs.
"""

import argparse
import datetime
import json
import os
import re
import secrets
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "4.2.0"
APP = "Mosaïk"
HERE = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.realpath(__file__))  # exe PyInstaller

SECTOR = 512
WINDOWS = os.name == "nt"
WEB = sys.platform == "emscripten"      # version en ligne (Pyodide, dans le navigateur)


# ═════════════════════════════════════════════════════════════════════════════
#  Couche plateforme : Linux et Windows
# ═════════════════════════════════════════════════════════════════════════════

def is_admin():
    if WINDOWS:
        import ctypes
        from ctypes import wintypes
        elevated = wintypes.DWORD()
        size = wintypes.DWORD()
        # GetCurrentProcessToken() is the Windows pseudo-handle -4.
        if ctypes.windll.advapi32.GetTokenInformation(
                ctypes.c_void_p(-4), 20, ctypes.byref(elevated),
                ctypes.sizeof(elevated), ctypes.byref(size)):  # TokenElevation
            return bool(elevated.value)
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    return os.geteuid() == 0


_PREAD_LOCK = threading.Lock()


def pread(fd, n, off):
    """Lecture à une position donnée. Sous Windows, les disques bruts exigent
    des lectures alignées sur le secteur : on aligne puis on découpe."""
    if not WINDOWS and hasattr(os, "pread"):
        return os.pread(fd, n, off)
    if not WINDOWS:
        with _PREAD_LOCK:
            os.lseek(fd, off, os.SEEK_SET)
            return os.read(fd, n)
    a = off - (off % SECTOR)
    end = off + n
    b = end + (-end % SECTOR)
    with _PREAD_LOCK:
        os.lseek(fd, a, os.SEEK_SET)
        data = os.read(fd, b - a)
    return data[off - a:off - a + n]


def device_size(fd, path):
    """Taille d'un disque, d'une partition ou d'une image."""
    if WINDOWS and path.startswith("\\\\.\\"):
        import ctypes
        import msvcrt
        from ctypes import wintypes
        handle = msvcrt.get_osfhandle(fd)
        length = ctypes.c_longlong(0)
        ret = wintypes.DWORD(0)
        IOCTL_DISK_GET_LENGTH_INFO = 0x7405C
        ok = ctypes.windll.kernel32.DeviceIoControl(
            wintypes.HANDLE(handle), IOCTL_DISK_GET_LENGTH_INFO, None, 0,
            ctypes.byref(length), ctypes.sizeof(length), ctypes.byref(ret), None)
        if ok:
            return length.value
    return os.lseek(fd, 0, os.SEEK_END)


def powershell_json(cmd):
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            cmd + " | ConvertTo-Json -Compress"],
                           capture_output=True, text=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        data = json.loads(r.stdout or "[]")
        return data if isinstance(data, list) else [data]
    except Exception:
        return []


def list_devices_windows():
    devs = []
    disks = powershell_json("Get-CimInstance Win32_DiskDrive | Select-Object Index,Model,Size,InterfaceType,MediaType")
    parts = powershell_json("Get-Partition | Where-Object DriveLetter | Select-Object DiskNumber,DriveLetter,Size")
    vols = {str(v.get("DriveLetter")): v for v in powershell_json(
        "Get-Volume | Where-Object DriveLetter | Select-Object DriveLetter,FileSystemLabel,FileSystem")}
    sysdrive = (os.environ.get("SystemDrive") or "C:")[0].upper()
    for d in sorted(disks, key=lambda x: x.get("Index", 0)):
        idx = d.get("Index")
        iface = (d.get("InterfaceType") or "").lower()
        devs.append({"path": "\\\\.\\PhysicalDrive%s" % idx, "name": "PhysicalDrive%s" % idx, "type": "disk",
                     "size": int(d.get("Size") or 0), "model": (d.get("Model") or "").strip(),
                     "fs": "", "label": "", "mount": "", "parent": "",
                     "removable": "removable" in (d.get("MediaType") or "").lower() or iface == "usb",
                     "tran": iface})
        for p in parts:
            if p.get("DiskNumber") != idx:
                continue
            letter = str(p.get("DriveLetter"))
            v = vols.get(letter, {})
            devs.append({"path": "\\\\.\\%s:" % letter, "name": letter + ":", "type": "part",
                         "size": int(p.get("Size") or 0), "model": "", "fs": (v.get("FileSystem") or "").lower(),
                         "label": (v.get("FileSystemLabel") or "") or (letter + ":"),
                         "mount": letter + ":\\" + (" (système)" if letter.upper() == sysdrive else ""),
                         "removable": False, "tran": "", "parent": "PhysicalDrive%s" % idx})
    return devs


def windows_disk_of(path):
    """Numéro du disque physique qui porte la lettre de lecteur d'un chemin."""
    drive = os.path.splitdrive(os.path.abspath(path))[0].rstrip(":\\")[-1:]
    if not drive:
        return None
    r = powershell_json("Get-Partition -DriveLetter %s | Select-Object DiskNumber" % drive)
    return r[0].get("DiskNumber") if r else None
MAP_CELLS = 2400            # nombre de cases de la mosaïque
READ_CHUNK = 4 * 1024 * 1024
SCAN_CHUNK = 16 * 1024 * 1024    # lecture séquentielle par gros blocs (débit maximal)

# États des cases de la mosaïque (priorité croissante)
C_UNREAD, C_EMPTY, C_DATA = "0", "1", "2"
C_IMAGE, C_DOC, C_AUDIO, C_VIDEO, C_ARCH = "4", "5", "6", "7", "8"
C_FRAG, C_BAD = "9", "3"
PRIORITY = {C_UNREAD: 0, C_EMPTY: 1, C_DATA: 2, C_IMAGE: 5, C_DOC: 5, C_AUDIO: 5,
            C_VIDEO: 5, C_ARCH: 5, C_FRAG: 8, C_BAD: 9}

CATEGORY = {
    "jpg": ("Images", C_IMAGE), "png": ("Images", C_IMAGE), "gif": ("Images", C_IMAGE),
    "bmp": ("Images", C_IMAGE), "webp": ("Images", C_IMAGE), "heic": ("Images", C_IMAGE),
    "pdf": ("Documents", C_DOC), "docx": ("Documents", C_DOC), "xlsx": ("Documents", C_DOC),
    "pptx": ("Documents", C_DOC), "odt": ("Documents", C_DOC), "ods": ("Documents", C_DOC),
    "odp": ("Documents", C_DOC), "epub": ("Documents", C_DOC), "sqlite": ("Documents", C_DOC),
    "mp3": ("Audio", C_AUDIO), "wav": ("Audio", C_AUDIO), "m4a": ("Audio", C_AUDIO),
    "mp4": ("Vidéos", C_VIDEO), "mov": ("Vidéos", C_VIDEO), "avi": ("Vidéos", C_VIDEO),
    "3gp": ("Vidéos", C_VIDEO), "zip": ("Archives", C_ARCH), "jar": ("Archives", C_ARCH),
    "apk": ("Archives", C_ARCH),
    # 4.0
    "tif": ("Images", C_IMAGE), "psd": ("Images", C_IMAGE), "psb": ("Images", C_IMAGE),
    "avif": ("Images", C_IMAGE), "cr2": ("Photos RAW", C_IMAGE), "cr3": ("Photos RAW", C_IMAGE),
    "nef": ("Photos RAW", C_IMAGE), "arw": ("Photos RAW", C_IMAGE), "dng": ("Photos RAW", C_IMAGE),
    "orf": ("Photos RAW", C_IMAGE), "rw2": ("Photos RAW", C_IMAGE), "pef": ("Photos RAW", C_IMAGE),
    "srw": ("Photos RAW", C_IMAGE), "raf": ("Photos RAW", C_IMAGE), "3fr": ("Photos RAW", C_IMAGE),
    "dcr": ("Photos RAW", C_IMAGE), "mef": ("Photos RAW", C_IMAGE), "erf": ("Photos RAW", C_IMAGE),
    "doc": ("Documents", C_DOC), "xls": ("Documents", C_DOC), "ppt": ("Documents", C_DOC),
    "vsd": ("Documents", C_DOC), "ole": ("Documents", C_DOC), "rtf": ("Documents", C_DOC),
    "msg": ("Mails", C_DOC), "pst": ("Mails", C_DOC),
    "7z": ("Archives", C_ARCH), "rar": ("Archives", C_ARCH), "gz": ("Archives", C_ARCH),
    "tar.gz": ("Archives", C_ARCH), "bz2": ("Archives", C_ARCH), "xz": ("Archives", C_ARCH),
    "ogg": ("Audio", C_AUDIO), "opus": ("Audio", C_AUDIO), "flac": ("Audio", C_AUDIO),
    "aiff": ("Audio", C_AUDIO), "wma": ("Audio", C_AUDIO),
    "wmv": ("Vidéos", C_VIDEO), "flv": ("Vidéos", C_VIDEO), "mkv": ("Vidéos", C_VIDEO),
    "webm": ("Vidéos", C_VIDEO), "ogv": ("Vidéos", C_VIDEO), "m4v": ("Vidéos", C_VIDEO),
}

# Familles proposées à l'utilisateur -> carveurs
FAMILIES = {
    "jpg": "Photos JPEG", "png": "Images PNG", "gif": "Images GIF", "bmp": "Images BMP",
    "pdf": "PDF", "zip": "Office / LibreOffice / ZIP", "riff": "WAV / AVI / WEBP",
    "mp4": "Vidéos MP4 / MOV / M4A / HEIC / AVIF / CR3", "mp3": "Musique MP3", "sqlite": "Bases SQLite",
    "tiff": "TIFF et photos RAW (CR2, NEF, ARW, DNG, ORF, RW2, PEF)", "raf": "Photos RAW Fujifilm (RAF)",
    "psd": "Photoshop (PSD / PSB)", "ole": "Office 97-2003 (DOC, XLS, PPT) et mails MSG", "rtf": "Texte RTF",
    "pst": "Boîtes Outlook (PST / OST)", "sevenz": "Archives 7-Zip", "rar": "Archives RAR",
    "gz": "Archives GZIP / TAR.GZ", "bz2": "Archives BZIP2", "xz": "Archives XZ",
    "ogg": "Ogg (Vorbis, Opus, Theora)", "flac": "Musique FLAC", "asf": "WMV / WMA",
    "flv": "Vidéos FLV", "mkv": "Vidéos MKV / WebM", "aiff": "Audio AIFF",
}

# Regroupement des familles dans l'interface (ordre d'affichage)
FAMILY_GROUPS = [
    ("Photos et images", ["jpg", "png", "gif", "bmp", "tiff", "raf", "psd"]),
    ("Vidéos", ["mp4", "riff", "mkv", "asf", "flv"]),
    ("Musique et audio", ["mp3", "flac", "ogg", "aiff"]),
    ("Documents", ["pdf", "zip", "ole", "rtf", "sqlite"]),
    ("Mails", ["pst"]),
    ("Archives", ["sevenz", "rar", "gz", "bz2", "xz"]),
]


# ═════════════════════════════════════════════════════════════════════════════
#  Lecture de la source (lecture seule, tolérante aux secteurs illisibles)
# ═════════════════════════════════════════════════════════════════════════════

class Source:
    """Disque, partition ou image, ouvert en lecture seule."""

    BLOCK = 1024 * 1024

    def __init__(self, path, on_bad=None):
        self.path = path
        self.gz = None
        if path.lower().endswith(".gz") and os.path.exists(path + ".idx"):
            from turbo.imager import GzImage          # image compressée par Mosaïk (accès direct)
            self.gz = GzImage(path)
            self.fd = None
            self.size = self.gz.size
        else:
            self.fd = os.open(path, os.O_RDONLY | getattr(os, "O_LARGEFILE", 0) | getattr(os, "O_BINARY", 0))
            self.size = device_size(self.fd, path)
        if self.size <= 0:
            raise ValueError("Source vide ou taille inconnue : " + path)
        self.on_bad = on_bad
        self._cache = {}
        self._order = []
        self._lock = threading.Lock()
        self.bad_sectors = 0
        self.bad_units = set()
        self.consec_bad = 0
        self.skip_left = 0

    def close(self):
        if self.gz:
            self.gz.close()
            return
        try:
            os.close(self.fd)
        except OSError:
            pass

    def _pread(self, n, off):
        if self.gz:
            return self.gz.read(off, n)
        return pread(self.fd, n, off)

    BAD_UNIT = 64 * 1024

    def _mark_bad(self, k):
        u = self.BAD_UNIT
        self.bad_units.add(k)
        self.bad_sectors += u // SECTOR
        if self.on_bad:
            self.on_bad(k * u, u)

    def _is_bad(self, off, n):
        u = self.BAD_UNIT
        return any(k in self.bad_units for k in range(off // u, (off + n - 1) // u + 1))

    def _raw(self, off, n):
        """Lit n octets. Zone illisible : remplie de zéros et mémorisée, sans
        relire secteur par secteur (sur un disque abîmé, chaque secteur
        défectueux peut bloquer plusieurs secondes)."""
        if not self.bad_units or not self._is_bad(off, n):
            try:
                b = self._pread(n, off)
                return b if len(b) == n else b + bytes(n - len(b))
            except OSError:
                pass
        u = self.BAD_UNIT
        out = bytearray()
        pos, end = off, off + n
        while pos < end:
            k = pos // u
            step = min((k + 1) * u, end) - pos
            b = None
            if k not in self.bad_units:
                if self.skip_left > 0:
                    # échecs en série : on saute sans lire (méthode ddrescue)
                    self.skip_left -= 1
                    self._mark_bad(k)
                else:
                    try:
                        b = self._pread(step, pos)
                        self.consec_bad = 0
                    except OSError:
                        self._mark_bad(k)
                        self.consec_bad += 1
                        if self.consec_bad >= 3:
                            self.skip_left = min(2 ** (self.consec_bad - 2), 1024)
            if not b:
                b = bytes(step)
            elif len(b) < step:
                b = b + bytes(step - len(b))
            out += b
            pos += step
        return bytes(out)

    def _block(self, idx):
        with self._lock:
            b = self._cache.get(idx)
            if b is not None:
                return b
        b = self._raw(idx * self.BLOCK, min(self.BLOCK, max(0, self.size - idx * self.BLOCK)))
        with self._lock:
            self._cache[idx] = b
            self._order.append(idx)
            if len(self._order) > 48:
                self._cache.pop(self._order.pop(0), None)
        return b

    def read(self, off, n):
        if off < 0 or n <= 0 or off >= self.size:
            return b""
        n = min(n, self.size - off)
        if n > 8 * self.BLOCK:
            return self._raw(off, n)
        out = []
        while n > 0:
            idx, rel = divmod(off, self.BLOCK)
            blk = self._block(idx)
            piece = blk[rel:rel + n]
            if not piece:
                break
            out.append(piece)
            off += len(piece)
            n -= len(piece)
        return b"".join(out)


class Layout:
    """Fichier vu comme une suite de fragments physiques (le dernier est ouvert)."""

    def __init__(self, src, start, limit):
        self.src = src
        self.frags = [[start, None]]
        self.limit = limit          # taille logique maximale

    def copy(self):
        lay = Layout(self.src, 0, self.limit)
        lay.frags = [f[:] for f in self.frags]
        return lay

    def _locate(self, lo):
        base = 0
        for i, (ps, ln) in enumerate(self.frags):
            if ln is None or lo < base + ln:
                return i, ps + (lo - base), base
            base += ln
        return None, None, None

    def phys(self, lo):
        return self._locate(lo)[1]

    def read(self, lo, n):
        out = []
        while n > 0:
            i, p, base = self._locate(lo)
            if i is None:
                break
            ln = self.frags[i][1]
            take = n if ln is None else min(n, base + ln - lo)
            b = self.src.read(p, take)
            if not b:
                break
            out.append(b)
            lo += len(b)
            n -= len(b)
            if len(b) < take:
                break
        return b"".join(out)

    def split(self, cut_phys, resume_phys):
        """Ferme le dernier fragment en cut_phys et reprend en resume_phys."""
        last = self.frags[-1]
        last[1] = cut_phys - last[0]
        self.frags.append([resume_phys, None])

    def finish(self, logical_size):
        base = sum(f[1] for f in self.frags[:-1])
        self.frags[-1][1] = max(0, logical_size - base)
        return [(a, b) for a, b in self.frags if b > 0]

    def open_start(self):
        return self.frags[-1][0]

    def logical_of_phys_in_last(self, p):
        base = sum(f[1] for f in self.frags[:-1])
        return base + (p - self.frags[-1][0])


class Carved:
    def __init__(self, ext, frags, status, note=""):
        self.ext = ext
        self.frags = frags          # [(offset, longueur), ...]
        self.status = status        # "complet" | "reconstruit" | "partiel"
        self.note = note
        self.tail = b""            # octets ajoutés en fin (ex. FFD9 pour un JPEG partiel)

    @property
    def size(self):
        return sum(l for _, l in self.frags) + len(self.tail)


# ═════════════════════════════════════════════════════════════════════════════
#  Recherche de fragments (gap carving)
# ═════════════════════════════════════════════════════════════════════════════

class GapSearch:
    """Quand un fichier « casse » (CRC faux, structure invalide), on suppose
    qu'il continue plus loin sur le disque, à une frontière de cluster.
    On essaie chaque point de coupure possible et chaque saut possible ;
    une vérification forte (CRC, décompression, structure) valide le recollage."""

    def __init__(self, cluster=4096, max_gap_clusters=1024, max_frags=8, budget=2.0):
        self.cs = cluster
        self.max_gap = max_gap_clusters
        self.max_frags = max_frags
        self.budget = budget        # secondes maximum par recherche

    def boundaries(self, lay, p_from, p_to):
        start = lay.open_start()
        c = ((max(p_from, start + 1) + self.cs - 1) // self.cs) * self.cs
        out = []
        while c <= p_to and len(out) < 64:
            if c > start:
                out.append(c)
            c += self.cs
        return out

    def search(self, lay, p_from, p_to, check, stop=None):
        """check(layout_essai) -> bool. Renvoie la layout recollée ou None."""
        if len(lay.frags) >= self.max_frags:
            return None
        deadline = time.monotonic() + self.budget
        for c in reversed(self.boundaries(lay, p_from, p_to)):
            for g in range(1, self.max_gap + 1):
                if (stop and stop()) or (g & 31 == 0 and time.monotonic() > deadline):
                    return None
                resume = c + g * self.cs
                if resume >= lay.src.size:
                    break
                trial = lay.copy()
                trial.split(c, resume)
                try:
                    if check(trial):
                        return trial
                except Exception:
                    pass
        return None


# ═════════════════════════════════════════════════════════════════════════════
#  Carveurs (un par format)
# ═════════════════════════════════════════════════════════════════════════════

def u16be(b, o=0): return struct.unpack_from(">H", b, o)[0]
def u32be(b, o=0): return struct.unpack_from(">I", b, o)[0]
def u16le(b, o=0): return struct.unpack_from("<H", b, o)[0]
def u32le(b, o=0): return struct.unpack_from("<I", b, o)[0]


HEADER_SIGS = [b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"%PDF-",
               b"PK\x03\x04", b"RIFF", b"ID3", b"SQLite format 3\x00", b"8BPS\x00",
               b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07", b"OggS\x00\x02",
               b"fLaC\x00", b"FUJIFILMCCD-RAW", b"!BDN", b"\xfd7zXZ\x00", b"{\\rtf1"]


def looks_like_header(b):
    if len(b) >= 8 and b[4:8] == b"ftyp":
        return True
    return any(b.startswith(s) for s in HEADER_SIGS)


class Carvers:
    def __init__(self, src, gaps, stop=None):
        self.src = src
        self.gaps = gaps
        self.stop = stop

    # ── PNG : chaque bloc a un CRC → reconstruction fiable ──────────────────
    def png(self, off):
        lay = Layout(self.src, off, 256 * 1024 * 1024)
        if lay.read(0, 8) != b"\x89PNG\r\n\x1a\n":
            return None
        lo, rebuilt, first = 8, False, True

        def chunk_ok(l, at):
            h = l.read(at, 8)
            if len(h) < 8:
                return None
            n, t = u32be(h), h[4:8]
            if n > 64 * 1024 * 1024 or not t.isalpha():
                return None
            body = l.read(at + 4, n + 8)
            if len(body) < n + 8:
                return None
            if zlib.crc32(body[:-4]) & 0xffffffff != u32be(body, n + 4):
                return None
            return n, t

        while lo < lay.limit:
            r = chunk_ok(lay, lo)
            if r is None:
                if first:
                    return None     # IHDR invalide : faux positif
                p0 = lay.phys(lo)
                h = lay.read(lo, 8)
                n = u32be(h) if len(h) == 8 and u32be(h) < 64 * 1024 * 1024 else 0
                at = lo
                new = self.gaps.search(lay, p0, p0 + 12 + n,
                                       lambda t: chunk_ok(t, at) is not None, self.stop)
                if new is None:
                    return Carved("png", lay.finish(lo), "partiel", "fragment manquant") if lo > 64 else None
                lay, rebuilt = new, True
                continue
            n, t = r
            if first and t != b"IHDR":
                return None
            first = False
            lo += 12 + n
            if t == b"IEND":
                return Carved("png", lay.finish(lo), "reconstruit" if rebuilt else "complet")
        return None

    # ── JPEG : pas de CRC → validation structurelle + marqueurs RST ─────────
    @staticmethod
    def _entropy_valid(data, expect_rst):
        """Vérifie qu'un bloc ressemble à des données JPEG compressées."""
        if not data or data.count(0) > len(data) * 0.6 or looks_like_header(data[:16]):
            return False
        # Les données JPEG compressées contiennent un « FF 00 » (octet d'échappement)
        # environ tous les 256 octets ; des données quelconques presque jamais.
        end = data.find(b"\xff\xd9")
        span = data if end == -1 else data[:end]
        if (len(span) >= 2048 or end != -1) and span.count(b"\xff\x00") < len(span) // 4096 + 1:
            return False
        i = data.find(b"\xff")
        rst = expect_rst
        while i != -1 and i + 1 < len(data):
            m = data[i + 1]
            if m in (0x00, 0xff):
                pass
            elif 0xd0 <= m <= 0xd7:
                if rst is not None and m != rst:
                    return False
                rst = 0xd0 + ((m - 0xd0 + 1) % 8)
            elif m == 0xd9:
                return i > 256      # fin d'image plausible
            else:
                return False        # marqueur impossible dans des données compressées
            i = data.find(b"\xff", i + 2)
        return True

    def jpg(self, off):
        lay = Layout(self.src, off, 128 * 1024 * 1024)
        if lay.read(0, 3) != b"\xff\xd8\xff":
            return None
        lo, rebuilt, uses_rst, next_rst, seen_sos = 2, False, False, None, False
        cs = self.gaps.cs
        while lo < lay.limit:
            if self.stop and self.stop():
                return None
            h = lay.read(lo, 4)
            if len(h) < 2 or h[0] != 0xff:
                return None if not seen_sos else Carved("jpg", lay.finish(lo), "partiel")
            m = h[1]
            if m == 0xff:
                lo += 1
                continue
            if m == 0xd9:
                return Carved("jpg", lay.finish(lo + 2), "reconstruit" if rebuilt else "complet")
            if 0xd0 <= m <= 0xd7 or m == 0x01:
                lo += 2
                continue
            if len(h) < 4:
                return None
            seglen = u16be(h, 2)
            if seglen < 2 or not (0xc0 <= m <= 0xfe):
                return None if not seen_sos else Carved("jpg", lay.finish(lo), "partiel")
            if m == 0xdd:
                uses_rst = True
            lo += 2 + seglen
            if m != 0xda:
                continue
            seen_sos = True
            next_rst = 0xd0 if uses_rst else None
            # ── données compressées : on avance par blocs ──
            while True:
                if self.stop and self.stop():
                    return None
                p = lay.phys(lo)
                block = lay.read(lo, 64 * 1024)
                if len(block) < 2:
                    return Carved("jpg", lay.finish(lo), "partiel")
                brk, i, end_marker = None, 0, None
                # cluster commençant par un autre en-tête → cassure
                c = ((p + cs - 1) // cs) * cs
                while c < p + len(block):
                    rel = c - p
                    cl = block[rel:rel + cs]
                    if looks_like_header(cl[:16]) or (len(cl) == cs and cl.count(0) == cs):
                        brk = rel
                        break
                    c += cs
                scan_end = brk if brk is not None else len(block) - 1
                i = block.find(b"\xff", 0, scan_end)
                while i != -1 and i < scan_end:
                    mk = block[i + 1]
                    if mk in (0x00, 0xff):
                        pass
                    elif 0xd0 <= mk <= 0xd7:
                        if next_rst is not None:
                            if mk != next_rst:
                                brk = i
                                break
                            next_rst = 0xd0 + ((mk - 0xd0 + 1) % 8)
                    elif mk == 0xd9 or mk in (0xc4, 0xda, 0xdd, 0xdb, 0xfe) or 0xe0 <= mk <= 0xef:
                        end_marker = i
                        break
                    else:
                        brk = i
                        break
                    i = block.find(b"\xff", i + 2, scan_end)
                if end_marker is not None:
                    lo += end_marker
                    break
                if brk is None:
                    lo += max(1, scan_end)
                    continue
                # cassure détectée → recherche du fragment suivant
                pbrk = p + brk
                exp = next_rst

                def check(t, cut_lo=None):
                    resume = t.frags[-1][0]
                    data = self.src.read(resume, 2 * cs)
                    return self._entropy_valid(data, exp if uses_rst else None)

                fc = (pbrk // cs) * cs
                new = self.gaps.search(lay, fc, fc, check, self.stop) if fc > lay.open_start() else None
                if new is None:
                    cut = (pbrk // cs) * cs if pbrk // cs * cs > lay.open_start() else pbrk
                    res = Carved("jpg", lay.finish(lay.logical_of_phys_in_last(cut)), "partiel",
                                 "fin manquante, image complétée")
                    res.tail = b"\xff\xd9"
                    return res
                lay, rebuilt = new, True
                lo = lay.logical_of_phys_in_last(lay.frags[-1][0])
        return None

    # ── GIF ─────────────────────────────────────────────────────────────────
    def gif(self, off):
        s = self.src
        h = s.read(off, 13)
        if len(h) < 13 or h[:6] not in (b"GIF87a", b"GIF89a"):
            return None
        w, hh = u16le(h, 6), u16le(h, 8)
        if not w or not hh:
            return None
        p = off + 13
        if h[10] & 0x80:
            p += 3 * (2 << (h[10] & 7))
        limit = off + 64 * 1024 * 1024
        while p < limit:
            b = s.read(p, 1)
            if not b:
                return None
            t = b[0]
            if t == 0x3b:
                return Carved("gif", [(off, p + 1 - off)], "complet")
            if t == 0x21:
                p += 2
            elif t == 0x2c:
                d = s.read(p, 10)
                if len(d) < 10:
                    return None
                p += 10
                if d[9] & 0x80:
                    p += 3 * (2 << (d[9] & 7))
                p += 1  # taille de code LZW
            else:
                return Carved("gif", [(off, p - off)], "partiel") if p - off > 1024 else None
            while True:  # sous-blocs
                n = s.read(p, 1)
                if not n:
                    return None
                p += 1 + n[0]
                if n[0] == 0:
                    break
        return None

    # ── BMP ─────────────────────────────────────────────────────────────────
    def bmp(self, off):
        h = self.src.read(off, 30)
        if len(h) < 30 or h[:2] != b"BM":
            return None
        size, res, data_off, dib = u32le(h, 2), u32le(h, 6), u32le(h, 10), u32le(h, 14)
        if res != 0 or dib not in (12, 40, 52, 56, 108, 124) or not (54 <= size <= 300 * 1024 * 1024):
            return None
        if not (14 + dib <= data_off < size):
            return None
        bpp = u16le(h, 28)
        if bpp not in (1, 4, 8, 16, 24, 32):
            return None
        return Carved("bmp", [(off, size)], "complet")

    # ── PDF ─────────────────────────────────────────────────────────────────
    def pdf(self, off):
        s = self.src
        if s.read(off, 5) != b"%PDF-":
            return None
        p, limit, end = off, off + 96 * 1024 * 1024, None
        while p < limit:
            blk = s.read(p, 1024 * 1024)
            if not blk:
                break
            i = blk.find(b"%%EOF")
            if i != -1:
                end = p + i + 5
                # mise à jour incrémentale juste après ?
                nxt = s.read(end, 4096)
                j = nxt.find(b"%%EOF")
                if j != -1 and (b"xref" in nxt[:j] or b" obj" in nxt[:j]):
                    p = end
                    continue
                tail = s.read(end, 2)            # un seul saut de ligne final, pas plus
                end += 2 if tail == b"\r\n" else 1 if tail[:1] in (b"\n", b"\r") else 0
                return Carved("pdf", [(off, end - off)], "complet")
            if (b"%PDF-" in blk[8:] and p > off) or len(blk) < 1024 * 1024:
                break
            p += len(blk) - 8
        if end:
            return Carved("pdf", [(off, end - off)], "complet")
        return None

    # ── ZIP / DOCX / XLSX / ODT… : CRC par entrée → reconstruction fiable ───
    def zip(self, off):
        lay = Layout(self.src, off, 2 * 1024 * 1024 * 1024)
        lo, names, rebuilt, n_entries = 0, [], False, 0

        def entry(l, at):
            h = l.read(at, 30)
            if len(h) < 30 or h[:4] != b"PK\x03\x04":
                return None
            flags, method = u16le(h, 6), u16le(h, 8)
            crc, csize, usize = u32le(h, 14), u32le(h, 18), u32le(h, 22)
            nlen, xlen = u16le(h, 26), u16le(h, 28)
            if nlen > 1024 or (flags & 8 and csize == 0):
                return None
            name = l.read(at + 30, nlen)
            data_at = at + 30 + nlen + xlen
            return flags, method, crc, csize, usize, name, data_at

        def data_ok(l, e):
            flags, method, crc, csize, usize, name, data_at = e
            if csize > 512 * 1024 * 1024:
                return False
            if method == 0:
                d = l.read(data_at, csize)
                return len(d) == csize and zlib.crc32(d) & 0xffffffff == crc
            if method == 8:
                dec, c, pos, got = zlib.decompressobj(-15), 0, 0, 0
                while pos < csize:
                    piece = l.read(data_at + pos, min(65536, csize - pos))
                    if not piece:
                        return False
                    try:
                        out = dec.decompress(piece)
                    except zlib.error:
                        return False
                    c = zlib.crc32(out, c)
                    got += len(out)
                    pos += len(piece)
                out = dec.flush()
                c = zlib.crc32(out, c)
                got += len(out)
                return (c & 0xffffffff) == crc and got == usize
            return True  # méthode inconnue : pas de vérification

        while True:
            if self.stop and self.stop():
                return None
            sig = lay.read(lo, 4)
            if sig == b"PK\x03\x04":
                e = entry(lay, lo)
                if e is None:
                    break
                if not data_ok(lay, e):
                    if n_entries == 0 and len(lay.frags) == 1 and e[3] > 64 * 1024 * 1024:
                        return None
                    new = self._zip_gap(lay, e)
                    if new is None:
                        if n_entries == 0:
                            return None
                        return Carved(self._zip_ext(names), lay.finish(lo), "partiel", "archive incomplète")
                    lay, rebuilt = new, True
                    continue
                names.append(e[5])
                n_entries += 1
                lo = e[6] + e[3]
                if e[0] & 8:  # descripteur de données
                    d = lay.read(lo, 4)
                    lo += 16 if d == b"PK\x07\x08" else 12
            elif sig == b"PK\x01\x02":
                h = lay.read(lo, 46)
                if len(h) < 46:
                    break
                lo += 46 + u16le(h, 28) + u16le(h, 30) + u16le(h, 32)
            elif sig == b"PK\x05\x06":
                h = lay.read(lo, 22)
                lo += 22 + (u16le(h, 20) if len(h) == 22 else 0)
                return Carved(self._zip_ext(names), lay.finish(lo), "reconstruit" if rebuilt else "complet")
            else:
                if n_entries == 0:
                    return None
                at = lo
                new = self.gaps.search(lay, lay.phys(at), lay.phys(at) + 4,
                                       lambda t: t.read(at, 4) in (b"PK\x01\x02", b"PK\x05\x06", b"PK\x03\x04"),
                                       self.stop)
                if new is None:
                    return Carved(self._zip_ext(names), lay.finish(lo), "partiel", "archive incomplète")
                lay, rebuilt = new, True
        return None

    def _zip_gap(self, lay, e):
        """Recolle une entrée ZIP fragmentée : on garde l'état du décompresseur
        à la coupure, puis on essaie chaque suite possible (échec rapide)."""
        flags, method, crc, csize, usize, name, data_at = e
        if method not in (0, 8) or len(lay.frags) >= self.gaps.max_frags:
            return None
        cs = self.gaps.cs
        # 1) où la décompression échoue-t-elle ?
        err_lo, pos = data_at + csize, 0
        if method == 8:
            d = zlib.decompressobj(-15)
            while pos < csize:
                piece = lay.read(data_at + pos, min(4096, csize - pos))
                if not piece:
                    break
                try:
                    d.decompress(piece)
                except zlib.error:
                    err_lo = data_at + pos + len(piece)
                    break
                pos += len(piece)
                if d.eof and pos < csize:      # fin de flux prématurée = données étrangères
                    err_lo = data_at + pos
                    break
        p_err = lay.phys(min(err_lo, data_at + csize))
        deadline = time.monotonic() + self.gaps.budget
        p_start = lay.phys(data_at)
        for c in reversed(self.gaps.boundaries(lay, max(p_start + 1, p_err - 64 * cs), p_err)):
            lc = lay.logical_of_phys_in_last(c)
            first = lay.read(data_at, lc - data_at)
            dec = zlib.decompressobj(-15) if method == 8 else None
            try:
                out = dec.decompress(first) if dec else first
            except zlib.error:
                continue
            c0, got0 = zlib.crc32(out), len(out)
            rest = csize - (lc - data_at)
            for g in range(1, self.gaps.max_gap + 1):
                if (self.stop and self.stop()) or (g & 31 == 0 and time.monotonic() > deadline):
                    return None
                resume = c + g * cs
                if resume + rest > self.src.size:
                    break
                d2 = dec.copy() if dec else None
                c1, got, p, ok = c0, got0, 0, True
                while p < rest:
                    piece = self.src.read(resume + p, min(4096, rest - p))
                    try:
                        o = d2.decompress(piece) if d2 else piece
                    except zlib.error:
                        ok = False
                        break
                    c1 = zlib.crc32(o, c1)
                    got += len(o)
                    p += len(piece)
                if not ok:
                    continue
                if d2:
                    o = d2.flush()
                    c1, got = zlib.crc32(o, c1), got + len(o)
                if (c1 & 0xffffffff) == crc and got == usize:
                    t = lay.copy()
                    t.split(c, resume)
                    return t
        return None

    @staticmethod
    def _zip_ext(names):
        joined = b"\n".join(names)
        if b"word/" in joined: return "docx"
        if b"xl/" in joined: return "xlsx"
        if b"ppt/" in joined: return "pptx"
        if b"AndroidManifest.xml" in joined: return "apk"
        if b"META-INF/MANIFEST.MF" in joined: return "jar"
        if names and names[0] == b"mimetype":
            if b"content.xml" in joined:
                return "odt"
            return "epub"
        return "zip"

    # ── RIFF : WAV / AVI / WEBP ─────────────────────────────────────────────
    def riff(self, off):
        h = self.src.read(off, 12)
        if len(h) < 12 or h[:4] != b"RIFF":
            return None
        size, kind = u32le(h, 4) + 8, h[8:12]
        ext = {b"WAVE": "wav", b"AVI ": "avi", b"WEBP": "webp"}.get(kind)
        if not ext or size < 44:
            return None
        sub = self.src.read(off + 12, 4)
        if not sub.isalnum() and sub not in (b"fmt ", b"LIST", b"VP8 ", b"VP8L", b"VP8X", b"JUNK"):
            return None
        return Carved(ext, [(off, size)], "complet")

    # ── MP4 / MOV / M4A / HEIC / 3GP : structure en « boîtes » ──────────────
    BOXES = {b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"uuid", b"pdin", b"moof",
             b"mfra", b"meta", b"styp", b"sidx", b"pnot", b"udta", b"junk", b"iinf", b"iloc"}

    def mp4(self, off):
        s = self.src
        h = s.read(off, 12)
        if len(h) < 12 or h[4:8] != b"ftyp":
            return None
        brand = h[8:12]
        ext = "mp4"
        if brand == b"qt  ": ext = "mov"
        elif brand in (b"M4A ", b"M4B "): ext = "m4a"
        elif brand in (b"heic", b"heix", b"mif1", b"msf1"): ext = "heic"
        elif brand.startswith(b"3g"): ext = "3gp"
        elif brand == b"crx ": ext = "cr3"
        elif brand in (b"avif", b"avis"): ext = "avif"
        elif brand == b"M4V ": ext = "m4v"
        p, seen = off, set()
        while True:
            b = s.read(p, 16)
            if len(b) < 8:
                break
            size, t = u32be(b), b[4:8]
            if t not in self.BOXES:
                break
            if size == 1:
                if len(b) < 16:
                    break
                size = struct.unpack_from(">Q", b, 8)[0]
            elif size == 0:
                size = s.size - p
            if size < 8 or p + size > s.size:
                return Carved(ext, [(off, s.size - off)], "partiel") if b"mdat" in seen else None
            seen.add(t)
            p += size
        if b"moov" in seen or b"mdat" in seen or ext in ("heic", "avif"):
            st = "complet" if (b"moov" in seen and b"mdat" in seen) or ext in ("heic", "avif") else "partiel"
            return Carved(ext, [(off, p - off)], st)
        return None

    # ── MP3 avec étiquette ID3 ──────────────────────────────────────────────
    BR = {1: [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
          2: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160]}
    SR = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}

    def mp3(self, off):
        s = self.src
        h = s.read(off, 10)
        if len(h) < 10 or h[:3] != b"ID3" or h[3] > 4 or any(x & 0x80 for x in h[6:10]):
            return None
        tag = (h[6] << 21) | (h[7] << 14) | (h[8] << 7) | h[9]
        p = off + 10 + tag + (10 if h[5] & 0x10 else 0)
        frames, limit = 0, off + 64 * 1024 * 1024
        while p < limit:
            f = s.read(p, 4)
            if len(f) < 4 or f[0] != 0xff or (f[1] & 0xe0) != 0xe0:
                if f[:1] == b"\x00" and frames:
                    z = s.read(p, 4096).lstrip(b"\x00")   # remplissage éventuel
                    if z[:2] and z[0] == 0xff:
                        p += 4096 - len(z)
                        continue
                break
            ver, layer = (f[1] >> 3) & 3, (f[1] >> 1) & 3
            bri, sri, pad = f[2] >> 4, (f[2] >> 2) & 3, (f[2] >> 1) & 1
            if ver == 1 or layer != 1 or bri in (0, 15) or sri == 3:
                break
            br = self.BR[1 if ver == 3 else 2][bri] * 1000
            sr = self.SR[ver][sri]
            ln = (144 if ver == 3 else 72) * br // sr + pad
            if ln < 24:
                break
            p += ln
            frames += 1
        if frames < 10:
            return None
        if s.read(p, 3) == b"TAG":
            p += 128
        return Carved("mp3", [(off, p - off)], "complet")

    # ── SQLite (historiques, contacts, messageries…) ────────────────────────
    def sqlite(self, off):
        h = self.src.read(off, 100)
        if len(h) < 100 or not h.startswith(b"SQLite format 3\x00"):
            return None
        ps = u16be(h, 16)
        ps = 65536 if ps == 1 else ps
        if ps < 512 or ps & (ps - 1):
            return None
        pages = u32be(h, 28)
        if not pages or u32be(h, 24) != u32be(h, 92) or pages * ps > 4 * 1024 ** 3:
            return None
        return Carved("sqlite", [(off, pages * ps)], "complet")

    # ═══ Formats ajoutés en 4.0 ═══════════════════════════════════════════════

    # ── TIFF et photos RAW (CR2, NEF, ARW, DNG, ORF, RW2, PEF, SRW…) ────────
    TIFF_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4, 16: 8, 17: 8, 18: 8}
    RAW_MAKES = (("NIKON", "nef"), ("SONY", "arw"), ("PENTAX", "pef"), ("SAMSUNG", "srw"),
                 ("OLYMPUS", "orf"), ("OM DIGITAL", "orf"), ("PANASONIC", "rw2"), ("LEICA", "dng"),
                 ("HASSELBLAD", "3fr"), ("KODAK", "dcr"), ("MAMIYA", "mef"), ("EPSON", "erf"))

    def tiff(self, off):
        s = self.src
        h = s.read(off, 16)
        if len(h) < 16:
            return None
        if h[:2] == b"II":
            E = "<"
        elif h[:2] == b"MM":
            E = ">"
        else:
            return None
        magic = struct.unpack_from(E + "H", h, 2)[0]
        if magic not in (42, 0x4F52, 0x5352, 0x55):        # TIFF, ORF (IIRO / IIRS), RW2
            return None
        first = struct.unpack_from(E + "I", h, 4)[0]
        if not 8 <= first < 64 * 1024 * 1024:
            return None
        end, ifds, make, dng, img_data = 8, 0, "", False, False
        todo, seen = [first], set()
        limit = 1024 * 1024 * 1024
        while todo and ifds < 64:
            ifd = todo.pop()
            if ifd in seen or ifd >= limit or ifd < 8:
                continue
            seen.add(ifd)
            nb = s.read(off + ifd, 2)
            if len(nb) < 2:
                break
            n = struct.unpack_from(E + "H", nb)[0]
            if not 1 <= n <= 1024:
                if ifds == 0:
                    return None
                continue
            raw = s.read(off + ifd + 2, n * 12 + 4)
            if len(raw) < n * 12 + 4:
                return None
            ifds += 1
            end = max(end, ifd + 2 + n * 12 + 4)
            offs, lens, valid = {}, {}, 0
            for k in range(n):
                tag, typ, cnt = struct.unpack_from(E + "HHI", raw, k * 12)
                sz = self.TIFF_SIZES.get(typ)
                if sz is None or cnt > 64 * 1024 * 1024:
                    continue
                valid += 1
                total = sz * cnt
                vo = struct.unpack_from(E + "I", raw, k * 12 + 8)[0]
                if total > 4:
                    if vo + total > limit:
                        continue
                    end = max(end, vo + total)

                def values():
                    if typ not in (3, 4, 13) or cnt > 65536:
                        return []
                    if total <= 4:
                        return list(struct.unpack_from(E + ("H" if typ == 3 else "I") * cnt, raw, k * 12 + 8))
                    d = s.read(off + vo, total)
                    if len(d) < total:
                        return []
                    return list(struct.unpack_from(E + ("H" if typ == 3 else "I") * cnt, d))
                if tag in (273, 324, 513):              # StripOffsets, TileOffsets, JPEGInterchangeFormat
                    offs[tag] = values()
                elif tag in (279, 325, 514):            # StripByteCounts, TileByteCounts, JPEG…Length
                    lens[tag] = values()
                elif tag in (330, 34665, 34853, 40965):  # SubIFDs, Exif, GPS, Interop
                    todo.extend(v for v in values() if v)
                elif tag == 271 and typ == 2:            # Make
                    make = (s.read(off + vo, cnt) if total > 4 else raw[k * 12 + 8:k * 12 + 8 + cnt])
                    make = make.split(b"\0")[0].decode("latin-1", "replace").upper()
                elif tag == 50706:                       # DNGVersion
                    dng = True
            if valid < n // 2:
                if ifds == 1:
                    return None
                continue
            for ot, lt in ((273, 279), (324, 325), (513, 514)):
                for o, ln in zip(offs.get(ot, []), lens.get(lt, [])):
                    if 0 < o and o + ln <= limit:
                        end = max(end, o + ln)
                        img_data = True
            nxt = struct.unpack_from(E + "I", raw, n * 12)[0]
            if nxt:
                todo.append(nxt)
        if not img_data or end < 512:
            return None
        ext = "tif"
        if magic == 0x4F52 or magic == 0x5352:
            ext = "orf"
        elif magic == 0x55:
            ext = "rw2"
        elif h[8:10] == b"CR":
            ext = "cr2"
        elif dng:
            ext = "dng"
        else:
            for m, e in self.RAW_MAKES:
                if make.startswith(m):
                    ext = e
                    break
        return Carved(ext, [(off, end)], "complet")

    # ── RAF (Fujifilm) ──────────────────────────────────────────────────────
    def raf(self, off):
        h = self.src.read(off, 108)
        if len(h) < 108 or not h.startswith(b"FUJIFILMCCD-RAW"):
            return None
        jo, jl, _ho, _hl, co, cl = struct.unpack_from(">IIIIII", h, 84)
        end = max(jo + jl, co + cl)
        if not 1024 <= end <= 512 * 1024 * 1024:
            return None
        return Carved("raf", [(off, end)], "complet")

    # ── PSD / PSB (Photoshop) ───────────────────────────────────────────────
    def psd(self, off):
        s = self.src
        h = s.read(off, 26)
        if len(h) < 26 or h[:4] != b"8BPS" or h[4:6] not in (b"\0\1", b"\0\2") or h[6:12] != bytes(6):
            return None
        big = h[5] == 2
        ch, hh, ww, depth, mode = struct.unpack_from(">HIIHH", h, 12)
        if not (1 <= ch <= 56 and hh and ww and depth in (1, 8, 16, 32) and mode <= 9):
            return None
        p = off + 26
        for big_len in (False, False, big):
            n = s.read(p, 8 if big_len else 4)
            if len(n) < 4:
                return None
            ln = struct.unpack(">Q", n)[0] if big_len else struct.unpack(">I", n[:4])[0]
            p += (8 if big_len else 4) + ln
            if p - off > 4 * 1024 * 1024 * 1024:
                return None
        comp = s.read(p, 2)
        if len(comp) < 2:
            return None
        comp = u16be(comp)
        p += 2
        if comp == 0:
            p += ch * hh * ((ww * depth + 7) // 8)
        elif comp == 1:
            rows = ch * hh
            w = 4 if big else 2
            table = s.read(p, rows * w)
            if len(table) < rows * w:
                return None
            p += rows * w + sum(struct.unpack(">%d%s" % (rows, "I" if big else "H"), table))
        else:
            return Carved("psb" if big else "psd", [(off, p - off)], "partiel", "compression ZIP : taille estimée")
        return Carved("psb" if big else "psd", [(off, p - off)], "complet")

    # ── Documents Office 97-2003 (DOC, XLS, PPT), mails Outlook (MSG) : OLE2 ─
    def ole(self, off):
        s = self.src
        h = s.read(off, 512)
        if len(h) < 512 or h[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            return None
        shift = u16le(h, 30)
        if shift not in (9, 12) or u16le(h, 28) != 0xFFFE:
            return None
        ss = 1 << shift
        nfat, dir1, difat1, ndifat = u32le(h, 44), u32le(h, 48), u32le(h, 68), u32le(h, 72)
        if not 1 <= nfat <= 32768:
            return None
        fat_sids = [x for x in struct.unpack_from("<109I", h, 76) if x < 0xFFFFFFFA][:nfat]
        cur, guard = difat1, 0
        while len(fat_sids) < nfat and cur < 0xFFFFFFFA and guard < ndifat + 1:
            d = s.read(off + (cur + 1) * ss, ss)
            if len(d) < ss:
                break
            vals = struct.unpack("<%dI" % (ss // 4), d)
            fat_sids += [x for x in vals[:-1] if x < 0xFFFFFFFA]
            cur, guard = vals[-1], guard + 1
        fat_sids = fat_sids[:nfat]
        if len(fat_sids) < nfat:
            return None
        maxsid = -1
        for k, sid in enumerate(fat_sids):
            d = s.read(off + (sid + 1) * ss, ss)
            if len(d) < ss:
                return None
            vals = struct.unpack("<%dI" % (ss // 4), d)
            for j in range(len(vals) - 1, -1, -1):
                if vals[j] != 0xFFFFFFFF:
                    maxsid = max(maxsid, k * (ss // 4) + j)
                    break
        if maxsid < 0:
            return None
        size = (maxsid + 2) * ss
        if size > 1024 * 1024 * 1024:
            return None
        names = s.read(off + (dir1 + 1) * ss, ss * 4).decode("utf-16-le", "ignore")
        if "WordDocument" in names:
            ext = "doc"
        elif "Workbook" in names or "Book\x00" in names:
            ext = "xls"
        elif "PowerPoint Document" in names:
            ext = "ppt"
        elif "__substg1.0_" in names or "__properties_version1.0" in names:
            ext = "msg"
        elif "VisioDocument" in names:
            ext = "vsd"
        else:
            ext = "ole"
        return Carved(ext, [(off, size)], "complet")

    # ── RTF ─────────────────────────────────────────────────────────────────
    def rtf(self, off):
        s = self.src
        if s.read(off, 6) != b"{\\rtf1":
            return None
        depth, p, limit = 0, off, off + 64 * 1024 * 1024
        rx = re.compile(rb"\\.|[{}]|\x00", re.S)
        while p < limit:
            blk = s.read(p, 1024 * 1024)
            if not blk:
                break
            last = 0
            for m in rx.finditer(blk):
                t = m.group()
                last = m.end()
                if t == b"{":
                    depth += 1
                elif t == b"}":
                    depth -= 1
                    if depth == 0:
                        return Carved("rtf", [(off, p + m.end() - off)], "complet")
                elif t == b"\x00":
                    return Carved("rtf", [(off, p + m.start() - off)], "partiel") if p + m.start() - off > 1024 else None
            if len(blk) < 1024 * 1024:
                break
            p += len(blk) - (1 if blk.endswith(b"\\") and last < len(blk) else 0)
        return None

    # ── PST / OST (Outlook) ─────────────────────────────────────────────────
    def pst(self, off):
        h = self.src.read(off, 0xC0)
        if len(h) < 0xC0 or h[:4] != b"!BDN" or h[8:10] != b"SM":
            return None
        ver = u16le(h, 10)
        size = struct.unpack_from("<Q", h, 0xB8)[0] if ver >= 23 else (u32le(h, 0xA8) if ver in (14, 15) else 0)
        if not 1024 <= size <= 64 * 1024 ** 3:
            return None
        return Carved("pst", [(off, size)], "complet")

    # ── 7-Zip ───────────────────────────────────────────────────────────────
    def sevenz(self, off):
        s = self.src
        h = s.read(off, 32)
        if len(h) < 32 or h[:6] != b"7z\xbc\xaf\x27\x1c":
            return None
        if zlib.crc32(h[12:32]) & 0xffffffff != u32le(h, 8):
            return None
        noff, nsize, ncrc = struct.unpack_from("<QQI", h, 12)
        size = 32 + noff + nsize
        if nsize == 0 or size > 64 * 1024 ** 3:
            return None
        if nsize <= 16 * 1024 * 1024:
            d = s.read(off + 32 + noff, nsize)
            if len(d) < nsize or zlib.crc32(d) & 0xffffffff != ncrc:
                return Carved("7z", [(off, min(size, s.size - off))], "partiel", "en-tête de fin invalide (fragment ?)")
        return Carved("7z", [(off, size)], "complet")

    # ── RAR 4 et RAR 5 ──────────────────────────────────────────────────────
    @staticmethod
    def _vint(b, p):
        v, sh = 0, 0
        while p < len(b):
            c = b[p]
            v |= (c & 0x7F) << sh
            p += 1
            if not c & 0x80:
                return v, p
            sh += 7
            if sh > 63:
                break
        return None, p

    def rar(self, off):
        s = self.src
        h = s.read(off, 8)
        limit = off + 16 * 1024 ** 3
        if h[:7] == b"Rar!\x1a\x07\x00":
            p, blocks = off + 7, 0
            while p < limit:
                b = s.read(p, 11)
                if len(b) < 7:
                    break
                crc, typ, flags, hsize = struct.unpack_from("<HBHH", b)
                if not 0x72 <= typ <= 0x7B or hsize < 7:
                    break
                hdr = s.read(p, hsize)
                if len(hdr) < hsize or zlib.crc32(hdr[2:]) & 0xFFFF != crc:
                    break
                add = u32le(b, 7) if (flags & 0x8000 or typ == 0x74) and len(b) >= 11 else 0
                blocks += 1
                p += hsize + add
                if typ == 0x7B:
                    return Carved("rar", [(off, p - off)], "complet")
            return Carved("rar", [(off, p - off)], "partiel") if blocks > 1 else None
        if h[:8] == b"Rar!\x1a\x07\x01\x00":
            p, blocks = off + 8, 0
            while p < limit:
                b = s.read(p, 32)
                if len(b) < 7:
                    break
                hs, q = self._vint(b, 4)
                if hs is None or hs > 2 * 1024 * 1024 or hs < 2:
                    break
                hdr = s.read(p + 4, (q - 4) + hs)
                if len(hdr) < (q - 4) + hs or zlib.crc32(hdr) & 0xffffffff != u32le(b, 0):
                    break
                typ, r = self._vint(hdr, q - 4)
                flags, r = self._vint(hdr, r)
                data = 0
                if flags & 1:
                    _x, r = self._vint(hdr, r)
                if flags & 2:
                    data, r = self._vint(hdr, r)
                blocks += 1
                p += 4 + (q - 4) + hs + (data or 0)
                if typ == 5:
                    return Carved("rar", [(off, p - off)], "complet")
            return Carved("rar", [(off, p - off)], "partiel") if blocks > 1 else None
        return None

    # ── GZIP (recollage des fragments : l'état du décompresseur est conservé) ─
    def gz(self, off):
        s = self.src
        h = s.read(off, 10)
        if len(h) < 10 or h[:3] != b"\x1f\x8b\x08" or h[3] & 0xE0:
            return None
        lay = Layout(s, off, 8 * 1024 ** 3)
        cs = self.gaps.cs
        dec, lo, rebuilt, head = zlib.decompressobj(31), 0, False, b""
        states = []                     # [(frontière physique, état du décompresseur)] — 8 dernières
        while lo < lay.limit:
            if self.stop and self.stop():
                return None
            p0 = lay.phys(lo)
            piece = lay.read(lo, cs - p0 % cs)          # jusqu'à la prochaine frontière de cluster
            if not piece:
                return Carved("gz", lay.finish(lo), "partiel") if lo > 65536 else None
            if p0 % cs == 0 and p0 > lay.open_start():
                states.append((p0, dec.copy()))
                del states[:-8]
            try:
                out = dec.decompress(piece)
                if len(head) < 512:
                    head += out[:512 - len(head)]
            except zlib.error:
                if not states:
                    return None
                cand = dict(states)

                def check(t):
                    st = cand.get(t.frags[-2][0] + t.frags[-2][1])
                    if st is None:
                        return False
                    d = st.copy()
                    try:                     # 32 clusters sans erreur, ou fin du flux avec CRC32 correct
                        d.decompress(s.read(t.frags[-1][0], 32 * cs))
                    except zlib.error:
                        return False
                    return True
                new = self.gaps.search(lay, states[0][0], states[-1][0], check, self.stop)
                if new is None:
                    return Carved("gz", lay.finish(lay.logical_of_phys_in_last(states[0][0])), "partiel",
                                  "fragment manquant")
                lay, rebuilt = new, True
                dec = cand[lay.frags[-2][0] + lay.frags[-2][1]].copy()
                lo = lay.logical_of_phys_in_last(lay.frags[-1][0])
                states = []
                continue
            if dec.eof:
                used = len(piece) - len(dec.unused_data)
                ext = "tar.gz" if head[257:262] == b"ustar" else "gz"
                return Carved(ext, lay.finish(lo + used), "reconstruit" if rebuilt else "complet")
            lo += len(piece)
        return None

    # ── BZIP2 / XZ (contrôle par décompression complète) ────────────────────
    def _stream(self, off, ext, dec, minimum=64):
        s = self.src
        p, limit = off, off + 8 * 1024 ** 3
        while p < limit:
            if self.stop and self.stop():
                return None
            piece = s.read(p, 256 * 1024)
            if not piece:
                break
            try:
                dec.decompress(piece)
            except (OSError, EOFError, ValueError, MemoryError):
                return Carved(ext, [(off, p - off)], "partiel") if p - off > 65536 else None
            if dec.eof:
                return Carved(ext, [(off, p + len(piece) - len(dec.unused_data) - off)], "complet")
            p += len(piece)
        return None

    def bz2(self, off):
        h = self.src.read(off, 10)
        if len(h) < 10 or h[:3] != b"BZh" or not 0x31 <= h[3] <= 0x39 or h[4:10] != b"1AY&SY":
            return None
        try:
            import bz2 as _bz2
        except ImportError:          # navigateur (Pyodide) sans le module bz2
            return None
        return self._stream(off, "bz2", _bz2.BZ2Decompressor())

    def xz(self, off):
        if self.src.read(off, 6) != b"\xfd7zXZ\x00":
            return None
        try:
            import lzma
        except ImportError:
            return None
        return self._stream(off, "xz", lzma.LZMADecompressor(lzma.FORMAT_XZ))

    # ── Ogg (Vorbis, Opus, Theora) ──────────────────────────────────────────
    def ogg(self, off):
        s = self.src
        p, live, pages, ext = off, set(), 0, "ogg"
        limit = off + 4 * 1024 ** 3
        while p < limit:
            h = s.read(p, 27)
            if len(h) < 27 or h[:5] != b"OggS\x00":
                break
            htype, serial, nseg = h[5], u32le(h, 14), h[26]
            seg = s.read(p + 27, nseg)
            if len(seg) < nseg:
                break
            if pages == 0:
                if not htype & 2:
                    return None
                body = s.read(p + 27 + nseg, 8)
                ext = "opus" if body.startswith(b"OpusHead") else "ogv" if body[1:7] == b"theora" else "ogg"
            if htype & 2:
                live.add(serial)
            elif serial not in live:
                break
            p += 27 + nseg + sum(seg)
            pages += 1
            if htype & 4:
                live.discard(serial)
                if not live:
                    return Carved(ext, [(off, p - off)], "complet")
        return Carved(ext, [(off, p - off)], "partiel") if pages > 4 else None

    # ── FLAC ────────────────────────────────────────────────────────────────
    @staticmethod
    def _crc8(b):
        c = 0
        for x in b:
            c ^= x
            for _ in range(8):
                c = ((c << 1) ^ 0x07) & 0xFF if c & 0x80 else (c << 1) & 0xFF
        return c

    def _flac_frame(self, b, p, info):
        """Longueur d'en-tête et nombre d'échantillons d'une trame FLAC à b[p:], sinon None."""
        if p + 16 > len(b) or b[p] != 0xFF or (b[p + 1] & 0xFE) != 0xF8:
            return None
        bs, sr = b[p + 2] >> 4, b[p + 2] & 15
        if bs == 0 or sr == 15 or (b[p + 3] >> 4) > 10 or b[p + 3] & 1:
            return None
        q = p + 4
        c = b[q]
        n = 0 if c < 0x80 else 1 if c >= 0xC0 and c < 0xE0 else 2 if c < 0xF0 else 3 if c < 0xF8 else \
            4 if c < 0xFC else 5 if c < 0xFE else 6 if c == 0xFE else -1
        if n < 0 or (0x80 <= c < 0xC0):
            return None
        q += 1 + n
        if bs == 6:
            samples = b[q] + 1
            q += 1
        elif bs == 7:
            samples = (b[q] << 8 | b[q + 1]) + 1
            q += 2
        elif bs == 1:
            samples = 192
        elif bs <= 5:
            samples = 576 << (bs - 2)
        else:
            samples = 256 << (bs - 8)
        q += 1 if sr == 12 else 2 if sr in (13, 14) else 0
        if q >= len(b) or self._crc8(b[p:q]) != b[q]:
            return None
        return q + 1 - p, samples

    _CRC16 = None

    def _flac_last(self, buf, start):
        """Fin de la dernière trame : position où le CRC-16 (polynôme 0x8005) des octets
        précédents est égal aux deux octets suivants."""
        t = Carvers._CRC16
        if t is None:
            t = []
            for i in range(256):
                c = i << 8
                for _ in range(8):
                    c = ((c << 1) ^ 0x8005) & 0xFFFF if c & 0x8000 else (c << 1) & 0xFFFF
                t.append(c)
            Carvers._CRC16 = t
        c = 0
        for i in range(len(buf) - 2):
            c = ((c << 8) & 0xFFFF) ^ t[(c >> 8) ^ buf[i]]
            if i + 1 > start and c == (buf[i + 1] << 8 | buf[i + 2]):
                return i + 3
        return None

    def flac(self, off):
        s = self.src
        if s.read(off, 4) != b"fLaC":
            return None
        p, info, last = off + 4, None, False
        while not last:
            h = s.read(p, 4)
            if len(h) < 4:
                return None
            last, typ, ln = bool(h[0] & 0x80), h[0] & 0x7F, int.from_bytes(h[1:4], "big")
            if typ == 0:
                d = s.read(p + 4, 34)
                if len(d) < 34:
                    return None
                info = {"min": int.from_bytes(d[4:7], "big"), "max": int.from_bytes(d[7:10], "big") or 65536,
                        "total": int.from_bytes(d[13:18], "big") & 0xFFFFFFFFF}
            elif typ == 127 or (info is None and typ != 0):
                return None
            p += 4 + ln
            if p - off > 64 * 1024 * 1024:
                return None
        done, frame_at, limit = 0, p, off + 2 * 1024 ** 3
        maxf = max(info["max"], 4096)
        while frame_at < limit:
            buf = s.read(frame_at, maxf + 32)
            r = self._flac_frame(buf, 0, info)
            if not r:
                break
            done += r[1]
            # trame suivante : prochaine synchronisation dont l'en-tête est valide (CRC-8)
            i = buf.find(b"\xff", max(r[0], info["min"] or 1))
            nxt = None
            while i != -1 and i < len(buf) - 16:
                if (buf[i + 1] & 0xFE) == 0xF8 and self._flac_frame(buf, i, info):
                    nxt = i
                    break
                i = buf.find(b"\xff", i + 1)
            if nxt is None or (info["total"] and done >= info["total"]):
                ln = self._flac_last(buf, r[0])
                st = "complet" if ln and info["total"] and done >= info["total"] else "partiel"
                return Carved("flac", [(off, frame_at + (ln or (nxt or len(buf.rstrip(b"\0")))) - off)], st)
            frame_at += nxt
        return Carved("flac", [(off, frame_at - off)], "partiel") if done else None

    # ── WMV / WMA (ASF) ─────────────────────────────────────────────────────
    ASF_HEADER = b"\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9\x00\xaa\x00\x62\xce\x6c"
    ASF_FILEPROP = b"\xa1\xdc\xab\x8c\x47\xa9\xcf\x11\x8e\xe4\x00\xc0\x0c\x20\x53\x65"
    ASF_VIDEO = b"\xc0\xef\x19\xbc\x4d\x5b\xcf\x11\xa8\xfd\x00\x80\x5f\x5c\x44\x2b"

    def asf(self, off):
        s = self.src
        h = s.read(off, 30)
        if len(h) < 30 or h[:16] != self.ASF_HEADER:
            return None
        hsize = struct.unpack_from("<Q", h, 16)[0]
        if not 30 < hsize < 64 * 1024 * 1024:
            return None
        hdr = s.read(off, hsize)
        i = hdr.find(self.ASF_FILEPROP)
        if i < 0 or i + 48 > len(hdr):
            return None
        size = struct.unpack_from("<Q", hdr, i + 40)[0]
        if size < hsize or size > 64 * 1024 ** 3:
            return None
        return Carved("wmv" if self.ASF_VIDEO in hdr else "wma", [(off, size)], "complet")

    # ── FLV ─────────────────────────────────────────────────────────────────
    def flv(self, off):
        s = self.src
        h = s.read(off, 13)
        if len(h) < 13 or h[:4] != b"FLV\x01" or h[4] & 0xFA or u32be(h, 5) != 9:
            return None
        p, tags, limit = off + 13, 0, off + 16 * 1024 ** 3
        while p < limit:
            t = s.read(p, 11)
            if len(t) < 11 or t[0] & 0x1F not in (8, 9, 18) or t[8:11] != b"\0\0\0":
                break
            n = int.from_bytes(t[1:4], "big")
            prev = s.read(p + 11 + n, 4)
            if len(prev) < 4 or u32be(prev) != n + 11:
                break
            p += 15 + n
            tags += 1
        return Carved("flv", [(off, p - off)], "complet") if tags >= 2 else None

    # ── MKV / WebM (EBML) ───────────────────────────────────────────────────
    @staticmethod
    def _ebml(b, p, is_id=False):
        if p >= len(b) or b[p] == 0:
            return None, p
        n = 1
        while not b[p] & (0x80 >> (n - 1)):
            n += 1
        if p + n > len(b):
            return None, p
        v = int.from_bytes(b[p:p + n], "big")
        if not is_id:
            v &= (1 << (7 * n)) - 1
            if v == (1 << (7 * n)) - 1:
                v = -1                      # taille inconnue
        return v, p + n

    MKV_L1 = {0x114D9B74, 0x1549A966, 0x1654AE6B, 0x1F43B675, 0x1C53BB6B, 0x1941A469, 0x1043A770, 0x1254C367,
              0xEC, 0xBF}

    def mkv(self, off):
        s = self.src
        h = s.read(off, 64)
        if h[:4] != b"\x1a\x45\xdf\xa3":
            return None
        hs, q = self._ebml(h, 4)
        if hs is None or hs < 0 or hs > 60:
            return None
        hdr = h[q:q + hs]
        ext = "webm" if b"webm" in hdr else ("mkv" if b"matroska" in hdr else None)
        if not ext:
            return None
        p = off + q + hs
        b = s.read(p, 16)
        sid, r = self._ebml(b, 0, True)
        if sid != 0x18538067:
            return None
        size, r = self._ebml(b, r)
        if size is None:
            return None
        start = p + r
        if size >= 0:
            if start + size > s.size:
                return Carved(ext, [(off, s.size - off)], "partiel")
            return Carved(ext, [(off, start + size - off)], "complet")
        p, limit = start, off + 64 * 1024 ** 3          # taille inconnue : on parcourt les éléments
        while p < limit:
            b = s.read(p, 16)
            eid, r = self._ebml(b, 0, True)
            if eid not in self.MKV_L1:
                break
            n, r = self._ebml(b, r)
            if n is None or n < 0:
                break
            p += r + n
        return Carved(ext, [(off, p - off)], "complet" if p > start else "partiel")

    # ── AIFF ────────────────────────────────────────────────────────────────
    def aiff(self, off):
        h = self.src.read(off, 16)
        if len(h) < 16 or h[:4] != b"FORM" or h[8:12] not in (b"AIFF", b"AIFC"):
            return None
        size = u32be(h, 4) + 8
        if size < 64 or h[12:16] not in (b"COMM", b"FVER", b"NAME", b"AUTH", b"(c) ", b"ANNO", b"SSND", b"ID3 "):
            return None
        return Carved("aiff", [(off, size)], "complet")


# Signatures : (préfixe, décalage, famille)
SIGNATURES = [
    (b"\xff\xd8\xff", 0, "jpg"), (b"\x89PNG\r\n\x1a\n", 0, "png"),
    (b"GIF87a", 0, "gif"), (b"GIF89a", 0, "gif"), (b"BM", 0, "bmp"),
    (b"%PDF-", 0, "pdf"), (b"PK\x03\x04", 0, "zip"), (b"RIFF", 0, "riff"),
    (b"ftyp", 4, "mp4"), (b"ID3", 0, "mp3"), (b"SQLite format 3\x00", 0, "sqlite"),
    # 4.0 : photos RAW, Photoshop, Office 97-2003, mails, archives, audio et vidéo
    (b"II*\x00", 0, "tiff"), (b"MM\x00*", 0, "tiff"), (b"IIRO", 0, "tiff"), (b"IIRS", 0, "tiff"),
    (b"IIU\x00", 0, "tiff"), (b"FUJIFILMCCD-RAW", 0, "raf"), (b"8BPS", 0, "psd"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", 0, "ole"), (b"{\\rtf1", 0, "rtf"), (b"!BDN", 0, "pst"),
    (b"7z\xbc\xaf\x27\x1c", 0, "sevenz"), (b"Rar!\x1a\x07", 0, "rar"), (b"\x1f\x8b\x08", 0, "gz"),
    (b"BZh", 0, "bz2"), (b"\xfd7zXZ\x00", 0, "xz"), (b"OggS\x00\x02", 0, "ogg"), (b"fLaC", 0, "flac"),
    (b"\x30\x26\xb2\x75\x8e\x66\xcf\x11", 0, "asf"), (b"FLV\x01", 0, "flv"), (b"\x1a\x45\xdf\xa3", 0, "mkv"),
    (b"FORM", 0, "aiff"),
]



# ═════════════════════════════════════════════════════════════════════════════
#  Intégration The Sleuth Kit (facultative) — https://www.sleuthkit.org
#  Partitions, systèmes de fichiers, fichiers supprimés avec leur nom d'origine,
#  flux NTFS, chronologie, images E01 / VHD / VMDK / AFF.
# ═════════════════════════════════════════════════════════════════════════════

CONTAINER_EXT = (".e01", ".ex01", ".s01", ".l01", ".vhd", ".vhdx", ".vmdk", ".aff", ".afd", ".afm")


def tsk_tools():
    return {t: shutil.which(t) for t in ("mmls", "fsstat", "fls", "icat", "img_cat")}


def tsk_available():
    t = tsk_tools()
    return all(t[x] for x in ("mmls", "fsstat", "fls", "icat"))


def tsk_install_hint():
    if WINDOWS:
        return "téléchargez The Sleuth Kit pour Windows (sleuthkit.org) et ajoutez son dossier bin au PATH"
    ids = ""
    try:
        for line in open("/etc/os-release", encoding="utf-8"):
            if line.startswith(("ID=", "ID_LIKE=")):
                ids += " " + line.split("=", 1)[1].strip().strip('"').lower()
    except OSError:
        pass
    for keys, cmd in ((("fedora", "rhel", "centos"), "sudo dnf install sleuthkit"),
                      (("debian", "ubuntu", "mint"), "sudo apt install sleuthkit"),
                      (("arch", "manjaro", "endeavouros"), "sudo pacman -S sleuthkit"),
                      (("suse", "opensuse"), "sudo zypper install sleuthkit"),
                      (("gentoo",), "sudo emerge app-forensics/sleuthkit"),
                      (("void",), "sudo xbps-install sleuthkit"),
                      (("nixos",), "nix-env -iA nixpkgs.sleuthkit")):
        if any(k in ids for k in keys):
            return cmd
    return "installez le paquet « sleuthkit » de votre distribution"


def _run(cmd, timeout=600):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def tsk_partitions(src):
    """Partitions trouvées par mmls (DOS, GPT, BSD, Mac, Sun). [(début_secteur, taille, description)]"""
    rc, out, _ = _run(["mmls", src], 120)
    parts, unit = [], 512
    if rc == 0:
        m = re.search(r"Units are in (\d+)-byte sectors", out)
        if m:
            unit = int(m.group(1))
        for line in out.splitlines():
            m = re.match(r"^\s*\d+:\s+(\S+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(.*)$", line)
            if not m or m.group(1) in ("Meta", "-------"):
                continue
            parts.append((int(m.group(2)), int(m.group(4)), m.group(5).strip()))
    return parts, unit, out if rc == 0 else ""


def tsk_fstype(src, sector_off):
    rc, out, _ = _run(["fsstat", "-o", str(sector_off), src], 120)
    if rc != 0:
        return None, ""
    m = re.search(r"File System Type:\s*(.+)", out)
    return (m.group(1).strip() if m else "inconnu"), out


def _safe_rel(path):
    parts = []
    for p in path.replace("\\", "/").split("/"):
        p = p.replace("\x00", "").strip()
        if p in ("", ".", ".."):
            continue
        p = re.sub(r'[<>:"|?*\x01-\x1f]', "_", p)[:200].rstrip(" .") or "_"
        if p.split(".")[0].upper() in ("CON", "PRN", "AUX", "NUL") or re.match(r"^(COM|LPT)\d$", p.split(".")[0].upper()):
            p = "_" + p
        parts.append(p)
    return os.path.join(*parts) if parts else "sans_nom"


def tsk_recover(src, out_root, job, hashdb):
    """Retrouve les fichiers supprimés AVEC leur nom et dossier d'origine."""
    parts, unit, mmls_txt = tsk_partitions(src)
    candidates = [(p[0], p[2]) for p in parts] or [(0, "volume entier")]
    report = ["Mosaïk — analyse des partitions et systèmes de fichiers (The Sleuth Kit)", "", mmls_txt or "(pas de table de partitions : analyse du volume entier)", ""]
    timeline = []
    base = os.path.join(out_root, "Noms d'origine")
    n_ok = 0
    for idx, (start, desc) in enumerate(candidates):
        if job.stop_flag:
            break
        fstype, fsinfo = tsk_fstype(src, start)
        if not fstype:
            continue
        label = "partition%d_%s" % (idx + 1, re.sub(r"\W+", "_", fstype).strip("_"))
        job.say("Partition %d : %s (début secteur %d) — lecture des noms de fichiers…" % (idx + 1, fstype, start))
        report += ["── %s : %s ──" % (label, desc), fsinfo[:4000], ""]
        rc, body, err = _run(["fls", "-r", "-m", "/", "-o", str(start), src], 3600)
        if rc != 0 and not body:
            job.say("  fls a échoué : %s" % err.strip()[:200])
            continue
        deleted = []
        for line in body.splitlines():
            f = line.split("|")
            if len(f) < 11:
                continue
            name = "|".join(f[1:-9])
            inode, mode, size = f[-9], f[-8], f[-5]
            times = f[-4:]   # atime, mtime, ctime, crtime
            is_del = name.endswith(" (deleted)")
            if name.endswith(" (deleted-realloc)"):
                continue
            clean = name[:-10] if is_del else name
            try:
                sz = int(size)
                at, mt, ct, bt = (int(x) for x in times)
            except ValueError:
                continue
            timeline.append((mt, at, ct, bt, sz, is_del, label, clean))
            if is_del and mode.startswith("r/") and sz > 0 and not inode.startswith("0"):
                deleted.append((inode, clean, sz, at, mt))
        job.say("  %d fichier(s) supprimé(s) avec nom retrouvé(s)" % len(deleted))
        for i, (inode, path, sz, at, mt) in enumerate(deleted):
            if job.stop_flag:
                break
            dest = os.path.join(base, label, _safe_rel(path))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.exists(dest):
                root, ext = os.path.splitext(dest)
                dest = "%s_%s%s" % (root, inode.replace("-", "_"), ext)
            try:
                with open(dest, "wb") as fh:
                    subprocess.run(["icat", "-r", "-o", str(start), src, inode],
                                       stdout=fh, stderr=subprocess.DEVNULL, timeout=3600)
            except (OSError, subprocess.TimeoutExpired):
                continue
            got = os.path.getsize(dest)
            if got == 0:
                os.remove(dest)
                continue
            try:
                os.utime(dest, (at or mt, mt or at))
            except OSError:
                pass
            status = "complet" if got >= sz else "partiel"
            ext = os.path.splitext(dest)[1].lower().lstrip(".")
            md5, sha = file_hashes(dest)
            job.hashes.setdefault(sha, os.path.basename(dest))
            known = bool(hashdb) and (md5 in hashdb or sha in hashdb)
            with job.lock:
                job.counts["Noms d'origine"] = job.counts.get("Noms d'origine", 0) + 1
                job.files.append({"id": len(job.files), "name": os.path.basename(dest), "cat": "Noms d'origine",
                                  "ext": ext, "size": got, "status": status, "frags": 0, "offset": -1,
                                  "note": "%s:%s" % (label, path), "path": dest, "cell": -1,
                                  "md5": md5, "sha256": sha, "known": known, "origin": path})
            n_ok += 1
            job.message = "Extraction %d / %d (%s)" % (i + 1, len(deleted), label)
    job.message = ""
    with open(os.path.join(out_root, "partitions.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(report))
    if timeline:
        timeline.sort()
        iso = lambda t: datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S") if t > 0 else ""
        with open(os.path.join(out_root, "chronologie.csv"), "w", encoding="utf-8") as fh:
            fh.write("modifie;acces;change;cree;taille;supprime;partition;chemin\n")
            for mt, at, ct, bt, sz, d, lab, pth in timeline:
                fh.write('%s;%s;%s;%s;%d;%s;%s;"%s"\n' % (iso(mt), iso(at), iso(ct), iso(bt), sz,
                                                          "oui" if d else "non", lab, pth.replace('"', "'")))
        job.say("Chronologie de %d fichiers enregistrée (chronologie.csv)" % len(timeline))
    return n_ok


def file_hashes(path):
    import hashlib
    m, s = hashlib.md5(), hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1024 * 1024), b""):
            m.update(b)
            s.update(b)
    return m.hexdigest(), s.hexdigest()


def load_hashdb(path):
    """Base de hachages : NSRL, HashKeeper, sortie de md5sum/sha256sum… (une empreinte par ligne)."""
    db = set()
    if not path:
        return db
    rx = re.compile(r"\b([0-9a-fA-F]{64}|[0-9a-fA-F]{40}|[0-9a-fA-F]{32})\b")
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            for h in rx.findall(line):
                db.add(h.lower())
    return db

# ═════════════════════════════════════════════════════════════════════════════
#  Sécurité : ne jamais écrire sur le disque qu'on analyse
# ═════════════════════════════════════════════════════════════════════════════

def _sys_disks(sysdir):
    """Ensemble des disques physiques sous un périphérique bloc (LVM, RAID, LUKS inclus)."""
    out = set()
    try:
        real = os.path.realpath(sysdir)
    except OSError:
        return out
    out.add(real)
    slaves = os.path.join(real, "slaves")
    if os.path.isdir(slaves):
        for s in os.listdir(slaves):
            out |= _sys_disks(os.path.join(slaves, s))
    parent = os.path.dirname(real)
    if os.path.exists(os.path.join(parent, "dev")) and os.path.basename(os.path.dirname(parent)) == "block":
        out.add(parent)
    return out


def same_physical_device(source_path, out_dir):
    if WINDOWS:
        sp = source_path.upper()
        m = re.match(r"^\\\\\.\\PHYSICALDRIVE(\d+)$", sp)
        if not m and not re.match(r"^\\\\\.\\[A-Z]:$", sp):
            return False                      # image disque : pas de risque
        out_disk = windows_disk_of(out_dir)
        if m:
            return out_disk is not None and int(m.group(1)) == int(out_disk)
        m = re.match(r"^\\\\\.\\([A-Z]):$", sp)
        if m:
            if os.path.splitdrive(os.path.abspath(out_dir))[0].upper().startswith(m.group(1)):
                return True
            src_disk = windows_disk_of(m.group(1) + ":\\")
            return src_disk is not None and src_disk == out_disk
        return False
    try:
        st = os.stat(source_path)
        if not os.path.exists(out_dir):
            out_dir = os.path.dirname(os.path.abspath(out_dir)) or "/"
        od = os.stat(out_dir).st_dev
    except OSError:
        return False
    import stat as _st
    if _st.S_ISBLK(st.st_mode):
        a = _sys_disks("/sys/dev/block/%d:%d" % (os.major(st.st_rdev), os.minor(st.st_rdev)))
    else:  # image disque : interdit seulement d'écrire dans la même partition ? non, autorisé
        return False
    b = _sys_disks("/sys/dev/block/%d:%d" % (os.major(od), os.minor(od)))
    for x in a:
        for y in b:
            if x == y or x.startswith(y + "/") or y.startswith(x + "/"):
                return True
    return False


def list_devices():
    if WINDOWS:
        return list_devices_windows()
    devs = []
    try:
        raw = subprocess.run(["lsblk", "-J", "-b", "-o",
                              "NAME,PATH,SIZE,MODEL,TYPE,FSTYPE,LABEL,MOUNTPOINT,RM,TRAN,VENDOR"],
                             capture_output=True, text=True, timeout=10).stdout
        data = json.loads(raw)

        def walk(nodes, parent=None):
            for n in nodes:
                if n.get("type") in ("disk", "part", "crypt", "lvm", "raid1", "raid0", "raid5", "md"):
                    if not (n.get("name", "").startswith(("loop", "zram", "ram", "sr"))
                            and n.get("type") == "disk" and not n.get("size")):
                        devs.append({
                            "path": n.get("path") or "/dev/" + n["name"],
                            "name": n.get("name"), "type": n.get("type"),
                            "size": int(n.get("size") or 0),
                            "model": " ".join(x for x in ((n.get("vendor") or "").strip(), (n.get("model") or "").strip())
                                              if x and not re.match(r"^0x[0-9a-f]+$", x, re.I))
                                     or (parent or {}).get("model") or "",
                            "fs": n.get("fstype") or "", "label": n.get("label") or "",
                            "mount": n.get("mountpoint") or "",
                            "removable": str(n.get("rm")) in ("1", "True", "true"),
                            "tran": n.get("tran") or (parent or {}).get("tran") or "",
                            "parent": (parent or {}).get("name", ""),
                        })
                walk(n.get("children") or [], n)

        walk(data.get("blockdevices", []))
    except Exception:
        for name in sorted(os.listdir("/sys/block")):
            if name.startswith(("loop", "ram", "zram")):
                continue
            try:
                size = int(open("/sys/block/%s/size" % name).read()) * 512
            except Exception:
                size = 0
            devs.append({"path": "/dev/" + name, "name": name, "type": "disk", "size": size,
                         "model": "", "fs": "", "label": "", "mount": "", "removable": False,
                         "tran": "", "parent": ""})
    return [d for d in devs if d["size"] > 0 and not d["name"].startswith(("zram", "ram"))]


# ═════════════════════════════════════════════════════════════════════════════
#  Moteur : clonage tolérant aux erreurs + analyse + mosaïque
# ═════════════════════════════════════════════════════════════════════════════

class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.running = False
        self.stop_flag = False
        self.phase = "attente"       # attente | clonage | analyse | termine | erreur | arrete
        self.message = ""
        self.source = ""
        self.size = 0
        self.pos = 0
        self.started = 0.0
        self.cells = [C_UNREAD] * MAP_CELLS
        self.files = []
        self.counts = {}
        self.bad = 0
        self.out_dir = ""
        self.log = []
        self.hashdb = set()
        self.kind = "recup"       # recup | image | partitions
        self.map_size = 0         # taille de référence de la mosaïque (0 = taille de la source)
        self.step = ""            # sous-étape (lecture, empreinte, compression, vérification…)
        self.result = None        # résultat d'un outil (image, partitions…)
        self.dups = 0             # doublons écartés
        self.hashes = {}          # empreinte SHA-256 -> nom (déduplication)
        self.on_tick = None       # rappel de progression (version en ligne)
        self.on_file = None       # rappel à chaque fichier récupéré (version en ligne)

    # ── mosaïque ──
    def mark(self, off, length, state):
        size = self.map_size or self.size
        if size <= 0 or length <= 0:
            return
        a = int(off * MAP_CELLS // size)
        b = int(max(off, off + length - 1) * MAP_CELLS // size)
        for i in range(max(0, a), min(MAP_CELLS - 1, b) + 1):
            if PRIORITY[state] >= PRIORITY[self.cells[i]]:
                self.cells[i] = state

    def say(self, msg, status=None, module="CARVE"):
        """Journal compact : [HH:MM:SS] [STATUT] [MODULE] message."""
        if status is None:
            low = msg.lower()
            status = ("ERR" if low.startswith("erreur") else "FIX" if low.startswith("recollé")
                      else "WARN" if ("arrêt" in low or "abîmée" in low) else "OK")
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        with self.lock:
            self.log.append("[%s] [%-4s] [%s] %s" % (stamp, status, module, msg))
            self.log = self.log[-200:]

    def status(self, since=0):
        with self.lock:
            el = time.time() - self.started if self.started else 0
            speed = self.pos / el if el > 1 else 0
            eta = (self.size - self.pos) / speed if speed > 0 else 0
            return {
                "phase": self.phase, "message": self.message, "running": self.running,
                "source": self.source, "size": self.size, "pos": self.pos,
                "speed": speed, "eta": eta, "elapsed": el, "map": "".join(self.cells),
                "files": self.files[since:], "total_files": len(self.files),
                "counts": self.counts, "bad": self.bad, "out": self.out_dir,
                "log": self.log[-12:], "kind": self.kind, "step": self.step, "result": self.result,
                "dups": self.dups,
            }


JOB = Job()


def human(n):
    for u in ("o", "Ko", "Mo", "Go", "To"):
        if abs(n) < 1024 or u == "To":
            return ("%.1f %s" % (n, u)).replace(".0 ", " ")
        n /= 1024.0


def chown_tree(path, owner):
    if not owner or not hasattr(os, "chown"):
        return
    uid, gid = owner
    for root, dirs, files in os.walk(path):
        for x in [root] + [os.path.join(root, f) for f in files]:
            try:
                os.chown(x, uid, gid)
            except OSError:
                pass


# ── Outils externes de référence, utilisés automatiquement s'ils sont installés ──
TOOLS = {"ddrescue": ("ddrescue",), "smartctl": ("smartctl",), "sleuthkit": ("fls", "fls.exe"),
         "7z": ("7z", "7zz", "7za"), "nvme": ("nvme",), "hdparm": ("hdparm",), "blkdiscard": ("blkdiscard",),
         "cryptsetup": ("cryptsetup",), "ewf": ("ewfexport",)}


def tools_inventory():
    """Outils de référence détectés (affichés dans l'interface et le journal)."""
    if WEB:
        return {}
    return {k: any(shutil.which(x) for x in names) for k, names in TOOLS.items()}


def smart_health(dev):
    """Santé du disque via smartctl (-j). None si l'outil ou le disque ne répond pas."""
    if WEB or not shutil.which("smartctl"):
        return None
    try:
        p = subprocess.run(["smartctl", "-H", "-A", "-i", "-j", dev], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=40)
        d = json.loads(p.stdout or b"{}")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return parse_smart(d)


def parse_smart(d):
    """Résumé SMART : défaillance annoncée, secteurs réalloués / en attente / illisibles, usure NVMe."""
    if not d.get("smart_status") and not d.get("nvme_smart_health_information_log") \
            and not d.get("ata_smart_attributes"):
        return None
    attrs = {a.get("id"): a for a in (d.get("ata_smart_attributes") or {}).get("table", [])}

    def raw(i):
        try:
            return int(((attrs.get(i) or {}).get("raw") or {}).get("value") or 0)
        except (TypeError, ValueError):
            return 0
    nv = d.get("nvme_smart_health_information_log") or {}
    h = {"model": d.get("model_name", ""), "passed": (d.get("smart_status") or {}).get("passed"),
         "reallocated": raw(5), "pending": raw(197), "uncorrectable": raw(198),
         "media_errors": int(nv.get("media_errors") or 0), "used_pct": nv.get("percentage_used"),
         "hours": (d.get("power_on_time") or {}).get("hours")}
    w = []
    if h["passed"] is False:
        w.append("le disque annonce lui-même une défaillance")
    if h["pending"] or h["uncorrectable"]:
        w.append("%d secteur(s) instable(s), %d illisible(s)" % (h["pending"], h["uncorrectable"]))
    if h["reallocated"] >= 10:
        w.append("%d secteurs déjà remplacés" % h["reallocated"])
    if h["media_errors"]:
        w.append("%d erreur(s) de média NVMe" % h["media_errors"])
    if h["used_pct"] is not None and h["used_pct"] >= 100:
        w.append("usure NVMe %d %%" % h["used_pct"])
    h["warnings"] = w
    return h


def _read_ddrescue_map(path):
    """Segments (début, taille, statut) d'un mapfile ddrescue ; [] s'il n'existe pas encore."""
    segs, first = [], True
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for ln in f:
                ln = ln.strip()
                if not ln or ln.startswith("#"):
                    continue
                parts = ln.split()
                if first:                # ligne « position courante, état, passe »
                    first = False
                    continue
                if len(parts) >= 3:
                    segs.append((int(parts[0], 0), int(parts[1], 0), parts[2]))
    except (OSError, ValueError):
        return []
    return segs


def clone_with_ddrescue(src_path, img_path, job):
    """Clonage avec GNU ddrescue (outil de référence) : passe rapide sans grattage, puis
    3 nouvelles tentatives sur les zones abîmées. Le .map permet la reprise après coupure ;
    la mosaïque suit le .map en direct."""
    src = Source(src_path)
    job.size = src.size
    src.close()
    mapfile = img_path + ".map"
    direct = ["-d"] if src_path.startswith("/dev/") else []
    job.say("Clonage avec GNU ddrescue : %s (%s) → %s" % (src_path, human(job.size), img_path), "INFO", "CLONE")
    passes = [["-n"] + direct, ["-r3"] + direct]
    for extra in passes:
        cmd = ["ddrescue", "-f", "--mapfile-interval=1"] + extra + [src_path, img_path, mapfile]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        while proc.poll() is None:
            if job.stop_flag:
                proc.send_signal(signal.SIGINT)      # ddrescue enregistre le .map avant de quitter
            _ddrescue_progress(mapfile, job)
            time.sleep(1)
        _ddrescue_progress(mapfile, job)
        if proc.returncode not in (0,) and not job.stop_flag:
            err = proc.stderr.read().decode("utf-8", "replace").strip()[-300:]
            raise RuntimeError("ddrescue a échoué (code %s) : %s" % (proc.returncode, err))
        if job.stop_flag:
            break
    bad = [(a, n) for a, n, st in _read_ddrescue_map(mapfile) if st == "-"]
    job.bad = sum(n for _a, n in bad) // SECTOR
    if bad:
        job.say("%d zone(s) illisible(s) après 3 essais (%s) — .map conservé pour reprendre : %s"
                % (len(bad), human(sum(n for _a, n in bad)), mapfile), "WARN", "CLONE")
    return bad


def _ddrescue_progress(mapfile, job):
    done = 0
    for a, n, st in _read_ddrescue_map(mapfile):
        if st == "+":
            done += n
            job.mark(a, n, C_DATA)
        elif st == "-":
            job.mark(a, n, C_BAD)
    job.pos = done


def clone_image(src_path, img_path, job, compress=False, verify=False, builtin=False):
    """Copie le disque vers une image en sautant les zones abîmées (méthode ddrescue).

    GNU ddrescue est utilisé s'il est installé (Linux) ; sinon, moteur intégré équivalent
    (turbo.imager : zones saines d'abord, découpage, grattage, carte .map pour reprendre)."""
    if not WEB and not WINDOWS and shutil.which("ddrescue") and not compress and not builtin:
        return clone_with_ddrescue(src_path, img_path, job)
    from turbo.imager import Imager
    states = {"+": C_DATA, "-": C_BAD}

    def on_map(pos, ln, st):
        if st in states:
            job.mark(pos, ln, states[st])

    def on_phase(name, done, total):
        if name != job.step:
            job.step = name
            job.started = time.time()
        job.size, job.pos = total, done

    class _Log:
        def log(self, status, module, msg, **kw):
            extra = " ".join("%s=%s" % kv for kv in kw.items())
            job.say(msg + (" | " + extra if extra else ""), status, module)
    im = Imager(src_path, img_path, compress=compress, verify=verify, logger=_Log(),
                stop=lambda: job.stop_flag, on_map=on_map, on_phase=on_phase)
    _s = Source(src_path)
    job.map_size = _s.size
    _s.close()
    job.say("Image de %s (%s) vers %s" % (src_path, human(job.map_size), im.dest), "INFO", "CLONE")
    res = im.run()
    job.result = res
    job.bad = res["bad_bytes"] // SECTOR
    return [tuple(z) for z in res["bad_zones"]]


def native_recover(source, out_root, job, hashdb, include_live=False):
    """Fichiers supprimés avec leur nom, sans outil externe (FAT, exFAT, NTFS)."""
    from turbo import fs_undelete, partitions
    src = Source(source)
    try:
        an = partitions.analyze(src)
        vols = [(p["start"], ("partition%d" % p["index"]) if p["index"] else "volume") for p in an["partitions"]]
        lines = ["Mosaïk — analyse des partitions (moteur intégré)", "", "Table : %s" % an["scheme"]]
        for p in an["partitions"]:
            lines.append("  #%s  %-28s %-10s début %s  taille %s" % (p["index"], p["type"], p.get("fs", ""),
                                                                    human(p["start"]), human(p["size"])))
        lines += [""] + ["Anomalie : " + x for x in an["problems"]] + ["Note : " + x for x in an["notes"]]
        with open(os.path.join(out_root, "partitions.txt"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        for pb in an["problems"]:
            job.say("Partitions : %s" % pb, "WARN", "PART")
        if not vols:
            vols = [(0, "volume")]
        base = os.path.join(out_root, "Noms d'origine")

        def on_file(rec):
            md5, sha = file_hashes(rec["dest"])
            job.hashes.setdefault(sha, os.path.basename(rec["dest"]))   # le carving n'enregistrera pas de doublon
            ext = os.path.splitext(rec["dest"])[1].lower().lstrip(".")
            with job.lock:
                job.counts["Noms d'origine"] = job.counts.get("Noms d'origine", 0) + 1
                job.files.append({"id": len(job.files), "name": os.path.basename(rec["dest"]),
                                  "cat": "Noms d'origine", "ext": ext, "size": rec["size"], "status": rec["status"],
                                  "frags": 0, "offset": -1, "note": rec["note"], "path": rec["dest"], "cell": -1,
                                  "md5": md5, "sha256": sha, "known": bool(hashdb) and (md5 in hashdb or sha in hashdb),
                                  "origin": rec["path"]})
            job.message = "Extraction : %s" % rec["path"]
            if job.on_file:
                job.on_file(job.files[-1])
        out = fs_undelete.recover(src, vols, base, include_live=include_live, stop=lambda: job.stop_flag,
                                  on_file=on_file, log=lambda msg: job.say(msg, "INFO", "UNDEL"))
        job.message = ""
        return len(out)
    finally:
        src.close()


def run_scan(cfg, job):
    owner = cfg.get("owner")
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_root = os.path.join(cfg["out"], "mosaik-" + stamp)
    os.makedirs(out_root, exist_ok=True)
    job.out_dir = out_root
    source = cfg["source"]
    hashdb = set()
    try:
        if cfg.get("hashdb"):
            hashdb = load_hashdb(os.path.expanduser(cfg["hashdb"]))
            job.say("Base de hachages chargée : %d empreintes" % len(hashdb))
        job.hashdb = hashdb
        container = source.lower().endswith(CONTAINER_EXT)
        if container:
            if not shutil.which("img_cat"):
                raise RuntimeError("Les images E01 / VHD / VMDK / AFF nécessitent The Sleuth Kit (%s)." % tsk_install_hint())
            cfg["clone"] = False
        if not WEB and not WINDOWS and source.startswith("/dev/"):
            health = smart_health(source)
            if health and health["warnings"]:
                job.say("SMART : %s — %s" % (" ; ".join(health["warnings"]),
                        "clonage en cours, bonne décision" if cfg.get("clone")
                        else "cochez « Le disque est abîmé » pour ne le lire qu'une fois"), "WARN", "SMART")
            elif health:
                job.say("SMART : disque en bonne santé%s" % (
                    " (%s h de fonctionnement)" % health["hours"] if health.get("hours") else ""), "OK", "SMART")
        if cfg.get("clone"):
            job.phase = "clonage"
            img = os.path.join(out_root, "image-disque.img")
            st = shutil.disk_usage(out_root)
            _s = Source(source)
            src_size = _s.size
            _s.close()
            if st.free < src_size + 64 * 1024 * 1024:
                raise RuntimeError("Pas assez de place pour l'image : il faut %s, il reste %s"
                                   % (human(src_size), human(st.free)))
            job.started = time.time()
            clone_image(source, img, job)
            if job.stop_flag:
                raise KeyboardInterrupt
            job.say("Image créée. Les fichiers seront extraits de l'image (le disque n'est plus sollicité).")
            job.step = ""
            source = img
            job.cells = [c if c == C_BAD else C_UNREAD for c in job.cells]

        if cfg.get("tsk", True) and not job.stop_flag and not WEB:
            job.phase = "noms"
            job.started = time.time()
            if tsk_available() and not cfg.get("native") and not source.lower().endswith(".gz"):
                job.say("The Sleuth Kit : recherche des fichiers supprimés avec leur nom d'origine")
                n = tsk_recover(source, out_root, job, hashdb)
            else:
                job.say("Moteur intégré : recherche des fichiers supprimés avec leur nom (FAT, exFAT, NTFS)", "INFO", "UNDEL")
                n = native_recover(source, out_root, job, hashdb, bool(cfg.get("include_live")))
            job.say("%d fichier(s) récupéré(s) avec leur nom d'origine" % n)
        if container and cfg.get("carve", True) and not job.stop_flag:
            raw = os.path.join(out_root, "image-brute.img")
            job.say("Conversion de l'image %s en image brute pour la recherche par signature…" % os.path.basename(source))
            with open(raw, "wb") as fh:
                subprocess.run(["img_cat", source], stdout=fh, stderr=subprocess.DEVNULL)
            source = raw
        if not cfg.get("carve", True) or job.stop_flag:
            write_report(out_root, job)
            chown_tree(out_root, owner)
            job.phase = "arrete" if job.stop_flag else "termine"
            job.pos = job.size
            return
        job.phase = "analyse"
        src = Source(source, on_bad=lambda o, n: job.mark(o, n, C_BAD))
        job.size, job.pos, job.started = src.size, 0, time.time()
        families = set(cfg.get("types") or FAMILIES.keys())
        gaps = GapSearch(cluster=int(cfg.get("cluster", 4096)),
                         max_gap_clusters=int(cfg.get("max_gap", 1024)))
        carv = Carvers(src, gaps, stop=lambda: job.stop_flag)
        min_size = int(cfg.get("min_size", 2048))
        aligned = cfg.get("aligned", True)
        sigs = [s for s in SIGNATURES if s[2] in families]
        by2 = {}
        for prefix, rel, fam in sigs:
            key = prefix[:2] if rel == 0 else None
            by2.setdefault(key, []).append((prefix, rel, fam))
        job.say("Analyse de %s (%s) — %d formats recherchés" % (source, human(src.size), len(families)))
        skip_until = 0
        pos = 0
        seen = set()
        # Lecture anticipée : le bloc suivant est lu pendant l'analyse du bloc courant
        def fetch(p):
            return src._raw(p, min(SCAN_CHUNK, src.size - p)) if p < src.size else b""

        class _Now:                          # navigateur : pas de fil d'exécution
            def __init__(self, v): self.v = v
            def result(self): return self.v

        if WEB:
            pool = None
            submit = lambda p: _Now(fetch(p))
        else:
            from concurrent.futures import ThreadPoolExecutor
            pool = ThreadPoolExecutor(max_workers=1)
            submit = lambda p: pool.submit(fetch, p)
        fut = submit(0)
        while pos < src.size and not job.stop_flag:
            if job.on_tick:
                job.on_tick()
            cur = fut.result()
            if not cur:
                break
            main = len(cur)
            fut = submit(pos + main)
            if not cur.strip(b"\0"):          # zone vide : rien à chercher
                job.mark(pos, main, C_EMPTY)
                pos += main
                job.pos = pos
                continue
            job.mark(pos, main, C_DATA)
            cands = []
            if aligned:
                blk = cur
                start = (-pos) % SECTOR
                for i in range(start, main, SECTOR):
                    for prefix, rel, fam in by2.get(blk[i:i + 2], ()):
                        if blk.startswith(prefix, i):
                            cands.append((pos + i, fam))
                    for prefix, rel, fam in by2.get(None, ()):
                        if blk.startswith(prefix, i + rel):
                            cands.append((pos + i, fam))
            else:
                blk = cur + src._raw(pos + main, 64) if pos + main < src.size else cur
                for prefix, rel, fam in sigs:
                    i = blk.find(prefix)
                    while i != -1 and i < main + rel:
                        if i - rel >= 0:
                            cands.append((pos + i - rel, fam))
                        i = blk.find(prefix, i + 1)
                cands.sort()
            for off, fam in cands:
                if job.stop_flag:
                    break
                if off < skip_until or off in seen:
                    continue
                seen.add(off)
                try:
                    res = getattr(carv, fam)(off)
                except Exception:
                    res = None
                if not res or res.size < min_size:
                    continue
                save_file(res, off, src, out_root, job, cfg.get("dedup", True))
                f0 = res.frags[0]
                if res.status == "complet" and len(res.frags) == 1:
                    skip_until = max(skip_until, f0[0] + f0[1])
                elif res.status == "reconstruit":
                    skip_until = max(skip_until, f0[0] + f0[1])
            if len(seen) > 100000:
                seen = set(x for x in seen if x >= pos)
            pos += main
            job.pos = pos
        if pool:
            pool.shutdown(wait=True)
        job.bad = max(job.bad, src.bad_sectors)
        src.close()
        write_report(out_root, job)
        chown_tree(out_root, owner)
        if job.stop_flag:
            job.phase = "arrete"
            job.say("Analyse arrêtée. %d fichier(s) déjà récupéré(s)." % len(job.files))
        else:
            job.phase = "termine"
            job.pos = job.size
            job.say("Terminé : %d fichier(s) récupéré(s)%s" % (len(job.files), "" if WEB else " dans " + out_root))
    except KeyboardInterrupt:
        job.phase = "arrete"
        chown_tree(out_root, owner)
    except Exception as e:
        job.phase = "erreur"
        job.message = str(e)
        job.say("Erreur : %s" % e)
        chown_tree(out_root, owner)
    finally:
        job.running = False


def save_file(res, off, src, out_root, job, dedup=True):
    cat, state = CATEGORY.get(res.ext, ("Autres", C_DATA))
    folder = os.path.join(out_root, cat, res.ext.upper())
    os.makedirs(folder, exist_ok=True)
    suffix = {"complet": "", "reconstruit": "_reconstruit", "partiel": "_partiel"}[res.status]
    name = "%s_%012x%s.%s" % (res.ext, off, suffix, res.ext)
    path = os.path.join(folder, name)
    with open(path, "wb") as f:
        for a, ln in res.frags:
            p = a
            while p < a + ln:
                n = min(4 * 1024 * 1024, a + ln - p)
                f.write(src.read(p, n))
                p += n
        if res.tail:
            f.write(res.tail)
    for a, ln in res.frags:
        job.mark(a, ln, C_FRAG if len(res.frags) > 1 else state)
    md5, sha = file_hashes(path)
    if dedup and sha in job.hashes:
        os.remove(path)
        for d in (folder, os.path.dirname(folder)):     # dossier resté vide
            try:
                os.rmdir(d)
            except OSError:
                break
        with job.lock:
            job.dups += 1
        job.say("Doublon écarté : %s identique à %s" % (name, job.hashes[sha]), "DUP")
        return
    job.hashes[sha] = name
    known = md5 in job.hashdb or sha in job.hashdb
    with job.lock:
        job.counts[cat] = job.counts.get(cat, 0) + 1
        job.files.append({
            "id": len(job.files), "name": name, "cat": cat, "ext": res.ext,
            "size": res.size, "status": res.status, "frags": len(res.frags),
            "offset": off, "note": res.note, "path": path,
            "cell": int(off * MAP_CELLS // max(1, job.size)),
            "md5": md5, "sha256": sha, "known": known, "origin": "",
        })
    if len(res.frags) > 1:
        job.say("Recollé : %s (%d fragments)" % (name, len(res.frags)))
    if job.on_file:
        job.on_file(job.files[-1])


def write_report(out_root, job):
    with open(os.path.join(out_root, "rapport.csv"), "w", encoding="utf-8") as f:
        f.write("fichier;chemin_origine;type;taille;etat;fragments;position_sur_disque;md5;sha256;connu_base_hachage;dossier\n")
        for x in job.files:
            f.write('"%s";"%s";%s;%d;%s;%d;%d;%s;%s;%s;"%s"\n' % (
                x["name"].replace('"', "'"), x.get("origin", "").replace('"', "'"), x["ext"], x["size"],
                x["status"], x["frags"], x["offset"], x.get("md5", ""), x.get("sha256", ""),
                "oui" if x.get("known") else "non", os.path.dirname(x["path"])))
    with open(os.path.join(out_root, "LISEZMOI.txt"), "w", encoding="utf-8") as f:
        f.write("Récupération réalisée avec %s %s (Pixel's ASBL)\n" % (APP, VERSION))
        f.write("Source : %s\nDate : %s\nFichiers : %d\n\n" % (job.source, datetime.datetime.now(), len(job.files)))
        f.write("États :\n  complet      = fichier retrouvé en un seul morceau, vérifié\n"
                "  reconstruit  = fichier fragmenté, morceaux recollés (à vérifier en l'ouvrant)\n"
                "  partiel      = une partie manque ; le début du fichier est souvent utilisable\n\n"
                "Dossier « Noms d'origine » : fichiers supprimés retrouvés avec leur nom et leur dossier\n"
                "  (via The Sleuth Kit). chronologie.csv : activité des fichiers, à ouvrir dans un tableur.\n"
                "Autres dossiers : fichiers retrouvés par signature ; le nom indique le type et la position.\n"
                "rapport.csv contient les empreintes MD5/SHA-256 de chaque fichier.\n")


# ═════════════════════════════════════════════════════════════════════════════
#  Serveur web local (interface)
# ═════════════════════════════════════════════════════════════════════════════

TOKEN = secrets.token_urlsafe(24)
PREVIEW_MIME = {"jpg": "image/jpeg", "png": "image/png", "gif": "image/gif", "bmp": "image/bmp",
                "webp": "image/webp", "avif": "image/avif", "pdf": "application/pdf", "mp3": "audio/mpeg",
                "wav": "audio/wav", "ogg": "audio/ogg", "opus": "audio/ogg", "flac": "audio/flac",
                "m4a": "audio/mp4", "mp4": "video/mp4", "m4v": "video/mp4", "webm": "video/webm",
                "mov": "video/quicktime", "txt": "text/plain; charset=utf-8"}
DEFAULT_OUT = os.path.expanduser("~/Mosaik-recuperation")
OWNER = None


class Handler(BaseHTTPRequestHandler):
    server_version = "Mosaik/" + VERSION

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if "Cache-Control" not in (extra or {}):
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self, q):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False   # protection contre le « DNS rebinding »
        tok = self.headers.get("X-Mosaik-Token") or (q.get("t") or [""])[0]
        return secrets.compare_digest(tok, TOKEN)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path in ("/logo.svg", "/favicon.svg"):
            try:
                with open(os.path.join(HERE, "assets", "mosaik-icon.svg"), "rb") as f:
                    return self._send(200, f.read(), "image/svg+xml")
            except OSError:
                return self._send(404, b"")
        m = re.match(r"^/fonts/((?:Poppins-(?:Light|Regular|Medium|Bold)|InstrumentSans-(?:Regular|SemiBold)|"
                     r"PlusJakartaSans-(?:Regular|Medium|SemiBold)|JetBrainsMono-(?:Regular|SemiBold))\.woff2)$", u.path)
        if m:
            try:
                with open(os.path.join(HERE, "assets", "fonts", m.group(1)), "rb") as f:
                    return self._send(200, f.read(), "font/woff2", {"Cache-Control": "max-age=86400"})
            except OSError:
                return self._send(404, b"")
        if not self._authorized(q):
            return self._send(403, "Accès refusé : ouvrez Mosaïk via le lien affiché au démarrage.",
                              "text/plain; charset=utf-8")
        if u.path == "/":
            with open(os.path.join(HERE, "ui.html"), "r", encoding="utf-8") as f:
                html = f.read().replace("__TOKEN__", TOKEN).replace("__VERSION__", VERSION)
            return self._send(200, html, "text/html; charset=utf-8",
                              {"Content-Security-Policy": "default-src 'self'; img-src 'self' blob:; font-src 'self'; "
                               "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'"})
        if u.path == "/api/ping":                    # l'interface signale qu'elle est toujours ouverte
            LIFE["ping"] = time.time()
            return self._send(200, {"ok": True})
        if u.path == "/api/info":
            return self._send(200, {"native": bool(LIFE["window"]), "version": VERSION, "root": is_admin(), "windows": WINDOWS,
                                    "out": DEFAULT_OUT, "families": FAMILIES, "groups": FAMILY_GROUPS,
                                    "tools": tools_inventory(), "platform": sys.platform,
                                    "tsk": tsk_available(), "tsk_hint": tsk_install_hint()})
        if u.path == "/api/health":
            return self._send(*health_api((q.get("dev") or [""])[0]))
        if u.path == "/api/report/client":
            p = REPORT["path"]
            if p and os.path.exists(p):
                with open(p, "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            return self._send(404, "Aucun rapport", "text/plain; charset=utf-8")
        if u.path == "/api/smart":
            dev = (q.get("dev") or [""])[0]
            ok = any(d["path"] == dev for d in list_devices())   # seulement un disque de la liste
            return self._send(200, (smart_health(dev) if ok else None) or {})
        if u.path == "/api/turbo/status":
            return self._send(200, TURBO.status() if TURBO else {"phase": "attente", "running": False, "log": []})
        if u.path == "/api/turbo/search":
            return self._send(*turbo_search(q))
        if u.path == "/api/turbo/report":
            p = (TURBO.reports or {}).get("html") if TURBO else None
            if p and os.path.exists(p):
                with open(p, "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            return self._send(404, "Aucun rapport", "text/plain; charset=utf-8")
        if u.path == "/api/sanitize/devices":
            from turbo import sanitize
            return self._send(200, {"devices": sanitize.candidates(), "status": sanitize.status(),
                                    "supported": not WEB, "windows": WINDOWS, "root": is_admin()})
        if u.path == "/api/sanitize/status":
            from turbo import sanitize
            return self._send(200, sanitize.status())
        if u.path == "/api/devices":
            return self._send(200, list_devices())
        if u.path == "/api/status":
            return self._send(200, JOB.status(int((q.get("since") or ["0"])[0])))
        if u.path == "/api/file":
            try:
                fid = int((q.get("id") or ["-1"])[0])
                rec = JOB.files[fid]
                with open(rec["path"], "rb") as f:
                    data = f.read(30 * 1024 * 1024)
                mime = PREVIEW_MIME.get(rec["ext"], "application/octet-stream")
                extra = {"Content-Disposition": "inline"} if rec["ext"] in PREVIEW_MIME else \
                    {"Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(rec["name"])}
                return self._send(200, data, mime, extra)
            except Exception:
                return self._send(404, b"")
        return self._send(404, {"erreur": "inconnu"})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if not self._authorized({}):
            return self._send(403, {"erreur": "accès refusé"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
        except ValueError:
            return self._send(400, {"erreur": "requête invalide"})
        if u.path == "/api/start":
            return self._send(*start_job(body))
        if u.path == "/api/turbo/start":
            return self._send(*turbo_start(body))
        if u.path == "/api/turbo/stop":
            if TURBO:
                TURBO.stop()
            return self._send(200, {"ok": True})
        if u.path == "/api/turbo/open":
            from turbo.index_locator import locate_and_open
            return self._send(200, {"ok": bool(locate_and_open(body.get("path") or ""))})
        if u.path == "/api/image/start":
            return self._send(*start_image(body))
        if u.path.startswith("/api/partitions/"):
            return self._send(*partitions_api(u.path, body))
        if u.path == "/api/report/client":
            return self._send(*report_api(body))
        if u.path == "/api/sanitize/stop":
            from turbo import sanitize
            return self._send(200, {"ok": sanitize.request_stop()})
        if u.path in ("/api/sanitize/plan", "/api/sanitize/start"):
            return self._send(*sanitize_api(u.path, body))
        if u.path == "/api/quit":
            JOB.stop_flag = True
            threading.Thread(target=lambda: (time.sleep(0.4), close_window(), time.sleep(0.4), bye()), daemon=True).start()
            return self._send(200, {"ok": True})
        if u.path == "/api/focus":                   # un 2e lancement demande de remettre la fenêtre devant
            threading.Thread(target=focus_window, daemon=True).start()
            return self._send(200, {"ok": True, "native": bool(LIFE["window"])})
        if u.path == "/api/stop":
            JOB.stop_flag = True
            JOB.say("Arrêt demandé…")
            return self._send(200, {"ok": True})
        return self._send(404, {"erreur": "inconnu"})


TURBO = None          # exécution « Organiser & rechercher » en cours ou terminée


def turbo_start(cfg):
    global TURBO
    if TURBO and TURBO.running:
        return 409, {"erreur": "Un tri est déjà en cours."}
    src = (cfg.get("source") or "").strip()
    dest = os.path.expanduser((cfg.get("dest") or "").strip() or os.path.join(DEFAULT_OUT, "Tri"))
    if not src or not (os.path.exists(src) or "://" in src or src.startswith("//")):
        return 400, {"erreur": "Source introuvable : %s" % src}
    if os.path.exists(src) and not os.path.isdir(src) and same_physical_device(src, dest):
        return 400, {"erreur": "La destination est sur le support à traiter : choisissez un autre disque."}
    try:
        os.makedirs(dest, exist_ok=True)
    except OSError as e:
        return 400, {"erreur": "Destination impossible : %s" % e}
    from turbo.pipeline import TurboRun
    from turbo.sector_reader import parse_offset
    from turbo.dense_logger import DenseLogger
    c = {"source": src, "dest": dest, "move": bool(cfg.get("move")) and os.path.isdir(src),
         "key": cfg.get("key") or None, "include_deleted": cfg.get("include_deleted", True),
         "check": bool(cfg.get("check")), "repair": bool(cfg.get("repair")),
         "force_sectors": bool(cfg.get("force_sectors")), "sector_size": int(cfg.get("sector_size") or 512),
         "offset_start": parse_offset(str(cfg.get("offset_start") or "0")) or 0,
         "offset_end": parse_offset(str(cfg["offset_end"])) if cfg.get("offset_end") else None,
         "retries": int(cfg.get("retries") or 1), "map_path": cfg.get("map_path") or None,
         "retry_bad_only": bool(cfg.get("retry_bad_only")), "carve": cfg.get("carve", True),
         "workers": int(cfg["workers"]) if cfg.get("workers") else None}
    log = DenseLogger("TURBO", file=os.path.join(dest, "mosaik.log"))
    TURBO = TurboRun(c, logger=log)

    def go():
        try:
            TURBO.run()
        finally:
            chown_tree(dest, OWNER)
    threading.Thread(target=go, daemon=True).start()
    return 200, {"ok": True, "dest": dest}


def _sanitize_protected():
    """Dossiers qui ne doivent jamais se trouver sur un disque à effacer."""
    paths = [DEFAULT_OUT, JOB.out_dir, os.path.join(DEFAULT_OUT, "Tri")]
    if WINDOWS:                                  # certificats et journal de l'exe
        paths += [_sanitize_certs_dir(), os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Mosaik")]
    if TURBO:
        paths.append(TURBO.cfg.get("dest"))
    return [p for p in paths if p]


def _sanitize_certs_dir():
    return os.path.join(os.path.dirname(DEFAULT_OUT.rstrip("/\\")) or DEFAULT_OUT, "Mosaik-effacements")


def sanitize_api(path, body):
    """Effacement sécurisé : plan (aucune écriture) puis lancement confirmé."""
    from turbo import sanitize
    if JOB.running or (TURBO and TURBO.running):
        return 409, {"erreur": "Une récupération ou un tri est en cours : attendez la fin avant d'effacer un disque."}
    try:
        if path == "/api/sanitize/plan":
            plan = sanitize.make_plan(body.get("device") or "", body.get("method") or None, _sanitize_protected())
            keep = ("device", "model", "serial", "size", "rotational", "methods", "method", "label", "guarantee",
                    "problems", "notes", "confirm_phrase", "commands", "token", "frozen", "choices", "transport",
                    "sector_size", "volumes", "nvme_sanitize", "ssd")
            return 200, {k: plan.get(k) for k in keep}
        from turbo.dense_logger import DenseLogger
        certs = _sanitize_certs_dir()
        os.makedirs(certs, exist_ok=True)
        log = DenseLogger("SANITIZE", file=os.path.join(certs, "mosaik-effacements.log"))
        sanitize.execute(body.get("token") or "", body.get("confirm") or "", logger=log,
                         report_dir=certs,
                         protected_paths=_sanitize_protected())
        return 200, {"ok": True}
    except sanitize.SanitizeError as e:
        return 400, {"erreur": str(e)}


def turbo_search(q):
    from turbo.index_locator import Index
    from turbo.pipeline import INDEX_NAME
    dest = (q.get("dest") or [""])[0] or (TURBO.cfg["dest"] if TURBO else "")
    db = os.path.join(dest, INDEX_NAME)
    if not dest or not os.path.exists(db):
        return 404, {"erreur": "Aucun index dans ce dossier. Lancez d'abord un tri."}
    idx = Index(db)
    try:
        res = idx.search((q.get("q") or [""])[0], limit=200)
    finally:
        idx.close()
    return 200, {"results": res, "dest": dest}


def start_job(cfg):
    if JOB.running:
        return 409, {"erreur": "Une tâche est déjà en cours : attendez la fin ou arrêtez-la."}
    src = (cfg.get("source") or "").strip()
    out = os.path.expanduser((cfg.get("out") or DEFAULT_OUT).strip())
    try:
        fd = os.open(src, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
        os.close(fd)
    except FileNotFoundError:
        return 400, {"erreur": "Source introuvable : %s" % src}
    except PermissionError as e:
        message = "Accès en lecture refusé pour %s (%s)." % (src, e)
        if not is_admin():
            message += " Relancez Mosaïk avec les droits administrateur."
        return 400, {"erreur": message}
    except OSError as e:
        return 400, {"erreur": "Ouverture en lecture impossible pour %s (%s)." % (src, e)}
    try:
        os.makedirs(out, exist_ok=True)
    except OSError as e:
        return 400, {"erreur": "Dossier de sortie impossible : %s" % e}
    if same_physical_device(src, out):
        return 400, {"erreur": "Le dossier de sortie est sur le disque à récupérer ! "
                               "Choisissez un autre disque (clé USB, disque externe…) pour ne rien écraser."}
    if os.path.realpath(out).startswith(os.path.realpath(src) + os.sep):
        return 400, {"erreur": "Dossier de sortie invalide."}
    JOB.reset()
    JOB.running = True
    JOB.source = src
    cfg = dict(cfg, source=src, out=out, owner=OWNER)
    if OWNER and hasattr(os, "chown"):
        try:
            os.chown(out, *OWNER)
        except OSError:
            pass
    threading.Thread(target=run_scan, args=(cfg, JOB), daemon=True).start()
    return 200, {"ok": True}


# ═════════════════════════════════════════════════════════════════════════════
#  Outils 4.0 : image disque, partitions, santé, rapport client
# ═════════════════════════════════════════════════════════════════════════════

LAST = {"health": None, "partitions": None, "image": None}   # pour le rapport client


def _check_readable(src):
    try:
        if src.lower().endswith(".gz") and os.path.exists(src + ".idx"):
            return None
        fd = os.open(src, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
        os.close(fd)
    except FileNotFoundError:
        return "Source introuvable : %s" % src
    except PermissionError as e:
        return "Accès en lecture refusé pour %s (%s).%s" % (
            src, e, "" if is_admin() else " Relancez Mosaïk avec les droits administrateur.")
    except OSError as e:
        return "Ouverture en lecture impossible pour %s (%s)." % (src, e)
    return None


def _busy():
    if JOB.running:
        return 409, {"erreur": "Une tâche est déjà en cours : attendez la fin ou arrêtez-la."}
    return None


def start_image(cfg):
    """Image disque secteur par secteur (zones saines d'abord, carte .map, reprise, empreintes)."""
    b = _busy()
    if b:
        return b
    src = (cfg.get("source") or "").strip()
    err = _check_readable(src)
    if err:
        return 400, {"erreur": err}
    dest_dir = os.path.expanduser((cfg.get("dest") or os.path.join(DEFAULT_OUT, "Images")).strip())
    try:
        os.makedirs(dest_dir, exist_ok=True)
    except OSError as e:
        return 400, {"erreur": "Dossier de destination impossible : %s" % e}
    if same_physical_device(src, dest_dir):
        return 400, {"erreur": "La destination est sur le disque à copier ! Choisissez un autre disque."}
    s = Source(src)
    size = s.size
    s.close()
    base = re.sub(r"[^A-Za-z0-9_.-]+", "_", re.split(r"[\\/]", src.rstrip("\\/:"))[-1]).strip("._") or "disque"
    base = re.sub(r"(\.(img|dd|raw|iso|bin|gz|e01|vhdx?|vmdk))+$", "", base, flags=re.I) or "disque"
    img = os.path.join(dest_dir, "image-%s.img" % base)
    if os.path.exists(img) and not os.path.exists(img + ".map"):
        img = os.path.join(dest_dir, "image-%s-%s.img" % (base, datetime.datetime.now().strftime("%Y%m%d-%H%M%S")))
    resume = os.path.exists(img + ".map")
    if os.path.exists(img + ".json") and resume:
        try:
            with open(img + ".json", encoding="utf-8") as f:
                if not json.load(f).get("interrupted"):
                    img = os.path.join(dest_dir, "image-%s-%s.img" % (base, datetime.datetime.now().strftime("%Y%m%d-%H%M%S")))
                    resume = False
        except (OSError, ValueError):
            pass
    free = shutil.disk_usage(dest_dir).free
    need = size + (size // 2 if cfg.get("compress") else 0) - (os.path.getsize(img) if resume and os.path.exists(img) else 0)
    if free < need:
        return 400, {"erreur": "Pas assez de place : il faut environ %s, il reste %s." % (human(need), human(free))}
    JOB.reset()
    JOB.running, JOB.kind, JOB.source, JOB.out_dir = True, "image", src, dest_dir
    JOB.phase, JOB.size, JOB.map_size, JOB.started = "clonage", size, size, time.time()

    def go():
        try:
            if resume:
                JOB.say("Reprise de la copie interrompue (%s)" % os.path.basename(img), "INFO", "IMAGE")
            clone_image(src, img, JOB, compress=bool(cfg.get("compress")), verify=cfg.get("verify", True),
                        builtin=True)     # moteur intégré : carte .map, empreintes et vérification
            res = JOB.result or {}
            LAST["image"] = res
            if JOB.stop_flag or res.get("interrupted"):
                JOB.phase = "arrete"
                JOB.say("Copie interrompue : relancez « Image disque » avec la même source et la même "
                        "destination pour reprendre où elle s'est arrêtée.", "WARN", "IMAGE")
            elif res.get("verified") is False:
                JOB.phase = "erreur"
                JOB.message = "La vérification de l'image a échoué."
            else:
                JOB.phase = "termine"
                JOB.say("Image terminée : %s" % (res.get("final") or img), "OK", "IMAGE")
        except Exception as e:
            JOB.phase, JOB.message = "erreur", str(e)
            JOB.say("Erreur : %s" % e, "ERR", "IMAGE")
        finally:
            chown_tree(dest_dir, OWNER)
            JOB.running = False
    threading.Thread(target=go, daemon=True).start()
    return 200, {"ok": True, "image": img, "resume": resume}


def _part_reader(src):
    """Lecteur pour les partitions : lectures directes et alignées (pas de cache de 1 Mio,
    sinon la recherche « rapide » relirait tout le disque) ; Source pour les .img.gz."""
    from turbo import partitions
    if src.lower().endswith(".gz") and os.path.exists(src + ".idx"):
        return Source(src)
    return partitions.FileReader(src)


def partitions_api(path, body):
    from turbo import partitions
    src = (body.get("source") or "").strip()
    err = _check_readable(src)
    if err:
        return 400, {"erreur": err}
    if path == "/api/partitions/analyze":
        s = _part_reader(src)
        try:
            res = partitions.analyze(s)
        finally:
            s.close()
        LAST["partitions"] = res
        return 200, res
    if path == "/api/partitions/scan":
        b = _busy()
        if b:
            return b
        JOB.reset()
        JOB.running, JOB.kind, JOB.source, JOB.phase, JOB.started = True, "partitions", src, "analyse", time.time()

        def go():
            s = _part_reader(src)
            try:
                JOB.size = s.size
                an = partitions.analyze(s)
                JOB.say("Table actuelle : %s, %d partition(s), %d anomalie(s)" % (
                    an["scheme"], len(an["partitions"]), len(an["problems"])), "INFO", "PART")

                def prog(done, total):
                    JOB.pos = done
                    JOB.mark(0, done, C_EMPTY)
                cands = partitions.scan(s, deep=bool(body.get("deep")), stop=lambda: JOB.stop_flag, progress=prog)
                for c in cands:
                    JOB.mark(c["start"], c["size"], C_DOC)
                    JOB.say("Trouvé : %s %s à %s (%s) — %s" % (c["fs"], c["label"], human(c["start"]),
                                                                human(c["size"]), c["found_by"]), "OK", "PART")
                JOB.result = {"analysis": an, "candidates": cands}
                LAST["partitions"] = an
                JOB.phase = "arrete" if JOB.stop_flag else "termine"
                JOB.pos = JOB.size
            except Exception as e:
                JOB.phase, JOB.message = "erreur", str(e)
                JOB.say("Erreur : %s" % e, "ERR", "PART")
            finally:
                s.close()
                JOB.running = False
        threading.Thread(target=go, daemon=True).start()
        return 200, {"ok": True}
    if path == "/api/partitions/repair":
        mode = body.get("mode") or ""
        target = body.get("target") or "export"
        s = _part_reader(src)
        try:
            an = partitions.analyze(s)
            chosen = [c for c in (body.get("chosen") or []) if isinstance(c, dict)]
            for c in chosen:
                c["start"], c["size"] = int(c["start"]), int(c["size"])
            plan = partitions.plan_repair(s, an, mode, chosen)
        except (ValueError, KeyError, TypeError) as e:
            return 400, {"erreur": str(e)}
        finally:
            s.close()
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            if target == "copy":
                if partitions.is_device(src):
                    return 400, {"erreur": "La source est un disque : créez d'abord une image (outil « Image disque ») "
                                           "ou exportez la table en fichiers."}
                root, ext = os.path.splitext(src)
                copy = "%s-reparee-%s%s" % (root, stamp, ext or ".img")
                shutil.copyfile(src, copy)
                done = partitions.write_tables(plan["writes"], image_path=copy)
                msg = "Copie réparée : %s (l'image d'origine n'a pas été modifiée)." % copy
            elif target == "image":
                img = os.path.expanduser((body.get("image") or "").strip())
                if not img or not os.path.isfile(img):
                    return 400, {"erreur": "Indiquez le fichier image (clone) à réparer."}
                if os.path.realpath(img) == os.path.realpath(src):
                    return 400, {"erreur": "Mosaïk ne modifie pas la source analysée : choisissez « Réparer une copie »."}
                done = partitions.write_tables(plan["writes"], image_path=img)
                msg = "Table écrite dans l'image %s." % img
            else:
                d = os.path.join(DEFAULT_OUT, "Partitions-%s" % stamp)
                done = partitions.write_tables(plan["writes"], export_dir=d, source_label=src)
                chown_tree(d, OWNER)
                msg = "Table exportée dans %s (avec mode d'emploi). Rien n'a été écrit sur le disque." % d
        except (OSError, ValueError, PermissionError) as e:
            return 400, {"erreur": str(e)}
        return 200, {"ok": True, "summary": plan["summary"], "message": msg, "files": done}
    return 404, {"erreur": "inconnu"}


def health_api(dev):
    from turbo import health
    devs = list_devices()
    if not any(d["path"] == dev for d in devs):
        return 200, health.unavailable("La santé SMART se lit sur un disque branché, pas sur une image.")
    disk = dev
    for d in devs:
        if d["path"] == dev and d.get("parent"):
            disk = next((x["path"] for x in devs if x["name"] == d["parent"]), dev)
    h = health.check(disk)
    h["device"] = disk
    LAST["health"] = h
    return 200, h


REPORT = {"path": None}


def report_api(body):
    from turbo import client_report
    files = [{k: f.get(k) for k in ("name", "cat", "status", "size", "origin", "ext")} for f in JOB.files]
    data = {"client": (body.get("client") or "")[:200], "technicien": (body.get("technicien") or "")[:200],
            "notes": (body.get("notes") or "")[:4000], "version": VERSION,
            "job": {"source": JOB.source, "size": JOB.map_size or JOB.size, "files": files, "dups": JOB.dups},
            "health": LAST["health"] if body.get("health", True) else None,
            "partitions": LAST["partitions"] if body.get("partitions", True) else None,
            "image": LAST["image"] if body.get("image", True) else None}
    out = JOB.out_dir if JOB.kind == "recup" and JOB.out_dir else os.path.join(DEFAULT_OUT, "Rapports")
    try:
        path = client_report.write(data, out, "rapport-client-%s.html" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    except OSError as e:
        return 400, {"erreur": str(e)}
    chown_tree(out, OWNER)
    REPORT["path"] = path
    return 200, {"ok": True, "path": path}


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def open_browser(url):
    """Ouvre le navigateur en tant qu'utilisateur normal (jamais en root)."""
    try:
        if WINDOWS or not is_admin():
            webbrowser.open(url)
            return
    except Exception:
        pass


# ═════════════════════════════════════════════════════════════════════════════
#  Cycle de vie : fenêtre d'application, instance unique, arrêt propre
# ═════════════════════════════════════════════════════════════════════════════

LIFE = {"window": None, "ping": 0.0, "url": ""}
IDLE_EXIT = int(os.environ.get("MOSAIK_IDLE_EXIT") or 150)       # mode navigateur : arrêt si l'onglet est fermé depuis 2 min 30 (et aucune tâche)


def instance_file():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "Mosaik", "instance.json")


def busy():
    """Une tâche tourne-t-elle (récupération, image, partitions, tri, effacement) ?"""
    try:
        if JOB.running or (TURBO and TURBO.running):
            return True
    except Exception:
        pass
    return False


def bye(code=0):
    """Arrêt immédiat et complet du processus (rien ne reste en mémoire)."""
    JOB.stop_flag = True
    try:
        with open(instance_file(), encoding="utf-8") as f:
            mine = json.load(f).get("pid") == os.getpid()
        if mine:                                  # fichier refermé avant suppression (obligatoire sous Windows)
            os.remove(instance_file())
    except Exception:
        pass
    try:
        sys.stdout.flush()
    except Exception:
        pass
    os._exit(code)


def close_window():
    w = LIFE["window"]
    if w:
        try:
            w.destroy()
        except Exception:
            pass


def focus_window():
    w = LIFE["window"]
    if w:
        try:
            w.restore()
            w.show()
            w.on_top = True
            time.sleep(0.3)
            w.on_top = False
        except Exception:
            pass
    elif LIFE["url"]:
        open_browser(LIFE["url"])


def kill_pid(pid):
    if not pid or pid == os.getpid():
        return
    try:
        if WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10)
        else:
            os.kill(pid, signal.SIGKILL)
    except Exception:
        pass


def take_over_previous():
    """Un Mosaïk tourne déjà ? On remet sa fenêtre devant (True = ce lancement s'arrête).
    S'il ne répond plus (ancienne version restée en mémoire), on l'arrête et on continue."""
    try:
        with open(instance_file(), encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return False
    import urllib.request
    try:
        req = urllib.request.Request("http://127.0.0.1:%d/api/focus" % int(d["port"]), data=b"{}",
                                     headers={"X-Mosaik-Token": d["token"], "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as r:
            if r.status == 200:
                return True                       # sa fenêtre (ou son onglet) est remise au premier plan
    except Exception:
        pass
    kill_pid(d.get("pid"))                        # ancienne version restée en mémoire, ou bloquée : on la ferme
    time.sleep(0.5)
    return False


def write_instance(port):
    try:
        os.makedirs(os.path.dirname(instance_file()), exist_ok=True)
        with open(instance_file(), "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "port": port, "token": TOKEN, "version": VERSION}, f)
    except OSError:
        pass


def idle_watchdog():
    """Mode navigateur : quand l'onglet est fermé et qu'aucune tâche ne tourne, Mosaïk s'arrête seul."""
    while True:
        time.sleep(min(15, IDLE_EXIT / 3))
        if LIFE["ping"] and time.time() - LIFE["ping"] > IDLE_EXIT and not busy():
            print("Onglet fermé : arrêt de Mosaïk.", flush=True)
            bye()


def ask_quit_while_busy():
    """Fermeture de la fenêtre pendant une tâche : on demande confirmation (boîte Windows native)."""
    if not busy():
        return True
    msg = "Une tâche est en cours. Quitter Mosaïk quand même ?\n\nLes fichiers déjà récupérés sont conservés."
    if WINDOWS:
        try:
            import ctypes
            return ctypes.windll.user32.MessageBoxW(None, msg, APP, 0x4 | 0x30 | 0x40000) == 6   # Oui/Non, avertissement, premier plan
        except Exception:
            return True
    return True


def run_window(url):
    """Ouvre Mosaïk dans sa propre fenêtre d'application (moteur Edge WebView2 sous Windows).
    Bloque jusqu'à la fermeture. Renvoie False si c'est impossible (on passera alors par le navigateur)."""
    if os.environ.get("MOSAIK_NAVIGATEUR"):
        return False
    try:
        import faulthandler
        faulthandler.enable(file=sys.stdout, all_threads=True)
        import logging
        logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="[fenetre] %(name)s %(levelname)s %(message)s")
        import webview
        if WINDOWS:
            from webview.platforms import winforms
            if getattr(winforms, "renderer", "") != "edgechromium":
                print("WebView2 absent : ouverture dans le navigateur.", flush=True)
                return False
        elif not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return False
    except Exception as e:
        print("Fenêtre d'application indisponible (%s) : ouverture dans le navigateur." % e, flush=True)
        return False
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        win = webview.create_window(APP, url, width=1320, height=860, min_size=(960, 620),
                                    background_color="#F5F7F8", text_select=True)
        win.events.closing += lambda: ask_quit_while_busy()
        LIFE["window"] = win
        store = os.path.join(os.path.dirname(instance_file()), "fenetre")
        icon = os.path.join(HERE, "assets", "mosaik.ico" if WINDOWS else "mosaik-256.png")   # WinForms n'accepte que .ico
        print("Fenêtre d'application ouverte.", flush=True)
        webview.start(debug=bool(os.environ.get("MOSAIK_DEBUG")), private_mode=False, storage_path=store, icon=icon if os.path.exists(icon) else None)
        print("Fenêtre d'application fermée.", flush=True)
    except Exception as e:
        LIFE["window"] = None
        print("Fenêtre d'application impossible (%s) : ouverture dans le navigateur." % e, flush=True)
        return False
    return True


def serve(args):
    global OWNER, DEFAULT_OUT
    if args.owner:
        uid, gid = (int(x) for x in args.owner.split(":"))
        OWNER = (uid, gid)
    if args.sortie:
        DEFAULT_OUT = args.sortie
    if not args.no_browser and not args.port and take_over_previous():
        print("Mosaïk est déjà ouvert : sa fenêtre est remise au premier plan.", flush=True)
        return
    port = args.port or free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    url = "http://127.0.0.1:%d/?t=%s" % (port, TOKEN)
    LIFE["url"] = url
    write_instance(port)
    print("MOSAIK_URL " + url, flush=True)
    print("\n  %s %s — Pixel's ASBL" % (APP, VERSION))
    print("  Interface : %s" % url)
    print("  (Ctrl+C pour quitter)\n", flush=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    if not args.no_browser and getattr(args, "fenetre", True) and run_window(url):
        bye()                                     # fenêtre fermée : tout s'arrête, rien ne reste en mémoire
    if not args.no_browser:
        open_browser(url)
    threading.Thread(target=idle_watchdog, daemon=True).start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    bye()


# ═════════════════════════════════════════════════════════════════════════════
#  Mode ligne de commande (serveurs, systèmes sans écran, live USB)
# ═════════════════════════════════════════════════════════════════════════════

def cli(args):
    if same_physical_device(args.cli, args.sortie or DEFAULT_OUT):
        sys.exit("Refusé : le dossier de sortie est sur le disque à récupérer.")
    cfg = {"source": args.cli, "out": args.sortie or DEFAULT_OUT, "clone": args.cloner,
           "types": args.types.split(",") if args.types else None,
           "aligned": not args.profond, "owner": None, "tsk": not args.sans_tsk,
           "carve": not args.sans_signatures, "hashdb": args.hachages}
    JOB.reset()
    JOB.running = True
    JOB.source = args.cli
    t = threading.Thread(target=run_scan, args=(cfg, JOB), daemon=True)
    t.start()
    shown = 0
    try:
        while t.is_alive():
            time.sleep(1)
            s = JOB.status()
            pct = 100.0 * s["pos"] / s["size"] if s["size"] else 0
            sys.stdout.write("\r  [%s] %5.1f %%  %s/s  fichiers : %d   " %
                             (s["phase"], pct, human(s["speed"]), s["total_files"]))
            sys.stdout.flush()
            for line in JOB.log[shown:]:
                sys.stdout.write("\n  " + line)
            shown = len(JOB.log)
    except KeyboardInterrupt:
        JOB.stop_flag = True
        t.join()
    print("\n  Résultat : %s" % JOB.out_dir)


# ═════════════════════════════════════════════════════════════════════════════
#  Lancement : élévation des droits puis ouverture du navigateur en utilisateur
# ═════════════════════════════════════════════════════════════════════════════

def relaunch_as_admin_windows(argv):
    """Windows : redemande Mosaïk avec les droits administrateur (fenêtre UAC)."""
    import ctypes
    me = os.path.realpath(__file__)
    py = sys.executable
    if py.lower().endswith("python.exe") and os.path.exists(py[:-10] + "pythonw.exe"):
        py = py[:-10] + "pythonw.exe"
    params = subprocess.list2cmdline(argv if getattr(sys, "frozen", False) else [me] + argv)
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", py, params, None, 1)
    if rc <= 32:
        print("Droits administrateur refusés. Pour analyser une image disque : mosaik --sans-root")
        return 1
    return 0


def relaunch_as_root(argv):
    """L'utilisateur lance Mosaïk normalement ; on demande le mot de passe
    administrateur (pkexec en graphique, sinon sudo), puis on ouvre le
    navigateur avec le compte de l'utilisateur."""
    me = os.path.realpath(__file__)
    home = os.path.expanduser("~")
    extra = ["--owner", "%d:%d" % (os.getuid(), os.getgid()), "--no-browser",
             "--sortie", os.path.join(home, "Mosaik-recuperation")] + argv
    py = sys.executable or "python3"
    graphical = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    cmd = None
    if graphical and shutil.which("pkexec"):
        cmd = ["pkexec", py, me] + extra
    elif shutil.which("sudo"):
        cmd = ["sudo", py, me] + extra
    elif shutil.which("doas"):
        cmd = ["doas", py, me] + extra
    if not cmd:
        print("Impossible d'obtenir les droits administrateur (ni pkexec, ni sudo, ni doas).")
        print("Lancez : su -c '%s %s'" % (py, me))
        return 1
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, bufsize=1)
    opened = False
    try:
        for line in proc.stdout:
            if line.startswith("MOSAIK_URL ") and not opened:
                url = line.split(" ", 1)[1].strip()
                opened = True
                try:
                    webbrowser.open(url)
                except Exception:
                    pass
                continue
            sys.stdout.write(line)
            sys.stdout.flush()
        return proc.wait()
    except KeyboardInterrupt:
        try:
            proc.send_signal(signal.SIGINT)
        except Exception:
            pass
        return 0


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "turbo":       # mosaik turbo run|search|open …
        sys.path.insert(0, HERE)
        from turbo.cli import main as turbo_main
        sys.exit(turbo_main(sys.argv[2:]))
    ap = argparse.ArgumentParser(prog="mosaik", description="%s — récupération visuelle de fichiers" % APP)
    ap.add_argument("--cli", metavar="SOURCE", help="mode texte : disque, partition ou image à analyser")
    ap.add_argument("--sortie", metavar="DOSSIER", help="dossier où enregistrer les fichiers")
    ap.add_argument("--types", help="familles de formats, ex. jpg,png,tiff,raf,psd,pdf,zip,ole,rtf,pst,sevenz,rar,gz,bz2,xz,riff,mp4,mkv,asf,flv,mp3,flac,ogg,aiff,sqlite")
    ap.add_argument("--cloner", action="store_true", help="cloner d'abord le disque abîmé vers une image")
    ap.add_argument("--profond", action="store_true", help="chercher aussi hors des limites de secteur (plus lent)")
    ap.add_argument("--sans-tsk", action="store_true", help="ne pas utiliser The Sleuth Kit")
    ap.add_argument("--sans-signatures", action="store_true", help="ne pas faire la recherche par signature")
    ap.add_argument("--hachages", metavar="FICHIER", help="base de hachages (NSRL, md5sum…) pour repérer les fichiers connus")
    ap.add_argument("--sans-root", action="store_true", help="ne pas demander les droits (pour analyser une image)")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-browser", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--navigateur", dest="fenetre", action="store_false",
                    help="ouvrir l'interface dans le navigateur plutôt que dans sa propre fenêtre")
    ap.add_argument("--owner", help=argparse.SUPPRESS)
    ap.add_argument("--version", action="version", version="%s %s" % (APP, VERSION))
    args = ap.parse_args()

    if sys.stdout is None:                     # Mosaik.exe / pythonw : pas de console → journal
        logdir = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Mosaik")
        try:
            os.makedirs(logdir, exist_ok=True)
            sys.stdout = sys.stderr = open(os.path.join(logdir, "mosaik.log"), "w", encoding="utf-8", buffering=1)
        except OSError:
            sys.stdout = sys.stderr = open(os.devnull, "w")
    elif hasattr(sys.stdout, "reconfigure"):   # console Windows (cp1252) : pas de plantage sur les accents
        try:
            sys.stdout.reconfigure(errors="replace")
        except Exception:
            pass
    if sys.version_info < (3, 8):
        sys.exit("Python 3.8 ou plus récent est nécessaire.")
    if args.cli:
        return cli(args)
    if not is_admin() and not args.sans_root:
        passthru = [a for a in sys.argv[1:] if a not in ("--sans-root",)]
        if WINDOWS:
            sys.exit(relaunch_as_admin_windows(passthru))
        sys.exit(relaunch_as_root(passthru))
    serve(args)


if __name__ == "__main__":
    main()
