"""Tri des fichiers récupérés : identification par signature, rangement, dédoublonnage.

Après une récupération brute, les fichiers portent souvent des noms génériques
(f123456.doc, 000123.bin, sans extension…). Ce module :
  1. identifie le vrai type par les premiers octets (signature), l'extension
     ne servant qu'en dernier recours ;
  2. range chaque fichier dans <destination>/<Catégorie>/<extension>/ ;
  3. corrige l'extension quand elle est absente ou fausse (statut FIX) ;
  4. isole les doublons exacts dans <destination>/_Doublons/<Catégorie>/ (statut DUP)
     via un entonnoir : taille identique → empreinte rapide (64 Ko) → empreinte complète.

Les fichiers sources ne sont jamais modifiés, sauf si move_files=True.
Classifier.process() peut être appelé en parallèle depuis plusieurs fils d'exécution.
"""
import collections
import hashlib
import json
import os
import re
import shutil
import struct
import threading
import time
import zipfile

try:
    import fcntl as _fcntl                 # clonage instantané (reflink) sous Linux
except ImportError:                        # Windows
    _fcntl = None
_FICLONE = 0x40049409
try:  # accélération facultative de l'empreinte rapide
    import xxhash as _xxhash
except ImportError:  # pragma: no cover - dépend de l'environnement
    _xxhash = None

HEAD_SIZE = 4096
QUICK_SIZE = 64 * 1024
CHUNK = 1024 * 1024
DUP_DIR = "_Doublons"

IMAGES, DOCUMENTS, TABLEURS, PRESENTATIONS = "Images", "Documents", "Tableurs", "Présentations"
AUDIO, VIDEOS, ARCHIVES, BASES = "Audio", "Vidéos", "Archives", "Bases de données"
PROGRAMMES, TEXTES, AUTRES = "Programmes", "Textes", "Autres"
CATEGORIES = (IMAGES, DOCUMENTS, TABLEURS, PRESENTATIONS, AUDIO, VIDEOS, ARCHIVES,
              BASES, PROGRAMMES, TEXTES, AUTRES)


def _exts(cat, names):
    return {e: cat for e in names.split()}


# Catégorie associée à chaque extension (repli quand la signature est inconnue).
EXT_CATEGORY = {}
EXT_CATEGORY.update(_exts(IMAGES, "jpg jpeg jpe jfif png apng gif bmp dib webp heic heif hif avif tif tiff "
                                  "psd psb ico cur svg svgz raw dng nef cr2 cr3 crw arw orf rw2 pef srw raf 3fr erf "
                                  "kdc mrw x3f jp2 j2k jxl tga pcx xcf emf wmf eps ai"))
EXT_CATEGORY.update(_exts(DOCUMENTS, "pdf doc docx docm dot dotx dotm odt ott rtf epub mobi azw azw3 djvu "
                                     "msg eml pages wps wpd xps oxps pub vsd vsdx odg chm ps"))
EXT_CATEGORY.update(_exts(TABLEURS, "xls xlsx xlsm xlsb xlt xltx xltm ods ots csv tsv numbers"))
EXT_CATEGORY.update(_exts(PRESENTATIONS, "ppt pptx pptm pot potx pps ppsx ppsm odp otp key"))
EXT_CATEGORY.update(_exts(AUDIO, "mp3 mp2 mpa wav flac ogg oga opus spx m4a m4b m4p aac wma aif aiff "
                                 "amr mid midi ape wv ac3 au snd mka"))
EXT_CATEGORY.update(_exts(VIDEOS, "mp4 m4v mov qt avi divx mkv mk3d webm 3gp 3g2 wmv asf flv f4v mpg mpeg "
                                  "vob ts m2ts mts ogv rm rmvb insv lrv"))
EXT_CATEGORY.update(_exts(ARCHIVES, "zip 7z rar gz tgz gzip bz2 tbz tbz2 bz xz txz tar iso img udf cab "
                                    "lz lzma zst z cbz cbr xpi kmz whl nupkg dmg"))
