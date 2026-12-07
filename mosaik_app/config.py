# -*- coding: utf-8 -*-
"""Configuration et constantes partagées : version, chemins, plateforme, mosaïque, familles de formats."""

import os
import sys


VERSION = "10.0.5"
APP = "Mosaïk"
# Dossier des ressources (ui.html, ui/, assets/) : racine du dépôt, ou dossier de l'exe PyInstaller
ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
HERE = getattr(sys, "_MEIPASS", None) or ROOT  # exe PyInstaller
ENTRY = os.path.join(ROOT, "mosaik.py")      # point d'entrée (relance avec les droits administrateur)

SECTOR = 512
WINDOWS = os.name == "nt"
WEB = sys.platform == "emscripten"      # version en ligne (Pyodide, dans le navigateur)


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
    # 8.0 : caméras, drones, photos, audio, mails, bases et sauvegardes
    "mts": ("Vidéos", C_VIDEO), "ts": ("Vidéos", C_VIDEO), "mpg": ("Vidéos", C_VIDEO), "lrv": ("Vidéos", C_VIDEO),
    "x3f": ("Photos RAW", C_IMAGE), "mrw": ("Photos RAW", C_IMAGE), "amr": ("Audio", C_AUDIO),
    "mid": ("Audio", C_AUDIO), "eml": ("Mails", C_DOC), "mbox": ("Mails", C_DOC), "wal": ("Documents", C_DOC),
    "plist": ("Sauvegardes", C_ARCH), "mbdb": ("Sauvegardes", C_ARCH), "kdbx": ("Sauvegardes", C_ARCH),
    "docm": ("Documents", C_DOC), "xlsm": ("Documents", C_DOC), "xlsb": ("Documents", C_DOC),
    "pptm": ("Documents", C_DOC), "odg": ("Documents", C_DOC), "odf": ("Documents", C_DOC),
    "vsdx": ("Documents", C_DOC), "xps": ("Documents", C_DOC), "appx": ("Archives", C_ARCH),
    "3mf": ("Archives", C_ARCH),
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
    # 8.0
    "mts": "Caméras AVCHD (MTS / M2TS) et TS", "mpg": "Vidéos MPEG (MPG, VOB)",
    "mov": "QuickTime MOV anciens (sans en-tête ftyp)", "x3f": "Photos RAW Sigma (X3F)",
    "mrw": "Photos RAW Minolta (MRW)", "amr": "Dictaphone / messages vocaux (AMR)", "midi": "Musique MIDI",
    "mpa": "MP3 sans étiquette ID3", "eml": "Mails EML", "mbox": "Boîtes mail MBOX",
    "sqlwal": "Journaux SQLite (WAL : messages récents)", "ibackup": "Sauvegardes iPhone / iTunes (plist, mbdb)",
    "kdbx": "Coffres de mots de passe KeePass (KDBX)",
    # 10.0 : formats de la table carving/generiques.py
    "imagex": "Autres images (JPEG 2000, JPEG XL, ICO, DDS, TGA, PCX, EXR…)",
    "graphisme": "Dessin et graphisme (GIMP, EPS, Illustrator, EMF, WMF, SVG…)",
    "rawx": "Autres RAW et cinéma (CRW, ARRI, RED, IIQ…)",
    "videox": "Autres vidéos (RealMedia, SWF, MXF, Bink, DVD, MPEG-2…)",
    "audiox": "Autres audio (APE, WavPack, AAC, AC3, DTS, CAF, modules…)",
    "docsx": "Autres documents (DjVu, MOBI, CHM, OneNote, WordPerfect, LaTeX…)",
    "mailsx": "Contacts, agendas et autres mails (VCF, ICS, DBX, NSF…)",
    "bases": "Bases de données (Access, Berkeley DB, ESE, sauvegardes SQL)",
    "dbf": "Bases dBase / FoxPro (DBF)",
    "coffres": "Clés, certificats et coffres (PEM, PuTTY, Password Safe, KeePass 1)",
    "archx": "Autres archives (CAB, TAR, Zstandard, LZ4, LZH, ARJ, RPM, DEB…)",
    "disques": "Images disque et machines virtuelles (ISO, VHD, VMDK, VDI, QCOW2, WIM, E01…)",
    "programmes": "Programmes (EXE, DLL, ELF, Mach-O, Java, Android DEX, WebAssembly…)",
    "windows": "Traces Windows (raccourcis LNK, Prefetch, journaux EVTX, registre…)",
    "polices": "Polices de caractères (TTF, OTF, WOFF…)",
    "cao": "CAO, 3D et cartes (DWG, DXF, STL, Blender, FBX, STEP, SHP…)",
    "jeux": "Jeux, consoles et rétro (ROM, sauvegardes, paquets de jeux)",
    "textes": "Textes, pages web et scripts (HTML, XML, sous-titres, listes de lecture…)",
}

# Regroupement des familles dans l'interface (ordre d'affichage)
FAMILY_GROUPS = [
    ("Photos et images", ["jpg", "png", "gif", "bmp", "tiff", "raf", "x3f", "mrw", "psd", "imagex", "graphisme", "rawx"]),
    ("Vidéos", ["mp4", "mov", "mts", "mpg", "riff", "mkv", "asf", "flv", "videox"]),
    ("Musique et audio", ["mp3", "mpa", "flac", "ogg", "aiff", "amr", "midi", "audiox"]),
    ("Documents", ["pdf", "zip", "ole", "rtf", "sqlite", "sqlwal", "docsx", "textes"]),
    ("Mails", ["pst", "eml", "mbox", "mailsx"]),
    ("Sauvegardes et mots de passe", ["ibackup", "kdbx", "coffres"]),
    ("Archives", ["sevenz", "rar", "gz", "bz2", "xz", "archx"]),
    ("Bases de données", ["bases", "dbf"]),
    ("Images disque, programmes et traces Windows", ["disques", "programmes", "windows"]),
    ("Polices, CAO et jeux", ["polices", "cao", "jeux"]),
]


def _categories_generiques():
    """Dossier de sortie et couleur de mosaïque des extensions de la table carving/generiques.py."""
    from .carving.generiques import categories
    etat = {"Images": C_IMAGE, "Photos RAW": C_IMAGE, "Vidéos": C_VIDEO, "Audio": C_AUDIO, "Archives": C_ARCH,
            "Sauvegardes": C_ARCH, "Images disque": C_ARCH, "Programmes": C_ARCH}
    for ext, cat in categories().items():
        CATEGORY.setdefault(ext, (cat, etat.get(cat, C_DOC)))


_categories_generiques()


def human(n):
    for u in ("o", "Ko", "Mo", "Go", "To"):
        if abs(n) < 1024 or u == "To":
            return ("%.1f %s" % (n, u)).replace(".0 ", " ")
        n /= 1024.0
