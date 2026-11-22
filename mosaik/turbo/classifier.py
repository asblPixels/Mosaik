"""Identification du type réel, reclassement et déduplication en entonnoir.

Type réel = signatures binaires (magic bytes) en priorité, extension ensuite.
Les extensions absentes ou fausses (``f123456.doc`` qui est un JPEG, ``.bin``…)
sont corrigées (statut ``FIX``).

Déduplication en entonnoir : taille exacte → hash rapide (64 Ko, xxhash si
disponible, sinon blake2b) → hash complet. Les copies vont dans ``_Doublons/``.
Bugfix conservé : après déplacement (``move_files=True``), ``register_placed``
référence le chemin de DESTINATION, pour que les doublons suivants soient
comparés au fichier déplacé (l'origine n'existe plus).
"""
import concurrent.futures
import hashlib
import os
import re
import shutil
import time
import zipfile

try:                                   # accélération optionnelle
    import xxhash as _xxhash           # type: ignore
except Exception:                      # pragma: no cover - dépend de l'environnement
    _xxhash = None

QUICK_SIZE = 64 * 1024
DUP_DIR = "_Doublons"

CATEGORIES = {
    "Images": "jpg jpeg png gif bmp webp tif tiff heic heif ico psd svg raw cr2 nef arw dng orf rw2 xcf",
    "Documents": "doc docx odt rtf txt md pages wpd tex",
    "PDF": "pdf",
    "Tableurs": "xls xlsx ods csv numbers",
    "Presentations": "ppt pptx odp key",
    "Livres": "epub mobi azw3 djvu",
    "Audio": "mp3 wav flac ogg oga opus m4a aac wma aif aiff mid midi amr",
    "Videos": "mp4 m4v mov avi mkv webm wmv flv mpg mpeg 3gp ts mts vob",
    "Archives": "zip rar 7z gz tgz bz2 xz zst tar cab jar apk lz lzma",
    "Images_disque": "iso img dd vhd vhdx vmdk qcow2 dmg d64 adf",
    "Bases_de_donnees": "sqlite db mdb accdb dbf",
    "Courriels": "eml msg pst ost mbox vcf ics",
    "Code": "py js ts html htm css xml json yaml yml c h cpp java cs php rb go rs sh bat ps1 sql",
    "Executables": "exe dll msi so elf bin com deb rpm class",
    "Polices": "ttf otf woff woff2",
}
EXT_TO_CAT = {e: cat for cat, exts in CATEGORIES.items() for e in exts.split()}
EQUIVALENT = {"jpeg": "jpg", "tiff": "tif", "htm": "html", "yml": "yaml", "mpeg": "mpg", "aif": "aiff",
              "heif": "heic", "midi": "mid", "oga": "ogg", "m4v": "mp4", "tgz": "gz"}