EXT_CATEGORY.update(_exts(BASES, "sqlite sqlite3 db db3 s3db sl3 mdb accdb dbf sql frm ibd kdbx"))
EXT_CATEGORY.update(_exts(PROGRAMMES, "exe dll sys ocx cpl scr efi com drv mui msi msp elf so o ko "
                                      "apk aab jar war ear class dex deb rpm appimage app ipa xap appx msix"))
EXT_CATEGORY.update(_exts(TEXTES, "txt text md markdown log ini cfg conf json xml html htm xhtml mht "
                                  "yaml yml toml srt sub vtt nfo tex rst py sh bash bat cmd ps1 js css ts c h "
                                  "cpp hpp cs java php rb go rs pl lua properties reg inf lst asc plist xaml kml gpx "
                                  "xsd xsl xslt rss atom config csproj resx xlf opf ncx wsdl manifest"))

TEXT_EXTS = {e for e, c in EXT_CATEGORY.items() if c == TEXTES} | {"csv", "tsv", "svg", "sql", "eml", "ps", "eps"}

# Extensions d'origine compatibles avec un type détecté : on les conserve telles quelles.
FAMILY = {
    "jpg": "jpeg jpe jfif", "tiff": "tif dng nef cr2 arw orf rw2 pef srw 3fr erf kdc mrw raw",
    "heic": "heif hif avif", "png": "apng", "bmp": "dib", "ico": "cur", "psd": "psb",
    "pdf": "ai", "docx": "docm dotx dotm", "xlsx": "xlsm xltx xltm xlsb", "pptx": "pptm potx ppsx ppsm",
    "odt": "ott", "ods": "ots", "odp": "otp", "jar": "war ear", "apk": "aab",
    "zip": "xpi kmz cbz whl nupkg egg ipa xap appx msix vsix 3mf ora xps oxps kra sketch docx xlsx pptx "
           "docm xlsm pptm odt ods odp odg epub jar apk war ear numbers pages key",
    "doc": "dot wps", "xls": "xlt xla", "ppt": "pot pps",
    "ole": "doc dot xls xlt ppt pot pps msg msi msp mst vsd pub mpp db wps",
    "mp3": "mp2 mpa", "m4a": "m4b m4p aac", "mp4": "m4v f4v m4a m4b mov 3gp 3g2 insv lrv",
    "mov": "qt", "ogg": "oga ogv opus spx", "mkv": "mka mks mk3d", "avi": "divx", "wmv": "wma asf",
    "exe": "scr sys ocx cpl efi com drv mui ax dll", "dll": "ocx cpl sys drv ax mui efi exe",
    "elf": "so o ko axf prx mod bin", "gz": "tgz gzip svgz emz", "bz2": "tbz tbz2 bz", "xz": "txz",
    "rar": "cbr", "iso": "img udf", "sqlite": "db sqlite3 db3 s3db sl3",
}
FAMILY = {k: set(v.split()) for k, v in FAMILY.items()}
TEXT_DETECTED = {"txt", "csv", "json", "xml", "html", "svg", "py", "sh"}

GENERIC_NAME = re.compile(r"^(?:(?:f|t|file|fichier|recup|recovered)[_-]?\d+|\d+)$", re.IGNORECASE)
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % i for i in range(1, 10)} | {"LPT%d" % i for i in range(1, 10)}


# ---------------------------------------------------------------------------
# Identification par signature
# ---------------------------------------------------------------------------

def _read_at(path, offset, size):
    try:
        with open(path, "rb") as f:
            f.seek(offset)
            return f.read(size)
    except OSError:
        return b""


def _sniff_zip(path, head):
    """Distingue les formats bâtis sur le ZIP (Office, OpenDocument, EPUB, JAR/APK)."""
    names = []
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "mimetype" in names:
                mime = z.read("mimetype")[:100].decode("ascii", "replace").strip()
                found = _odf_from_mime(mime)
                if found:
                    return found
    except (zipfile.BadZipFile, OSError, RuntimeError, ValueError, NotImplementedError, EOFError):
        # Archive tronquée : on s'appuie sur les en-têtes locaux visibles dans le début du fichier.
        if head[30:38] == b"mimetype":
            found = _odf_from_mime(head[38:120].split(b"PK")[0].decode("ascii", "replace").strip())
            if found:
                return found
        names = [m.decode("latin-1") for m in re.findall(rb"PK\x03\x04.{26}([\x20-\x7e]{1,80})", head, re.S)]
    low = [n.lower() for n in names]
    if any(n.startswith("word/") for n in low):
        return "docx"
    if any(n.startswith("xl/") for n in low):
        return "xlsx"
    if any(n.startswith("ppt/") for n in low):
        return "pptx"
    if "androidmanifest.xml" in low or "classes.dex" in low:
        return "apk"
    if "meta-inf/manifest.mf" in low or any(n.endswith(".class") for n in low):
        return "jar"
    return "zip"


def _odf_from_mime(mime):
    if mime == "application/epub+zip":
        return "epub"
    table = {"text": "odt", "spreadsheet": "ods", "presentation": "odp", "graphics": "odg"}
    prefix = "application/vnd.oasis.opendocument."
    if mime.startswith(prefix):
        return table.get(mime[len(prefix):].split("-")[0])
    return None


def _sniff_ole(path, head):
    """Distingue les anciens formats Office (OLE2) par le nom de leurs flux internes."""
    probes = []
    try:
        shift = struct.unpack_from("<H", head, 30)[0]
        dir_sect = struct.unpack_from("<I", head, 48)[0]
        if 7 <= shift <= 16 and dir_sect < 0xFFFFFFFA:
            ssize = 1 << shift
            probes.append(_read_at(path, (dir_sect + 1) * ssize, ssize * 4))
    except struct.error:
        pass
    probes.append(_read_at(path, 0, 2 * CHUNK))
    for blob in probes:
        for name, ext in (("__substg1.0_", "msg"), ("__properties_version1.0", "msg"),
                          ("WordDocument", "doc"), ("Workbook", "xls"), ("Book", "xls"),
                          ("PowerPoint Document", "ppt"), ("VisioDocument", "vsd"), ("Quill", "pub")):
            if name.encode("utf-16-le") in blob:
                return ext
    return "ole"