# (offset, signature, extension)
MAGIC = [
    (0, b"\xff\xd8\xff", "jpg"), (0, b"\x89PNG\r\n\x1a\n", "png"), (0, b"GIF87a", "gif"),
    (0, b"GIF89a", "gif"), (0, b"BM", "bmp?"), (0, b"II*\x00", "tif"), (0, b"MM\x00*", "tif"),
    (0, b"8BPS", "psd"), (0, b"\x00\x00\x01\x00", "ico?"), (0, b"%PDF-", "pdf"),
    (0, b"{\\rtf", "rtf"), (0, b"PK\x03\x04", "zip"), (0, b"PK\x05\x06", "zip"),
    (0, b"Rar!\x1a\x07", "rar"), (0, b"7z\xbc\xaf\x27\x1c", "7z"), (0, b"\x1f\x8b", "gz"),
    (0, b"BZh", "bz2"), (0, b"\xfd7zXZ\x00", "xz"), (0, b"\x28\xb5\x2f\xfd", "zst"),
    (0, b"MSCF", "cab"), (257, b"ustar", "tar"), (0, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "ole"),
    (0, b"SQLite format 3\x00", "sqlite"), (0, b"ID3", "mp3"), (0, b"fLaC", "flac"),
    (0, b"OggS", "ogg"), (0, b"MThd", "mid"), (0, b"#!AMR", "amr"), (0, b"FORM", "aiff?"),
    (0, b"\x1a\x45\xdf\xa3", "mkv"), (0, b"FLV", "flv"), (0, b"\x00\x00\x01\xba", "mpg"),
    (0, b"\x00\x00\x01\xb3", "mpg"), (0, b"\x30\x26\xb2\x75\x8e\x66\xcf\x11", "wmv"),
    (0, b"MZ", "exe"), (0, b"\x7fELF", "elf"), (0, b"\xca\xfe\xba\xbe", "class"),
    (0, b"\x00\x01\x00\x00\x00", "ttf"), (0, b"OTTO", "otf"), (0, b"wOFF", "woff"), (0, b"wOF2", "woff2"),
    (0, b"!BDN", "pst"), (0, b"AT&TFORM", "djvu"), (0, b"BEGIN:VCARD", "vcf"),
    (0, b"BEGIN:VCALENDAR", "ics"), (0, b"conectix", "vhd"), (0, b"KDMV", "vmdk"),
    (0, b"QFI\xfb", "qcow2"), (0, b"vhdxfile", "vhdx"), (0x8001, b"CD001", "iso"),
    (0, b"!<arch>\ndebian", "deb"), (0, b"\xed\xab\xee\xdb", "rpm"), (0, b"RIFF", "riff"),
    (4, b"ftyp", "ftyp"), (0, b"\xff\xfb", "mp3"), (0, b"\xff\xf3", "mp3"), (0, b"\xff\xf2", "mp3"),
    (0, b"\xff\xf1", "aac"), (0, b"\xff\xf9", "aac"), (0, b"Standard Jet DB", "mdb"),
    (0, b"Standard ACE DB", "accdb"), (0, b"From ", "mbox?"), (0, b"%!PS", "ps"),
]
HEAD_READ = 36 * 1024  # couvre la signature ISO (0x8001)


def _ftyp(head):
    brand = head[8:12]
    if brand in (b"qt  ",):
        return "mov"
    if brand in (b"M4A ", b"M4B ", b"M4P "):
        return "m4a"
    if brand in (b"heic", b"heix", b"mif1", b"msf1", b"hevc"):
        return "heic"
    if brand.startswith(b"3g"):
        return "3gp"
    if brand in (b"crx ",):
        return "cr2"
    return "mp4"


def _riff(head):
    kind = head[8:12]
    return {b"WAVE": "wav", b"AVI ": "avi", b"WEBP": "webp"}.get(kind, "riff")


def _zip_kind(path):
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist()[:2000])
            if "mimetype" in names:
                mt = z.read("mimetype")[:100]
                for key, ext in ((b"opendocument.text", "odt"), (b"opendocument.spreadsheet", "ods"),
                                 (b"opendocument.presentation", "odp"), (b"epub", "epub")):
                    if key in mt:
                        return ext
            if any(n.startswith("word/") for n in names):
                return "docx"
            if any(n.startswith("xl/") for n in names):
                return "xlsx"
            if any(n.startswith("ppt/") for n in names):
                return "pptx"
            if "AndroidManifest.xml" in names:
                return "apk"
            if "META-INF/MANIFEST.MF" in names:
                return "jar"
    except Exception:
        pass
    return "zip"


def _ole_kind(head):
    blob = head.replace(b"\x00", b"")
    if b"WordDocument" in blob:
        return "doc"
    if b"Workbook" in blob or b"Book" in blob:
        return "xls"
    if b"PowerPoint Document" in blob:
        return "ppt"
    if b"__substg1.0_" in blob:
        return "msg"
    return "doc"