def _sniff_ftyp(head):
    brand = head[8:12]
    compat = head[16:64]
    if brand in (b"M4A ", b"M4B ", b"M4P "):
        return "m4a"
    if brand == b"qt  ":
        return "mov"
    if brand.startswith(b"3g2"):
        return "3g2"
    if brand.startswith(b"3gp") or brand.startswith(b"3ge") or brand.startswith(b"3gg"):
        return "3gp"
    if brand == b"avif" or brand == b"avis":
        return "heic" if b"heic" in compat else "avif"
    if brand in (b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1"):
        return "heic"
    if brand == b"crx ":
        return "cr3"
    return "mp4"


def _sniff_exe(head):
    try:
        pe = struct.unpack_from("<I", head, 0x3C)[0]
        if head[pe:pe + 4] == b"PE\x00\x00":
            characteristics = struct.unpack_from("<H", head, pe + 22)[0]
            return "dll" if characteristics & 0x2000 else "exe"
    except struct.error:
        pass
    return "exe"


def _is_mp3_frame(h):
    if len(h) < 4 or h[0] != 0xFF or (h[1] & 0xE0) != 0xE0:
        return False
    version, layer = (h[1] >> 3) & 3, (h[1] >> 1) & 3
    bitrate, rate = h[2] >> 4, (h[2] >> 2) & 3
    return version != 1 and layer != 0 and bitrate not in (0, 15) and rate != 3


def _decode_text(head):
    """Renvoie le texte si le début du fichier ressemble à du texte, sinon None."""
    if not head:
        return None
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return head[2:len(head) - (len(head) % 2)].decode("utf-16-le" if head[0] == 0xFF else "utf-16-be")
        except UnicodeDecodeError:
            return None
    if b"\x00" in head:
        return None
    data = head[3:] if head.startswith(b"\xef\xbb\xbf") else head
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        if len(head) >= HEAD_SIZE and e.start >= len(data) - 3:  # caractère coupé en fin de bloc
            text = data[:e.start].decode("utf-8", "replace")
        else:
            text = data.decode("cp1252", "replace")  # anciens fichiers Windows
    if not text:
        return None
    return text if _printable_count(text) / len(text) >= 0.95 else None


_ASCII_OK = bytes(range(0x20, 0x7F)) + b"\t\r\n\f"
_ASCII_RUN = re.compile(r"[\x00-\x7f]+")


def _printable_count(text):
    """Nombre de caractères imprimables (ou \\t \\r \\n \\f), identique à str.isprintable().

    La partie ASCII est comptée en C (bytes.translate) ; seuls les caractères non
    ASCII, peu nombreux en pratique, sont testés un par un.
    """
    ascii_part = text.encode("ascii", "ignore")
    good = len(ascii_part) - len(ascii_part.translate(None, _ASCII_OK))
    if len(ascii_part) != len(text):
        good += sum(1 for ch in _ASCII_RUN.sub("", text) if ch.isprintable())
    return good


def _sniff_text(text, whole):
    s = text.lstrip("﻿ \t\r\n")
    low = s[:2048].lower()
    if s.startswith("{\\rtf"):
        return "rtf"
    if s.startswith("#!"):
        first = s.split("\n", 1)[0]
        if "python" in first:
            return "py"
        if re.search(r"\b(ba|z|da)?sh\b", first):
            return "sh"
    if low.startswith("<!doctype html") or low.startswith("<html") or ("<html" in low and "<?xml" not in low[:5]):
        return "html"
    if "<svg" in low and (low.startswith("<?xml") or low.startswith("<svg") or low.startswith("<!doctype svg")):
        return "svg"
    if low.startswith("<?xml"):
        return "html" if "<html" in low else "xml"
    if s[:1] in "{[":
        if whole:
            try:
                json.loads(s)
                return "json"
            except ValueError:
                pass
        elif re.match(r'^[\{\[]\s*["\{\[\d\-tfn\]\}]', s):
            return "json"
    lines = [l for l in s.splitlines()[:30]]
    if not whole and len(lines) > 1:
        lines = lines[:-1]  # dernière ligne peut-être coupée
    lines = [l for l in lines if l.strip()]
    if len(lines) >= 3:
        for delim in (";", "\t", ",", "|"):
            counts = [l.count(delim) for l in lines]
            common, freq = collections.Counter(counts).most_common(1)[0]
            if common >= 1 and freq >= 0.8 * len(lines):
                return "csv"
    return "txt"


def sniff(path, head=None):
    """Type détecté par signature (extension sans point) ou None si inconnu."""
    if head is None:
        head = _read_at(path, 0, HEAD_SIZE)
    h = head
    if not h:
        return None
    if h.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if h[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if h.startswith(b"%PDF"):
        return "pdf"
    if h.startswith(b"PK\x03\x04") or h.startswith(b"PK\x05\x06"):
        return _sniff_zip(path, h)
    if h.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return _sniff_ole(path, h)
    if h.startswith(b"RIFF") and len(h) >= 12:
        return {b"WAVE": "wav", b"AVI ": "avi", b"WEBP": "webp"}.get(h[8:12])
    if h[4:8] == b"ftyp":
        return _sniff_ftyp(h)
    if h[4:8] in (b"moov", b"mdat", b"wide", b"free") and len(h) >= 8:
        return "mov"
    if h.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm" if b"webm" in h[:64] else "mkv"
    if h.startswith(b"8BPS"):
        return "psd"
    if h[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if h.startswith(b"BM") and len(h) >= 26 and h[6:10] == b"\x00\x00\x00\x00" \
            and struct.unpack_from("<I", h, 14)[0] in (12, 40, 52, 56, 64, 108, 124):
        return "bmp"
    if h[:4] in (b"\x00\x00\x01\x00", b"\x00\x00\x02\x00") and len(h) >= 22 and 0 < h[4] + h[5] * 256 <= 64 \
            and h[9] == 0:
        return "ico" if h[2] == 1 else "cur"
    if h.startswith(b"{\\rtf"):
        return "rtf"
    if h.startswith(b"ID3") or _is_mp3_frame(h):
        return "mp3"
    if h[:2] in (b"\xff\xf1", b"\xff\xf9"):
        return "aac"
    if h.startswith(b"fLaC"):
        return "flac"
    if h.startswith(b"OggS"):
        return "ogg"
    if h.startswith(b"MThd"):
        return "mid"
    if h.startswith(b"0&\xb2\x75\x8e\x66\xcf\x11"):
        return "wmv"
    if h.startswith(b"FLV\x01"):
        return "flv"
    if h[:4] in (b"\x00\x00\x01\xba", b"\x00\x00\x01\xb3"):
        return "mpg"
    if h.startswith(b"SQLite format 3\x00"):
        return "sqlite"
    if h.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if h.startswith(b"Rar!\x1a\x07"):
        return "rar"
    if h.startswith(b"\x1f\x8b"):
        return "gz"
    if h.startswith(b"BZh") and h[3:4].isdigit():
        return "bz2"
    if h.startswith(b"\xfd7zXZ\x00"):
        return "xz"
    if h.startswith(b"MSCF"):
        return "cab"
    if h.startswith(b"(\xb5/\xfd"):
        return "zst"
    if h[257:262] == b"ustar":
        return "tar"
    if h.startswith(b"MZ"):
        return _sniff_exe(h)
    if h.startswith(b"\x7fELF"):
        return "elf"
    if h.startswith(b"ITSF"):
        return "chm"
    if h.startswith(b"%!PS"):
        return "eps" if b"EPSF" in h[:40] else "ps"
    if _read_at(path, 0x8001, 5) == b"CD001":
        return "iso"
    try:
        size = os.path.getsize(path)
    except OSError:
        size = len(h)
    text = _decode_text(h)
    if text is not None:
        return _sniff_text(text, whole=size <= len(h))
    return None


def _split_ext(name):
    base, ext = os.path.splitext(name)
    return base, ext[1:].lower()


def _resolve(path, head=None):
    """(extension finale, catégorie, détecté_par_signature)."""
    orig = _split_ext(os.path.basename(path))[1]
    found = sniff(path, head)
    if found is None:
        return orig, EXT_CATEGORY.get(orig, AUTRES), False
    if orig == found or orig in FAMILY.get(found, ()) or (found in TEXT_DETECTED and orig in TEXT_EXTS):
        # L'extension d'origine est compatible : on la conserve.
        return orig, EXT_CATEGORY.get(orig) or EXT_CATEGORY.get(found, AUTRES), True
    if found == "ole":
        found = "doc"
    return found, EXT_CATEGORY.get(found, AUTRES), True


def identify(path, head=None):
    """Renvoie (extension, catégorie) d'un fichier : signature d'abord, extension en repli.

    head : premiers octets déjà lus (4 Ko conseillés), pour éviter une lecture.
    """
    ext, cat, _ = _resolve(path, head)
    return ext, cat


# ---------------------------------------------------------------------------
# Rangement et dédoublonnage
# ---------------------------------------------------------------------------

def safe_name(name):
    """Nom de fichier valable sous Windows, Linux et macOS."""
    name = _BAD_CHARS.sub("_", name).rstrip(" .") or "fichier"
    if name.split(".")[0].upper() in _RESERVED:
        name = "_" + name
    return name[:240]


def _hash_file(path, limit=None):
    h = hashlib.blake2b(digest_size=20)
    remaining = limit
    with open(path, "rb") as f:
        while remaining is None or remaining > 0:
            block = f.read(CHUNK if remaining is None else min(CHUNK, remaining))
            if not block:
                break
            h.update(block)
            if remaining is not None:
                remaining -= len(block)
    return h.hexdigest()


def quick_hash(path):
    """Empreinte des 64 premiers Ko (xxhash si disponible, sinon blake2b)."""
    if _xxhash is not None:
        with open(path, "rb") as f:
            return "xx" + _xxhash.xxh64(f.read(QUICK_SIZE)).hexdigest()
    return _hash_file(path, QUICK_SIZE)


def full_hash(path):
    """Empreinte blake2b du fichier entier."""
    return _hash_file(path)


class _Entry:
    """Fichier conservé comme original. Son verrou protège le chemin pendant un déplacement."""

    __slots__ = ("path", "size", "quick", "full", "lock", "valid")

    def __init__(self, path, size, quick=None, full=None):
        self.path, self.size, self.quick, self.full = path, size, quick, full
        self.lock = threading.Lock()
        self.valid = True

    def get_quick(self):
        with self.lock:
            if self.quick is None:
                self.quick = quick_hash(self.path)
            return self.quick

    def get_full(self):
        with self.lock:
            if self.full is None:
                self.full = self.quick if self.size <= QUICK_SIZE and _xxhash is None else full_hash(self.path)
            return self.full


class Classifier:
    """Range les fichiers récupérés par type réel et isole les doublons.

    dest_root  : dossier de destination (créé si besoin)
    move_files : True pour déplacer au lieu de copier (les sources disparaissent alors)
    dedup      : isoler les doublons exacts dans _Doublons/
    keep_names : conserver les noms ; si False, les noms génériques (f123456…) sont
                 remplacés par la date du fichier (AAAAMMJJ_HHMMSS)
    by_ext     : créer un sous-dossier par extension dans chaque catégorie
    """

    MODULE = "TRI"

    def __init__(self, dest_root, move_files=False, dedup=True, logger=None, keep_names=True, by_ext=True,
                 write_slots=None):
        self.dest_root = os.path.abspath(dest_root)
        self.move_files = move_files
        self.dedup = dedup
        self.logger = logger
        self.keep_names = keep_names
        self.by_ext = by_ext
        self.seen_by_size = {}            # taille → [_Entry] des originaux placés
        self._by_quick = {}               # (taille, empreinte rapide) → [_Entry]
        self._unindexed = {}              # taille → [_Entry] pas encore hachés (calcul paresseux)
        self._size_locks = {}             # taille → verrou de décision (doublon ou original)
        self._reserved = set()            # chemins de destination déjà attribués
        self._lock = threading.Lock()     # état partagé : tables, noms, statistiques
        self._status = collections.Counter()
        self._category = collections.Counter()
        self._bytes = 0
        self._dup_bytes = 0
        # Nombre d'écritures simultanées (lectures, identification et hachage restent parallèles)
        self._write_slots = threading.BoundedSemaphore(write_slots) if write_slots else None
        self._no_reflink = set()          # couples (périphérique source, destination) sans reflink
        os.makedirs(self.dest_root, exist_ok=True)

    # -- état partagé -------------------------------------------------------

    def register_placed(self, size, dest_path, entry=None):
        """Enregistre l'emplacement FINAL d'un original placé.

        Indispensable en mode déplacement : la source n'existe plus, les doublons
        suivants doivent être comparés au fichier à sa nouvelle place.
        """
        if entry is not None:
            entry.path = dest_path  # appelé sous entry.lock par _place_original
            return entry
        entry = _Entry(dest_path, size)
        self._add_entry(entry)
        return entry

    def _add_entry(self, entry):
        """Ajoute un original : indexé tout de suite si son empreinte rapide est connue."""
        with self._lock:
            self.seen_by_size.setdefault(entry.size, []).append(entry)
            if entry.quick is None:
                self._unindexed.setdefault(entry.size, []).append(entry)
            else:
                self._by_quick.setdefault((entry.size, entry.quick), []).append(entry)

    def _size_lock(self, size):
        with self._lock:
            lk = self._size_locks.get(size)
            if lk is None:
                lk = self._size_locks[size] = threading.Lock()
            return lk

    def _allocate(self, folder, name):
        """Réserve un chemin libre : « nom.ext », puis « nom (2).ext », « nom (3).ext »…"""
        base, ext = os.path.splitext(name)
        with self._lock:
            n = 1
            while True:
                candidate = os.path.join(folder, name if n == 1 else "%s (%d)%s" % (base, n, ext))
                key = os.path.normcase(candidate)
                if key not in self._reserved and not os.path.lexists(candidate):
                    self._reserved.add(key)
                    return candidate
                n += 1

    def _release(self, path):
        with self._lock:
            self._reserved.discard(os.path.normcase(path))

    def _count(self, res):
        with self._lock:
            self._status[res["status"]] += 1
            if res["status"] != "ERR":
                self._category[res["category"]] += 1
                self._bytes += res["size"] or 0
                if res["status"] == "DUP":
                    self._dup_bytes += res["size"] or 0

    @property
    def stats(self):
        """Compteurs par statut et par catégorie, volume traité."""
        with self._lock:
            return {
                "statuses": {s: self._status.get(s, 0) for s in ("OK", "FIX", "DUP", "ERR")},
                "categories": dict(self._category),
                "files": sum(self._status.values()),
                "bytes": self._bytes,
                "dup_bytes": self._dup_bytes,
            }

    # -- dédoublonnage ------------------------------------------------------

    def _find_original(self, path, size, mine):
        """Compare le fichier aux originaux de même taille (appelé sous le verrou de taille).

        Renvoie l'_Entry identique, ou None. `mine` mémorise les empreintes du fichier.
        """
        with self._lock:
            if not self.seen_by_size.get(size):
                return None               # taille inédite : aucun hachage nécessaire
            pending = self._unindexed.pop(size, [])
        for entry in pending:             # chaque original n'est haché qu'une fois
            if entry.valid:
                q = entry.get_quick()
                with self._lock:
                    self._by_quick.setdefault((size, q), []).append(entry)
        if mine.get("quick") is None:
            mine["quick"] = quick_hash(path)
        with self._lock:
            candidates = [e for e in self._by_quick.get((size, mine["quick"]), ()) if e.valid]
        for entry in candidates:
            if mine.get("full") is None:
                mine["full"] = mine["quick"] if size <= QUICK_SIZE and _xxhash is None else full_hash(path)
            if entry.get_full() == mine["full"]:
                return entry
        return None

    # -- traitement ---------------------------------------------------------

    def _target_name(self, path, ext, mtime):
        name = os.path.basename(path)
        base, orig = _split_ext(name)
        if not self.keep_names and GENERIC_NAME.match(base):
            base = time.strftime("%Y%m%d_%H%M%S", time.localtime(mtime))
        if ext == orig:
            return safe_name(base + os.path.splitext(name)[1]), False
        return safe_name(base + ("." + ext if ext else "")), True

    def _transfer(self, src, dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if self.move_files:
            try:
                os.rename(src, dest)      # même système de fichiers : instantané, aucune donnée copiée
                return
            except OSError:
                pass                      # autre disque : copie puis suppression
        if self._write_slots is None:
            self._copy_or_move(src, dest)
            return
        with self._write_slots:
            self._copy_or_move(src, dest)

    def _copy_or_move(self, src, dest):
        if self.move_files:
            shutil.move(src, dest)
        elif not self._reflink(src, dest):
            shutil.copy2(src, dest)

    def _reflink(self, src, dest):
        """Copie instantanée par partage de blocs (Btrfs, XFS, bcachefs…) quand c'est possible.

        Le contenu est identique octet pour octet ; en cas d'échec, copie classique.
        """
        if _fcntl is None:
            return False
        try:
            key = (os.stat(src).st_dev, os.stat(os.path.dirname(dest)).st_dev)
        except OSError:
            return False
        if key in self._no_reflink:
            return False
        try:
            with open(src, "rb") as fs, open(dest, "xb") as fd:
                _fcntl.ioctl(fd.fileno(), _FICLONE, fs.fileno())
            shutil.copystat(src, dest)
            return True
        except OSError:
            with self._lock:
                self._no_reflink.add(key)
            try:
                os.remove(dest)
            except OSError:
                pass
            return False

    def process(self, path):
        """Traite un fichier. Renvoie un dict : status, src, dest_path, category, ext, size, reason."""
        res = {"status": "ERR", "src": path, "dest_path": None, "category": AUTRES, "ext": "",
               "size": 0, "reason": ""}
        lg = self.logger
        try:
            st = os.stat(path)
            size = res["size"] = st.st_size
            with open(path, "rb") as f:
                head = f.read(HEAD_SIZE)
            ext, cat, by_magic = _resolve(path, head)
            res["ext"], res["category"] = ext, cat
            name, fixed = self._target_name(path, ext, st.st_mtime)

            entry = None
            if self.dedup and size > 0:
                mine = {}
                with self._size_lock(size):  # décision atomique entre fichiers de même taille
                    original = self._find_original(path, size, mine)
                    if original is None:
                        entry = _Entry(path, size, mine.get("quick"), mine.get("full"))
                        self._add_entry(entry)
                if original is not None:
                    return self._place_duplicate(res, path, name, cat, original)
            return self._place_original(res, path, name, cat, ext, fixed, by_magic, entry)
        except Exception as e:  # une erreur ne doit jamais arrêter le tri
            res["status"], res["reason"] = "ERR", "%s: %s" % (type(e).__name__, e)
            if lg:
                lg.err(self.MODULE, "%s → échec du tri" % os.path.basename(path), erreur=res["reason"],
                       chemin=path)
            self._count(res)
            return res

    def _folder(self, cat, ext, dup=False):
        parts = [self.dest_root] + ([DUP_DIR] if dup else []) + [cat]
        if self.by_ext and not dup:
            parts.append(ext or "sans_extension")
        return os.path.join(*parts)

    def _place_original(self, res, path, name, cat, ext, fixed, by_magic, entry):
        dest = self._allocate(self._folder(cat, ext), name)
        try:
            if entry is not None:
                with entry.lock:  # les comparaisons concurrentes attendent la fin du déplacement
                    self._transfer(path, dest)
                    self.register_placed(res["size"], dest, entry)
            else:
                self._transfer(path, dest)
                if self.dedup and res["size"] > 0:
                    self.register_placed(res["size"], dest)
        except Exception:
            self._release(dest)
            if entry is not None:
                entry.valid = False
            raise
        rel = os.path.relpath(dest, self.dest_root)
        res["dest_path"] = dest
        if fixed:
            res["status"] = "FIX"
            res["reason"] = "extension corrigée (%s → %s)" % (_split_ext(path)[1] or "aucune", ext) if by_magic \
                else "nom corrigé"
            if self.logger:
                self.logger.fix(self.MODULE, "%s → %s" % (os.path.basename(path), rel),
                                taille=res["size"], type=ext or "inconnu")
        else:
            res["status"] = "OK"
            res["reason"] = "type confirmé par signature" if by_magic else "type déduit de l'extension"
            if self.logger:
                self.logger.ok(self.MODULE, "%s → %s" % (os.path.basename(path), rel),
                               taille=res["size"], type=ext or "inconnu")
        self._count(res)
        return res

    def _place_duplicate(self, res, path, name, cat, original):
        dest = self._allocate(self._folder(cat, None, dup=True), name)
        try:
            self._transfer(path, dest)
        except Exception:
            self._release(dest)
            raise
        res["status"], res["dest_path"] = "DUP", dest
        res["duplicate_of"] = original.path
        res["reason"] = "doublon exact de %s" % original.path
        if self.logger:
            self.logger.dup(self.MODULE, "%s → %s (original conservé : %s)" % (
                os.path.basename(path), os.path.relpath(dest, self.dest_root),
                os.path.relpath(original.path, self.dest_root)), taille=res["size"])
        self._count(res)
        return res

    def walk(self, src_dir, exclude=None):
        """Traite tous les fichiers d'un dossier (liens symboliques ignorés). Générateur de résultats.

        exclude : dossiers à ignorer ; par défaut le dossier de destination.
        """
        excl = [os.path.normcase(os.path.abspath(p)) for p in (exclude or (self.dest_root,))]

        def excluded(p):
            p = os.path.normcase(os.path.abspath(p))
            return any(p == e or p.startswith(e.rstrip(os.sep) + os.sep) for e in excl)

        for root, dirs, files in os.walk(src_dir, followlinks=False):
            dirs[:] = sorted(d for d in dirs
                             if not os.path.islink(os.path.join(root, d)) and not excluded(os.path.join(root, d)))
            for fn in sorted(files):
                p = os.path.join(root, fn)
                if os.path.islink(p) or not os.path.isfile(p):
                    continue
                yield self.process(p)