def _text_kind(head):
    if not head:
        return None
    sample = head[:8192]
    if b"\x00" in sample:
        return None
    try:
        text = sample.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = sample.decode("latin-1")
        except UnicodeDecodeError:
            return None
    printable = sum(c.isprintable() or c in "\r\n\t" for c in text) / max(1, len(text))
    if printable < 0.95:
        return None
    t = text.lstrip("﻿ \r\n\t").lower()
    if t.startswith("<!doctype html") or t.startswith("<html"):
        return "html"
    if t.startswith("<?xml") or t.startswith("<svg"):
        return "svg" if "<svg" in t[:2000] else "xml"
    if t[:1] in "{[" and t.rstrip()[-1:] in "}]":
        return "json"
    if t.startswith("#!") and ("python" in t[:80]):
        return "py"
    if t.startswith("#!"):
        return "sh"
    lines = [ln for ln in text.splitlines()[:20] if ln.strip()]
    if len(lines) >= 2:
        for sep in (";", ",", "\t"):
            counts = {ln.count(sep) for ln in lines[:-1] or lines}
            if len(counts) == 1 and counts.pop() >= 1:
                return "csv"
    if re.match(r"^(received|from|return-path|message-id|mime-version):", t):
        return "eml"
    return "txt"


def sniff(path, head=None):
    """Type réel d'après les octets ; None si non reconnu."""
    if head is None:
        try:
            with open(path, "rb") as f:
                head = f.read(HEAD_READ)
        except OSError:
            return None
    for off, sig, ext in MAGIC:
        if head[off:off + len(sig)] == sig:
            if ext == "ftyp":
                return _ftyp(head)
            if ext == "riff":
                return _riff(head)
            if ext == "zip":
                return _zip_kind(path)
            if ext == "ole":
                return _ole_kind(head)
            if ext.endswith("?"):           # signature courte : confirmation légère
                base = ext[:-1]
                if base == "bmp" and len(head) > 14 and head[6:10] == b"\x00\x00\x00\x00":
                    return "bmp"
                if base == "ico" and len(head) > 6 and 0 < head[4] < 64:
                    return "ico"
                if base == "aiff" and head[8:12] in (b"AIFF", b"AIFC"):
                    return "aiff"
                if base == "mbox" and (b"\nFrom:" in head[:4096] or b"\nSubject:" in head[:4096]):
                    return "mbox"
                continue
            if ext == "exe" and len(head) > 0x40:
                return "dll" if path.lower().endswith(".dll") else "exe"
            return ext
    return _text_kind(head)


def norm_ext(ext):
    ext = (ext or "").lower().lstrip(".")
    return EQUIVALENT.get(ext, ext)


def identify(path):
    """Renvoie dict(ext, category, by, fixed, orig_ext)."""
    orig = norm_ext(os.path.splitext(path)[1])
    real = sniff(path)
    if real:
        real = norm_ext(real)
        # Une extension plus précise d'une même famille est conservée (ex. .txt / .md, .xml / .svg)
        compatible = {("txt", "md"), ("txt", "tex"), ("txt", "sql"), ("txt", "c"), ("txt", "h"),
                      ("txt", "cpp"), ("txt", "java"), ("txt", "js"), ("txt", "ts"), ("txt", "css"),
                      ("txt", "php"), ("txt", "rb"), ("txt", "go"), ("txt", "rs"), ("txt", "py"),
                      ("txt", "yaml"), ("txt", "bat"), ("txt", "ps1"), ("txt", "cs"), ("txt", "csv"),
                      ("csv", "txt"), ("xml", "svg"), ("zip", "jar"), ("exe", "com"), ("txt", "sh"),
                      ("json", "txt"), ("txt", "json"), ("txt", "html"), ("html", "htm"),
                      ("elf", "so"), ("mp3", "mp3"), ("mp4", "m4a"), ("mp4", "mov"), ("txt", "ics"),
                      ("txt", "vcf"), ("txt", "eml"), ("eml", "txt"), ("txt", "mbox"), ("riff", "wav"),
                      ("tif", "cr2"), ("tif", "nef"), ("tif", "arw"), ("tif", "dng"), ("tif", "orf"),
                      ("tif", "rw2"), ("doc", "xls"), ("doc", "ppt"), ("doc", "msg"), ("xls", "doc"),
                      ("ole", "doc"), ("zip", "xpi"), ("img", "iso"), ("gz", "tgz")}
        if orig and (orig == real or (real, orig) in compatible):
            ext, by = orig, "magic+ext"
        else:
            ext, by = real, "magic"
    elif orig and orig in EXT_TO_CAT:
        ext, by = orig, "ext"
    else:
        ext, by = orig, "inconnu"
    cat = EXT_TO_CAT.get(ext, "Autres")
    fixed = bool(ext) and ext != orig and by == "magic"
    return {"ext": ext, "category": cat, "by": by, "fixed": fixed, "orig_ext": orig}


# ── hachage ──
def _hasher():
    return _xxhash.xxh3_128() if _xxhash else hashlib.blake2b(digest_size=20)


def quick_hash(path, size=QUICK_SIZE):
    h = _hasher()
    with open(path, "rb") as f:
        h.update(f.read(size))
    return h.hexdigest()


def full_hash(path, chunk=4 << 20):
    h = _hasher()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


class Deduper:
    """Entonnoir taille → hash rapide → hash complet."""

    def __init__(self):
        self.seen_by_size = {}      # taille -> [chemins de référence]
        self._quick = {}
        self._full = {}
        self.comparisons = 0

    def _q(self, p):
        if p not in self._quick:
            self._quick[p] = quick_hash(p)
        return self._quick[p]

    def _f(self, p, size):
        if size <= QUICK_SIZE:           # le hash rapide couvre déjà tout le fichier
            return self._q(p)
        if p not in self._full:
            self._full[p] = full_hash(p)
        return self._full[p]

    def find_duplicate(self, path, size):
        refs = self.seen_by_size.get(size)
        if not refs:
            return None
        q = self._q(path)
        for ref in refs:
            self.comparisons += 1
            try:
                if self._q(ref) != q:
                    continue
                if self._f(ref, size) == self._f(path, size):
                    return ref
            except OSError:
                continue
        return None

    def register_placed(self, src_path, dest_path, size):
        """Référence le fichier à son emplacement FINAL (indispensable si déplacé)."""
        for cache in (self._quick, self._full):
            if src_path in cache:
                cache[dest_path] = cache.pop(src_path) if src_path != dest_path else cache[src_path]
        refs = self.seen_by_size.setdefault(size, [])
        if src_path in refs:
            refs.remove(src_path)
        refs.append(dest_path)

    def file_hash(self, path, size):
        return self._f(path, size)


_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(name):
    name = _BAD_CHARS.sub("_", name).strip(" .") or "fichier"
    return name[:200]


def unique_path(folder, name):
    base, ext = os.path.splitext(name)
    p, i = os.path.join(folder, name), 1
    while os.path.exists(p):
        p = os.path.join(folder, "%s_%d%s" % (base, i, ext))
        i += 1
    return p


def target_name(path, info):
    name = safe_name(os.path.basename(path))
    base, cur = os.path.splitext(name)
    if info["fixed"] or (info["ext"] and not cur):
        name = "%s.%s" % (base if info["orig_ext"] else name, info["ext"])
    return name


class Classifier:
    def __init__(self, dest_root, logger, index=None, move_files=False, workers=4,
                 stop=None, progress=None, dedup=True, exclude=()):
        self.dest = dest_root
        self.log = logger
        self.index = index
        self.move_files = move_files
        self.workers = max(1, workers)
        self.stop = stop or (lambda: False)
        self.progress = progress
        self.dedup = Deduper() if dedup else None
        self.exclude = set(exclude or ())      # noms ignorés à la racine (rapports d'un outil précédent…)
        self.stats = {"files": 0, "bytes": 0, "fixed": 0, "duplicates": 0, "dup_bytes": 0,
                      "errors": 0, "by_category": {}, "skipped": 0}

    def _walk(self, src_root):
        dest_real = os.path.realpath(self.dest)
        for root, dirs, files in os.walk(src_root):
            # Ne jamais retraiter la destination si elle est à l'intérieur de la source
            dirs[:] = [d for d in dirs if os.path.realpath(os.path.join(root, d)) != dest_real
                       and not os.path.islink(os.path.join(root, d))]
            for fn in files:
                if fn in self.exclude and os.path.samefile(root, src_root):
                    continue
                p = os.path.join(root, fn)
                if os.path.islink(p) or not os.path.isfile(p):
                    continue
                yield p

    def _prepare(self, path):
        try:
            st = os.stat(path)
            info = identify(path)
            return path, st.st_size, st.st_mtime, info, None
        except OSError as e:
            return path, 0, 0, None, e

    def organize(self, src_root, origin_label=None):
        files = list(self._walk(src_root))
        total = len(files)
        if self.progress:
            self.progress(0, total)
        t0 = time.time()
        done = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.workers) as pool:
            # identification en parallèle, placement séquentiel (déduplication cohérente)
            for path, size, mtime, info, error in pool.map(self._prepare, files):
                if self.stop():
                    self.log.warn("classifier", "arrêt demandé", traites=done, total=total)
                    break
                done += 1
                if error or info is None:
                    self.stats["errors"] += 1
                    self.log.err("classifier", "fichier illisible", fichier=path, erreur=error)
                    continue
                self._place(path, size, mtime, info, src_root, origin_label)
                if self.progress:
                    self.progress(done, total)
        dur = max(time.time() - t0, 1e-6)
        self.log.ok("classifier", "tri terminé", fichiers=self.stats["files"], doublons=self.stats["duplicates"],
                    corriges=self.stats["fixed"], erreurs=self.stats["errors"],
                    mo_s=self.stats["bytes"] / dur / 1e6)
        return self.stats

    def _place(self, path, size, mtime, info, src_root, origin_label):
        rel_origin = os.path.relpath(path, src_root)
        orig_display = os.path.join(origin_label, rel_origin) if origin_label else path
        cat = info["category"]
        sub = info["ext"] or "sans_extension"
        name = target_name(path, info)
        dup_of = None
        try:
            if self.dedup:
                dup_of = self.dedup.find_duplicate(path, size)
        except OSError as e:
            self.log.err("dedup", "hachage impossible", fichier=path, erreur=e)
        folder = os.path.join(self.dest, DUP_DIR, cat, sub) if dup_of else os.path.join(self.dest, cat, sub)
        os.makedirs(folder, exist_ok=True)
        dest = unique_path(folder, name)
        try:
            if self.move_files:
                shutil.move(path, dest)
            else:
                shutil.copy2(path, dest)
        except OSError as e:
            self.stats["errors"] += 1
            self.log.err("classifier", "copie impossible", fichier=path, erreur=e)
            return
        digest = None
        if dup_of:
            self.stats["duplicates"] += 1
            self.stats["dup_bytes"] += size
            status = "DUP"
            self.log.dup("dedup", "doublon isolé", fichier=os.path.basename(path),
                         original=os.path.relpath(dup_of, self.dest), taille=size)
        else:
            status = "FIX" if info["fixed"] else "OK"
            if self.dedup:
                self.dedup.register_placed(path, dest, size)
            if info["fixed"]:
                self.stats["fixed"] += 1
                self.log.fix("classifier", "extension corrigée", fichier=os.path.basename(path),
                             vers=os.path.basename(dest), type=info["ext"])
        self.stats["files"] += 1
        self.stats["bytes"] += size
        c = self.stats["by_category"].setdefault(cat, {"count": 0, "bytes": 0})
        c["count"] += 1
        c["bytes"] += size
        if self.index is not None:
            self.index.add(filename=os.path.basename(dest), ext=info["ext"], category=cat, size=size,
                           mtime=mtime, orig_path=orig_display, current_path=dest, status=status,
                           hash=digest, duplicate_of=dup_of)
