"""Récupération des fichiers supprimés par lecture directe du système de fichiers (Python pur).

Fonctionne sous Windows comme sous Linux, sans outil externe, en lecture seule :
  - FAT12 / FAT16 / FAT32 : entrées de répertoire marquées 0xE5, noms longs (VFAT) retrouvés
    avec leur somme de contrôle (le premier caractère effacé du nom court est reconstitué) ;
  - exFAT : entrées « Fichier » dont le bit « en service » est retombé, chaîne FAT ou
    allocation contiguë (NoFatChain) ;
  - NTFS : enregistrements de la MFT non utilisés, noms et dossiers d'origine (chaîne des
    parents), données résidentes ou listes de fragments (runlists), dates d'origine, contrôle
    des clusters réattribués depuis la suppression ($Bitmap).

Btrfs : voir turbo/fs_btrfs.py (lecture des arbres, sous-volumes, anciennes racines).
XFS : lecteur dédié (turbo/fs_xfs.py) — clusters d'inodes libres dont le mode et les extents ont été
conservés, noms retrouvés dans les répertoires (y compris l'espace libéré des blocs de répertoire).

ext2/3/4 : lecteur dédié (turbo/fs_ext.py) — entrées de répertoire effacées, inodes libérés aux
pointeurs conservés et copies d'inodes restées dans le journal (ext4 vide les pointeurs à la suppression).

Chaque entrée renvoyée : {path, size, deleted, status, runs=[(octet, longueur)], data, mtime, note}
  status : « intact » (chaîne connue), « probable » (supposé contigu ou clusters libres),
           « écrasé ? » (des clusters ont été réattribués depuis la suppression).
"""
import datetime
import os
import re
import struct

from turbo.dense_logger import Issues

MODULE = "UNDEL"
MAX_DIR_ENTRIES = 200000
MAX_META = 256 * 1024 * 1024          # plafond d'une structure lue d'un bloc (FAT, bitmap…)
CHUNK = 64 * 1024                     # lecture des métadonnées par morceaux (un secteur HS ne coûte qu'un morceau)


def _rd(reader, off, n, issues=None):
    if off < 0 or n <= 0:
        return b""
    try:
        b = reader.read(off, n)
    except OSError as e:
        if issues is not None:
            issues.add("illisible", "zone illisible", "zones illisibles", "octet %d" % off, _why(e))
        return b""
    return b or b""


def _why(e):
    return "%s%s" % (e.__class__.__name__, " %s" % e.errno if getattr(e, "errno", None) else "")


def _rd_chunks(reader, off, n, issues, alt=None):
    """Lit n octets par morceaux de 64 Kio. Morceau illisible : relu dans la copie `alt` (seconde FAT)
    si elle existe, sinon remplacé par des zéros, et journalisé. S'arrête à la fin du support."""
    out = bytearray()
    p = 0
    while p < n:
        k = min(CHUNK, n - p)
        try:
            b = reader.read(off + p, k) or b""
        except OSError as e:
            b = None
            if alt is not None:
                try:
                    b = reader.read(alt + p, k) or b""
                except OSError:
                    b = None
            issues.add("illisible", "zone illisible", "zones illisibles", "octet %d" % (off + p),
                       _why(e) + (" (copie de secours utilisée)" if b else ""))
            if not b:
                b = bytes(k)
        out += b
        if len(b) < k:
            break                               # fin du support (image tronquée)
        p += k
    return bytes(out)


def _size_of(reader):
    try:
        return max(0, int(getattr(reader, "size", 0) or 0))
    except (TypeError, ValueError):
        return 0


def safe_component(name):
    name = (name or "").replace("\x00", "").strip()
    name = re.sub(r'[<>:"|?*\\/\x01-\x1f]', "_", name)[:200].rstrip(" .")
    if name in ("", ".", ".."):
        return "_"
    if name.split(".")[0].upper() in ("CON", "PRN", "AUX", "NUL") or re.match(r"^(COM|LPT)\d$", name.split(".")[0].upper()):
        name = "_" + name
    return name


# ═════════════════════════════════════════════════════════════════════════════
#  FAT12 / FAT16 / FAT32
# ═════════════════════════════════════════════════════════════════════════════

def _lfn_checksum(short11):
    s = 0
    for c in short11:
        s = (((s & 1) << 7) + (s >> 1) + c) & 0xFF
    return s


def _fat_time(d, t):
    try:
        return datetime.datetime((d >> 9) + 1980, (d >> 5) & 15, d & 31, t >> 11, (t >> 5) & 63,
                                 (t & 31) * 2).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _fat_dates(e):
    """Dates d'une entrée de répertoire FAT : modification (22/24), création (14/16), accès (18, jour seul)."""
    mt, md, ct, cd, ad = struct.unpack_from("<H", e, 22)[0], struct.unpack_from("<H", e, 24)[0], \
        struct.unpack_from("<H", e, 14)[0], struct.unpack_from("<H", e, 16)[0], struct.unpack_from("<H", e, 18)[0]
    return {"mtime": _fat_time(md, mt), "crtime": _fat_time(cd, ct) if cd else None,
            "atime": _fat_time(ad, 0) if ad else None}


class FatVolume:
    def __init__(self, reader, offset=0, issues=None):
        self.r, self.off = reader, offset
        self.issues = issues if issues is not None else Issues(MODULE)
        b = _rd(reader, offset, 512, self.issues)
        if len(b) < 512 or b[510:512] != b"\x55\xaa":
            raise ValueError("secteur de démarrage FAT invalide")
        self.bps = struct.unpack_from("<H", b, 11)[0]
        self.spc = b[13]
        if self.bps not in (512, 1024, 2048, 4096) or not self.spc or self.spc & (self.spc - 1):
            raise ValueError("paramètres FAT invalides")
        self.reserved = struct.unpack_from("<H", b, 14)[0]
        self.nfats = b[16] or 1
        self.root_entries = struct.unpack_from("<H", b, 17)[0]
        total = struct.unpack_from("<H", b, 19)[0] or struct.unpack_from("<I", b, 32)[0]
        fatsz = struct.unpack_from("<H", b, 22)[0] or struct.unpack_from("<I", b, 36)[0]
        if not self.reserved or not fatsz or not total:
            raise ValueError("géométrie FAT invalide (secteurs réservés, taille de FAT ou du volume nulle)")
        self.cs = self.bps * self.spc
        self.fat_off = offset + self.reserved * self.bps
        self.fatsz = fatsz * self.bps
        root_sectors = (self.root_entries * 32 + self.bps - 1) // self.bps
        self.root_off = self.fat_off + self.nfats * self.fatsz
        self.data_off = self.root_off + root_sectors * self.bps
        data_sectors = total - (self.reserved + self.nfats * fatsz + root_sectors)
        if data_sectors < self.spc:
            raise ValueError("géométrie FAT incohérente (zone de données vide ou négative)")
        self.nclusters = min(data_sectors // self.spc, 0x0FFFFFF5)
        self.kind = "FAT12" if self.nclusters < 4085 else ("FAT16" if self.nclusters < 65525 else "FAT32")
        # clusters réellement présents sur le support (image tronquée, partition plus petite que déclaré)
        self.limit = self.nclusters
        avail = _size_of(reader)
        if avail:
            fit = max(0, (avail - self.data_off) // self.cs)
            if fit < self.nclusters:
                self.issues.add("tronque", "volume tronqué", "volumes tronqués", "octet %d" % offset,
                                "%s : %d clusters présents sur %d déclarés" % (self.kind, fit, self.nclusters))
                self.limit = fit
        self.root_cluster = struct.unpack_from("<I", b, 44)[0] if self.kind == "FAT32" else 0
        width = {"FAT12": 1.5, "FAT16": 2, "FAT32": 4}[self.kind]
        need = min(self.fatsz, int((self.limit + 2) * width) + 2, MAX_META)
        alt = self.fat_off + self.fatsz if self.nfats > 1 else None
        self.fat = _rd_chunks(reader, self.fat_off, need, self.issues, alt)
        if len(self.fat) < need and "tronque" not in self.issues:
            self.issues.add("fat_courte", "FAT tronquée", "FAT tronquées", "octet %d" % (self.fat_off + len(self.fat)),
                            "%d octets lus sur %d" % (len(self.fat), need))
        self.bad_marker = {"FAT12": 0xFF7, "FAT16": 0xFFF7, "FAT32": 0x0FFFFFF7}[self.kind]
        # budget de clusters examinés : des entrées corrompues (tailles géantes, chaînes croisées)
        # ne doivent pas faire parcourir le volume des milliers de fois
        self.budget = max(4 * (self.limit + 2), 1 << 22)

    def _spend(self, n=1):
        self.budget -= n
        if self.budget < 0:
            if self.budget + n >= 0:
                self.issues.add("budget", "parcours abrégé (structures incohérentes)", "parcours abrégés",
                                None, "trop de clusters examinés : clusters supposés contigus sans vérification")
            return False
        return True

    def entry(self, c):
        f = self.fat
        if self.kind == "FAT12":
            i = c + c // 2
            if i + 1 >= len(f):
                return 0
            v = f[i] | (f[i + 1] << 8)
            return v >> 4 if c & 1 else v & 0xFFF
        if self.kind == "FAT16":
            return struct.unpack_from("<H", f, c * 2)[0] if c * 2 + 2 <= len(f) else 0
        return struct.unpack_from("<I", f, c * 4)[0] & 0x0FFFFFFF if c * 4 + 4 <= len(f) else 0

    def eoc(self, v):
        return v >= {"FAT12": 0xFF8, "FAT16": 0xFFF8, "FAT32": 0x0FFFFFF8}[self.kind]

    def coff(self, c):
        return self.data_off + (c - 2) * self.cs

    def valid(self, c):
        return 2 <= c < self.limit + 2

    def chain(self, c, limit=None):
        """Chaîne FAT à partir du cluster c. Boucles, clusters hors du volume, clusters marqués
        défectueux et chaînes interrompues sont détectés, journalisés et arrêtent la chaîne."""
        out, seen = [], set()
        while self.valid(c):
            if c in seen:
                self.issues.add("fat_cycle", "chaîne FAT cyclique", "chaînes FAT cycliques", "cluster %d" % c,
                                "la chaîne revient sur un cluster déjà lu")
                break
            seen.add(c)
            out.append(c)
            if (limit and len(out) >= limit) or not self._spend():
                break
            n = self.entry(c)
            if self.eoc(n):
                break
            if not self.valid(n):
                if n == self.bad_marker:
                    why = "cluster marqué défectueux"
                elif n in (0, 1):
                    why = "chaîne interrompue (cluster libre)"
                else:
                    why = "cluster suivant hors du volume"
                self.issues.add("fat_cassee", "chaîne FAT cassée", "chaînes FAT cassées", "cluster %d → %d" % (c, n), why)
                break
            c = n
        return out

    def runs_of(self, clusters, size):
        if isinstance(clusters, range):                 # clusters contigus : un seul fragment
            n = min(size, len(clusters) * self.cs)
            return [(self.coff(clusters.start), n)] if n > 0 else []
        runs, left = [], size
        for c in clusters:
            if left <= 0:
                break
            n = min(self.cs, left)
            if runs and runs[-1][0] + runs[-1][1] == self.coff(c):
                runs[-1][1] += n
            else:
                runs.append([self.coff(c), n])
            left -= n
        return [tuple(r) for r in runs]

    def deleted_clusters(self, start, size):
        """Fichier supprimé : la chaîne FAT est effacée. On suppose les clusters contigus en
        sautant ceux qui sont aujourd'hui alloués à d'autres fichiers (méthode classique)."""
        need = max(1, (size + self.cs - 1) // self.cs)
        out, c, skipped = [], start, 0
        while len(out) < need and self.valid(c):
            if not self._spend():
                if not out:
                    return range(start, min(start + need, self.limit + 2)), skipped
                break
            if self.entry(c) == 0 or c == start:
                out.append(c)
            else:
                skipped += 1
                if skipped > 4096:
                    break
            c += 1
        return out, skipped

    def _dir_bytes(self, cluster, deleted=False):
        if cluster == 0 and self.kind != "FAT32":
            return _rd_chunks(self.r, self.root_off, self.root_entries * 32, self.issues)
        max_cl = MAX_DIR_ENTRIES * 32 // self.cs + 1          # un dossier ne dépasse pas MAX_DIR_ENTRIES
        if not deleted:
            return b"".join(_rd_chunks(self.r, self.coff(c), self.cs, self.issues)
                            for c in self.chain(cluster, limit=max_cl))
        # dossier supprimé : clusters contigus tant qu'ils ressemblent à des entrées de répertoire
        out = b""
        for i in range(min(64, max_cl)):
            c = cluster + i
            if not self.valid(c) or (i and self.entry(c) != 0):
                break
            b = _rd_chunks(self.r, self.coff(c), self.cs, self.issues)
            if i and not _looks_like_dir(b):
                break
            out += b
        return out

    def walk(self, include_live=False):
        res = []
        seen = set()
        stack = [(self.root_cluster, "", False)]
        while stack:
            cl, path, deleted_parent = stack.pop()
            if cl in seen and cl:
                self.issues.add("dir_boucle", "dossier en boucle ignoré", "dossiers en boucle ignorés",
                                "cluster %d" % cl, "dossier déjà parcouru (structure croisée)")
                continue
            seen.add(cl)
            data = self._dir_bytes(cl, deleted_parent)
            lfn = []
            for i in range(0, min(len(data), MAX_DIR_ENTRIES * 32), 32):
                e = data[i:i + 32]
                if len(e) < 32 or e[0] == 0x00:
                    break
                attr = e[11]
                if attr == 0x0F:
                    lfn.append(e)
                    if len(lfn) > 20:                      # un nom long tient en 20 entrées au plus
                        lfn = lfn[-20:]
                    continue
                pieces, lfn = lfn, []
                if attr & 0x08:
                    continue
                deleted = e[0] == 0xE5
                short = bytearray(e[0:11])
                name = None
                if pieces:
                    chk = pieces[0][13]
                    if all(p[13] == chk for p in pieces):
                        if deleted:
                            for c in range(0x20, 0x7F):
                                short[0] = c
                                if _lfn_checksum(short) == chk:
                                    break
                        if _lfn_checksum(short) == chk or deleted:
                            txt = b""
                            for p in reversed(pieces):
                                txt += p[1:11] + p[14:26] + p[28:32]
                            name = txt.decode("utf-16-le", "replace").split("\x00")[0].replace("￿", "")
                if name is None:
                    if deleted:
                        short[0] = 0x5F
                    base = bytes(short[:8]).decode("cp850", "replace").rstrip()
                    ext = bytes(short[8:11]).decode("cp850", "replace").rstrip()
                    if e[12] & 0x08:
                        base = base.lower()
                    if e[12] & 0x10:
                        ext = ext.lower()
                    name = base + ("." + ext if ext else "")
                if name in (".", "..") or bytes(e[0:2]) in (b". ", b".."):
                    continue
                start = struct.unpack_from("<H", e, 26)[0] | (
                    (struct.unpack_from("<H", e, 20)[0] << 16) if self.kind == "FAT32" else 0)
                size = struct.unpack_from("<I", e, 28)[0]
                full = path + "/" + name if path else name
                is_dir = bool(attr & 0x10)
                if start and not self.valid(start):
                    self.issues.add("entree_hors", "entrée de répertoire vers un cluster hors du volume",
                                    "entrées de répertoire vers un cluster hors du volume",
                                    "%s (cluster %d)" % (full[:60], start), "premier cluster invalide")
                if is_dir:
                    if self.valid(start):
                        stack.append((start, full, deleted or deleted_parent))
                    continue
                gone = deleted or deleted_parent
                if not gone and not include_live:
                    continue
                if size == 0:
                    res.append(dict(_fat_dates(e), path=full, size=0, deleted=gone, status="vide",
                                    runs=[], data=b"", note="fichier vide"))
                    continue
                if not self.valid(start):
                    if gone:
                        res.append(dict(_fat_dates(e), path=full, size=size, deleted=True, status="vide", runs=[],
                                        note="fichier supprimé sans données"))
                    continue
                if gone:
                    cls, skipped = self.deleted_clusters(start, size)
                    status = "probable" if self.entry(start) == 0 else "écrasé ?"
                    note = "chaîne FAT effacée : clusters supposés contigus" + (
                        " (%d cluster(s) occupé(s) sauté(s))" % skipped if skipped else "")
                else:
                    cls, status, note = self.chain(start), "intact", ""
                runs = self.runs_of(cls, size)
                if sum(n for _o, n in runs) < size:
                    status = "partiel"
                    note = (note + " ; " if note else "") + "données incomplètes (chaîne courte ou volume tronqué)"
                res.append(dict(_fat_dates(e), path=full, size=size, deleted=gone, status=status, runs=runs, note=note))
        return res


def _looks_like_dir(b):
    ok = 0
    for i in range(0, min(len(b), 512), 32):
        e = b[i:i + 32]
        if len(e) < 32 or e[0] == 0:
            break
        if e[11] in (0x0F,) or (e[11] & 0xC0) == 0 and all(32 <= c < 127 or c in (0xE5,) or c >= 128 for c in e[1:11]):
            ok += 1
        else:
            return False
    return ok > 0


# ═════════════════════════════════════════════════════════════════════════════
#  exFAT
# ═════════════════════════════════════════════════════════════════════════════

class ExFatVolume:
    def __init__(self, reader, offset=0, issues=None):
        self.r, self.off = reader, offset
        self.issues = issues if issues is not None else Issues(MODULE)
        b = _rd(reader, offset, 512, self.issues)
        if b[3:11] != b"EXFAT   " or len(b) < 512:
            raise ValueError("secteur de démarrage exFAT invalide")
        bps_shift, spc_shift = b[108], b[109]
        if not 9 <= bps_shift <= 12 or bps_shift + spc_shift > 25:
            raise ValueError("paramètres exFAT invalides (secteur 2^%d, cluster 2^%d secteurs)" % (bps_shift, spc_shift))
        self.bps = 1 << bps_shift
        self.cs = self.bps << spc_shift
        self.fat_off = offset + struct.unpack_from("<I", b, 80)[0] * self.bps
        fat_len = struct.unpack_from("<I", b, 84)[0] * self.bps
        self.heap = offset + struct.unpack_from("<I", b, 88)[0] * self.bps
        self.nclusters = min(struct.unpack_from("<I", b, 92)[0], 0xFFFFFFF5)
        self.root = struct.unpack_from("<I", b, 96)[0]
        if not self.nclusters or not fat_len:
            raise ValueError("géométrie exFAT invalide (aucun cluster ou FAT vide)")
        self.limit = self.nclusters
        avail = _size_of(reader)
        if avail:
            fit = max(0, (avail - self.heap) // self.cs)
            if fit < self.nclusters:
                self.issues.add("tronque", "volume tronqué", "volumes tronqués", "octet %d" % offset,
                                "exFAT : %d clusters présents sur %d déclarés" % (fit, self.nclusters))
                self.limit = fit
        if not 2 <= self.root < self.nclusters + 2:
            raise ValueError("répertoire racine exFAT hors du volume (cluster %d)" % self.root)
        need = min(fat_len, (self.limit + 2) * 4, MAX_META)
        self.fat = _rd_chunks(reader, self.fat_off, need, self.issues)
        if len(self.fat) < need and "tronque" not in self.issues:
            self.issues.add("fat_courte", "FAT tronquée", "FAT tronquées", "octet %d" % (self.fat_off + len(self.fat)),
                            "%d octets lus sur %d" % (len(self.fat), need))
        self.kind = "exFAT"
        self.bitmap = None

    def valid(self, c):
        return 2 <= c < self.limit + 2

    def coff(self, c):
        return self.heap + (c - 2) * self.cs

    def entry(self, c):
        return struct.unpack_from("<I", self.fat, c * 4)[0] if c * 4 + 4 <= len(self.fat) else 0

    def allocated(self, c):
        if not self.bitmap or not self.valid(c):
            return False
        i = c - 2
        return bool(self.bitmap[i // 8] >> (i % 8) & 1) if i // 8 < len(self.bitmap) else False

    def _fat_chain(self, first, need):
        out, c, seen = [], first, set()
        need = min(need, 1 << 22)                       # au-delà : supposé contigu (range)
        while self.valid(c) and len(out) < need:
            if c in seen:
                self.issues.add("fat_cycle", "chaîne FAT cyclique", "chaînes FAT cycliques", "cluster %d" % c,
                                "la chaîne revient sur un cluster déjà lu")
                break
            seen.add(c)
            out.append(c)
            c = self.entry(c)
        return out

    def clusters(self, first, size, contiguous):
        need = min(max(1, (size + self.cs - 1) // self.cs), self.limit)
        if contiguous:
            return range(first, min(first + need, self.limit + 2))
        out = self._fat_chain(first, need)
        if len(out) < need:          # chaîne effacée : on complète en supposant la contiguïté
            out = range(first, min(first + need, self.limit + 2))
        return out

    def runs_of(self, clusters, size):
        return FatVolume.runs_of(self, clusters, size)

    def _dir(self, first, contiguous, size=None):
        max_cl = MAX_DIR_ENTRIES * 32 // self.cs + 1
        if contiguous:
            n = min(max(1, ((size or self.cs) + self.cs - 1) // self.cs), max_cl)
            cl = [first + i for i in range(n)]
        else:
            cl = self._fat_chain(first, max_cl)
        return b"".join(_rd_chunks(self.r, self.coff(c), self.cs, self.issues) for c in cl if self.valid(c))

    def walk(self, include_live=False):
        res = []
        stack = [(self.root, False, None, "", False)]
        seen = set()
        while stack:
            first, contig, size, path, del_parent = stack.pop()
            if first in seen:
                self.issues.add("dir_boucle", "dossier en boucle ignoré", "dossiers en boucle ignorés",
                                "cluster %d" % first, "dossier déjà parcouru (structure croisée)")
                continue
            seen.add(first)
            data = self._dir(first, contig, size)
            i = 0
            while i + 32 <= len(data) and i < MAX_DIR_ENTRIES * 32:
                t = data[i]
                if t == 0x00:
                    break
                if t == 0x81 and self.bitmap is None:          # bitmap d'allocation
                    bc, bl = struct.unpack_from("<IQ", data, i + 20)
                    if self.valid(bc):
                        self.bitmap = _rd_chunks(self.r, self.coff(bc), min(bl, (self.limit + 7) // 8 + 1, MAX_META),
                                                 self.issues)
                    else:
                        self.bitmap = b""
                        self.issues.add("bitmap", "bitmap d'allocation illisible", "bitmaps d'allocation illisibles",
                                        "cluster %d" % bc, "cluster hors du volume")
                if t in (0x85, 0x05):
                    sec = data[i + 1]
                    attrs = struct.unpack_from("<H", data, i + 4)[0]
                    mts = struct.unpack_from("<I", data, i + 12)[0]
                    grp = data[i:i + 32 * (sec + 1)]
                    at = i
                    i += 32 * (sec + 1)
                    if len(grp) < 64 or grp[32] & 0x7F != 0x40:
                        self.issues.add("entree", "entrée exFAT incomplète", "entrées exFAT incomplètes",
                                        "dossier %d, octet %d" % (first, at), "entrée « flux » absente ou tronquée")
                        continue
                    st = grp[32:64]
                    flags, nlen = st[1], st[3]
                    fc = struct.unpack_from("<I", st, 20)[0]
                    dlen = struct.unpack_from("<Q", st, 24)[0]
                    name = ""
                    for k in range(2, sec + 1):
                        ne = grp[32 * k:32 * (k + 1)]
                        if len(ne) == 32 and ne[0] & 0x7F == 0x41:
                            name += ne[2:32].decode("utf-16-le", "replace")
                    name = name[:nlen]
                    deleted = t == 0x05 or del_parent
                    full = path + "/" + name if path else name
                    nofat = bool(flags & 2)
                    if fc and not self.valid(fc):
                        self.issues.add("entree_hors", "entrée de répertoire vers un cluster hors du volume",
                                        "entrées de répertoire vers un cluster hors du volume",
                                        "%s (cluster %d)" % (full[:60], fc), "premier cluster invalide")
                    if attrs & 0x10:
                        if self.valid(fc):
                            stack.append((fc, nofat, dlen, full, deleted))
                        continue
                    if not deleted and not include_live:
                        continue
                    mtime = _fat_time(mts >> 16, mts & 0xFFFF)
                    if dlen == 0:
                        res.append({"path": full, "size": 0, "deleted": deleted, "status": "vide",
                                    "data": b"", "runs": [], "mtime": mtime, "note": "fichier vide"})
                        continue
                    if not self.valid(fc):
                        continue
                    cls = self.clusters(fc, dlen, nofat)
                    if not deleted:
                        status, note = "intact", ""
                    elif any(self.allocated(c) for c in cls[:4096]):
                        status, note = "écrasé ?", "des clusters ont été réutilisés depuis la suppression"
                    else:
                        status = "probable" if not nofat else "intact"
                        note = "allocation contiguë (exFAT NoFatChain)" if nofat else "chaîne FAT conservée"
                    runs = self.runs_of(cls, dlen)
                    if sum(n for _o, n in runs) < dlen:
                        status = "partiel"
                        note = (note + " ; " if note else "") + "données incomplètes (taille aberrante ou volume tronqué)"
                    cts, ats = struct.unpack_from("<II", grp, 8)
                    res.append({"path": full, "size": dlen, "deleted": deleted, "status": status,
                                "runs": runs, "mtime": mtime, "note": note,
                                "crtime": _fat_time(cts >> 16, cts & 0xFFFF) if cts else None,
                                "atime": _fat_time(ats >> 16, ats & 0xFFFF) if ats else None})
                    continue
                i += 32
        return res


# ═════════════════════════════════════════════════════════════════════════════
#  NTFS
# ═════════════════════════════════════════════════════════════════════════════

def decode_runlist(b, pos):
    """Liste de fragments NTFS -> [(lcn|None, nombre_de_clusters)] (None = zone creuse)."""
    runs, lcn = [], 0
    while 0 <= pos < len(b):
        h = b[pos]
        if h == 0:
            break
        ln_sz, off_sz = h & 0x0F, h >> 4
        pos += 1
        if pos + ln_sz + off_sz > len(b) or ln_sz == 0 or ln_sz > 8 or off_sz > 8:
            break
        length = int.from_bytes(b[pos:pos + ln_sz], "little")
        pos += ln_sz
        if off_sz:
            lcn += int.from_bytes(b[pos:pos + off_sz], "little", signed=True)
            runs.append((lcn, length))
        else:
            runs.append((None, length))
        pos += off_sz
    return runs


def _nt_time(v):
    if not v:
        return None
    try:
        return (v - 116444736000000000) / 1e7
    except OverflowError:
        return None


_PARSE_ERRORS = (struct.error, ValueError, IndexError, UnicodeDecodeError, OverflowError)


class NtfsVolume:
    kind = "NTFS"

    def __init__(self, reader, offset=0, issues=None):
        self.r, self.off = reader, offset
        self.issues = issues if issues is not None else Issues(MODULE)
        b = _rd(reader, offset, 512, self.issues)
        if b[3:11] != b"NTFS    " or len(b) < 512:
            raise ValueError("secteur de démarrage NTFS invalide")
        self.bps = struct.unpack_from("<H", b, 11)[0] or 512
        if self.bps not in (512, 1024, 2048, 4096):
            raise ValueError("paramètres NTFS invalides (%d octets par secteur)" % self.bps)
        spc = b[13]
        if spc > 0x80:
            if 256 - spc > 12:
                raise ValueError("paramètres NTFS invalides (taille de cluster)")
            spc = 1 << (256 - spc)
        if not spc or spc & (spc - 1):
            raise ValueError("paramètres NTFS invalides (secteurs par cluster : %d)" % spc)
        self.cs = self.bps * spc
        if self.cs > 2 * 1024 * 1024:
            raise ValueError("paramètres NTFS invalides (cluster de %d octets)" % self.cs)
        self.mft_lcn = struct.unpack_from("<Q", b, 0x30)[0]
        self.mirr_lcn = struct.unpack_from("<Q", b, 0x38)[0]
        crec = struct.unpack_from("<b", b, 0x40)[0]
        self.rec_size = (1 << -crec) if crec < 0 else crec * self.cs
        self.total = struct.unpack_from("<Q", b, 0x28)[0] * self.bps
        if not (256 <= self.rec_size <= 65536):
            raise ValueError("paramètres NTFS invalides")
        avail = _size_of(reader)
        if avail and offset + self.total > avail:
            self.issues.add("tronque", "volume tronqué", "volumes tronqués", "octet %d" % offset,
                            "NTFS : %d octets présents sur %d déclarés" % (max(0, avail - offset), self.total))
            self.total = max(0, avail - offset)
        if not self.total:
            self.total = max(0, avail - offset) if avail else 1 << 62
        self.nclusters = self.total // self.cs
        why = []
        rec0 = self.record_at(offset + self.mft_lcn * self.cs, why) if self.mft_lcn < self.nclusters else None
        data = self._mft_data(rec0)
        if data is None and 0 < self.mirr_lcn < self.nclusters:
            # enregistrement $MFT abîmé : copie miroir ($MFTMirr)
            data = self._mft_data(self.record_at(offset + self.mirr_lcn * self.cs, []))
            if data is not None:
                self.issues.add("mft_miroir", "enregistrement $MFT abîmé, copie miroir utilisée",
                                "enregistrements $MFT abîmés, copie miroir utilisée", "#0",
                                why[0] if why else "enregistrement 0 illisible")
        if data is None:
            raise ValueError("MFT illisible" + (" (%s)" % why[0] if why else ""))
        self.mft_runs = data["runs"]
        self.mft_size = min(data["size"], data.get("init") or data["size"])
        self.bitmap = None

    @classmethod
    def from_mft(cls, reader, start, cs, mft_off, rec_size=1024, bps=512, issues=None):
        """Volume NTFS dont le secteur de démarrage est perdu (formatage, partition supprimée) :
        reconstruit à partir de l'enregistrement $MFT retrouvé à l'octet `mft_off`."""
        self = cls.__new__(cls)
        self.r, self.off, self.issues = reader, start, issues if issues is not None else Issues(MODULE)
        self.bps, self.cs, self.rec_size = bps, cs, rec_size
        avail = _size_of(reader)
        self.total = max(0, avail - start) if avail else 1 << 62
        self.nclusters = self.total // cs
        self.mft_lcn, self.mirr_lcn = (mft_off - start) // cs, 0
        data = self._mft_data(self.record_at(mft_off, []))
        if data is None:
            raise ValueError("MFT illisible")
        self.mft_runs = data["runs"]
        self.mft_size = min(data["size"], data.get("init") or data["size"])
        self.bitmap = None
        return self

    def _mft_data(self, rec):
        if rec is None:
            return None
        try:
            data = self.attrs(rec).get((0x80, ""))
        except _PARSE_ERRORS:
            return None
        if not data or not data.get("runs"):
            return None
        return data

    def record_at(self, off, why=None):
        try:
            raw = self.r.read(off, self.rec_size) if off >= 0 else b""
        except OSError as e:
            if why is not None:
                why.append("secteur illisible (%s)" % _why(e))
            return None
        b = bytearray(raw or b"")
        if len(b) < self.rec_size:
            if why is not None and b:
                why.append("enregistrement tronqué (fin du support)")
            return None
        if b[:4] != b"FILE":
            if why is not None and b[:4] == b"BAAD":
                why.append("enregistrement marqué BAAD")
            return None
        uso, usn = struct.unpack_from("<HH", b, 4)
        if uso + 2 * usn > len(b) or usn < 1 or uso < 0x28:
            if why is not None:
                why.append("tableau de correctifs (fixup) hors limites")
            return None
        sig = b[uso:uso + 2]
        for i in range(1, usn):
            end = i * self.bps - 2 if self.bps <= self.rec_size else i * 512 - 2
            if end + 2 > len(b):
                break
            if b[end:end + 2] != sig:
                if why is not None:
                    why.append("correctif (fixup) invalide : enregistrement déchiré")
                return None          # enregistrement déchiré (écriture interrompue)
            b[end:end + 2] = b[uso + 2 * i:uso + 2 * i + 2]
        return bytes(b)

    def record(self, n, why=None):
        pos = n * self.rec_size
        vcn_bytes = 0
        for lcn, cnt in self.mft_runs:
            span = cnt * self.cs
            if pos < vcn_bytes + span:
                if lcn is None:
                    return None
                if not 0 <= lcn < self.nclusters:
                    if why is not None:
                        why.append("fragment de la MFT hors du volume")
                    return None
                return self.record_at(self.off + lcn * self.cs + (pos - vcn_bytes), why)
            vcn_bytes += span
        return None

    def attrs(self, rec):
        """Attributs d'un enregistrement. Un attribut aux bornes incohérentes arrête la lecture
        (les précédents sont gardés) et `_bad` en donne la raison."""
        out = {}
        pos = struct.unpack_from("<H", rec, 0x14)[0]
        names = []
        bad = None
        while pos + 16 <= len(rec):
            t, ln = struct.unpack_from("<II", rec, pos)
            if t == 0xFFFFFFFF:
                break
            if ln < 0x18 or pos + ln > len(rec):
                bad = "attribut 0x%X de longueur invalide (%d)" % (t, ln)
                break
            nonres, nlen, noff, flags = rec[pos + 8], rec[pos + 9], struct.unpack_from("<H", rec, pos + 10)[0], \
                struct.unpack_from("<H", rec, pos + 12)[0]
            aname = ""
            if nlen:
                if noff + 2 * nlen > ln:
                    bad = "nom d'attribut hors limites"
                    pos += ln
                    continue
                aname = rec[pos + noff:pos + noff + 2 * nlen].decode("utf-16-le", "replace")
            a = {"type": t, "flags": flags, "nonres": bool(nonres)}
            if nonres:
                if ln < 0x40:
                    bad = "attribut non résident tronqué"
                    pos += ln
                    continue
                start_vcn = struct.unpack_from("<Q", rec, pos + 0x10)[0]
                roff = struct.unpack_from("<H", rec, pos + 0x20)[0]
                a.update(alloc=struct.unpack_from("<Q", rec, pos + 0x28)[0],
                         size=struct.unpack_from("<Q", rec, pos + 0x30)[0],
                         init=struct.unpack_from("<Q", rec, pos + 0x38)[0],
                         runs=decode_runlist(rec[pos:pos + ln], roff) if roff < ln else [], start_vcn=start_vcn)
            else:
                vl, vo = struct.unpack_from("<IH", rec, pos + 0x10)
                if vo + vl > ln:
                    bad = "valeur d'attribut résident hors limites"
                    pos += ln
                    continue
                a.update(value=rec[pos + vo:pos + vo + vl], size=vl)
            if t == 0x30:
                names.append(a)
            elif (t, aname) not in out:
                out[(t, aname)] = a
            pos += ln
        out["_names"] = names
        out["_bad"] = bad
        return out

    def _bitmap(self):
        if self.bitmap is None:
            self.bitmap = b""
            rec = self.record(6)
            if rec:
                try:
                    a = self.attrs(rec).get((0x80, ""))
                except _PARSE_ERRORS:
                    a = None
                if a:
                    self.bitmap = self.read_attr(a, cap=64 * 1024 * 1024)
                else:
                    self.issues.add("bitmap", "bitmap d'allocation illisible", "bitmaps d'allocation illisibles",
                                    "#6", "attribut de données absent ou abîmé")
            else:
                self.issues.add("bitmap", "bitmap d'allocation illisible", "bitmaps d'allocation illisibles",
                                "#6", "enregistrement $Bitmap illisible")
        return self.bitmap

    def allocated(self, lcn, count=1):
        """Vérifie tous les clusters du fragment couverts par le bitmap."""
        bm = self._bitmap()
        end = min(lcn + count, len(bm) * 8)
        if lcn < 0 or end <= lcn:
            return False
        first, start_bit = divmod(lcn, 8)
        last, last_bit = divmod(end - 1, 8)
        first_mask = 0xff << start_bit
        last_mask = (1 << (last_bit + 1)) - 1
        if first == last:
            return bool(bm[first] & first_mask & last_mask)
        return bool(bm[first] & first_mask or bm[last] & last_mask
                    or bm.count(b"\x00", first + 1, last) != last - first - 1)

    def runs_bytes(self, runs, size, clipped=None):
        """Fragments en octets. Un fragment hors du volume (LCN négatif ou au-delà de la fin) est
        remplacé par des zéros et signalé dans `clipped` (liste) ; la taille reste bornée par `size`."""
        out, left = [], size
        for lcn, cnt in runs:
            if left <= 0:
                break
            n = min(cnt * self.cs, left)
            if lcn is not None and (lcn < 0 or lcn + cnt > self.nclusters):
                if clipped is not None:
                    clipped.append(lcn)
                lcn = None
            out.append((None if lcn is None else self.off + lcn * self.cs, n))
            left -= n
        return out

    def read_attr(self, a, cap=None):
        if not a["nonres"]:
            return a["value"]
        size = a["size"] if cap is None else min(a["size"], cap)
        buf = bytearray()
        for off, n in self.runs_bytes(a["runs"], size):
            buf += bytes(n) if off is None else _rd_chunks(self.r, off, n, self.issues).ljust(n, b"\0")
        return bytes(buf)

    def journal(self):
        """Journal USN du volume (turbo.fs_usn), lu une fois ; None s'il est absent ou illisible."""
        if not hasattr(self, "_journal"):
            from turbo.fs_usn import Journal
            try:
                j = Journal(self)
            except (OSError, MemoryError) + _PARSE_ERRORS:
                j = None
            self._journal = j if j is not None and j.trouve else None
        return self._journal

    @staticmethod
    def _fname(a):
        v = a.get("value") or b""
        if len(v) < 0x42:
            return None
        parent = struct.unpack_from("<Q", v, 0)[0]
        nl, ns = v[0x40], v[0x41]
        name = v[0x42:0x42 + 2 * nl].decode("utf-16-le", "replace")
        return {"parent": parent & 0xFFFFFFFFFFFF, "pseq": parent >> 48, "name": name, "ns": ns,
                "size": struct.unpack_from("<Q", v, 0x30)[0]}

    def _mft_records(self):
        """Nombre d'enregistrements à parcourir, borné par la place réellement occupée par la MFT."""
        nrec = self.mft_size // self.rec_size
        span = 0
        for lcn, cnt in self.mft_runs:
            span += cnt * self.cs
        cap = min(span, self.total) // self.rec_size
        if nrec > cap:
            self.issues.add("mft_taille", "taille de MFT aberrante", "tailles de MFT aberrantes", "#0",
                            "%d enregistrements annoncés, %d possibles" % (nrec, cap))
            nrec = cap
        return nrec

    def _entry(self, n, rec, include_live):
        """Analyse un enregistrement. Renvoie None (rien à garder) ou (n, nom, entrée, info)."""
        flags = struct.unpack_from("<H", rec, 0x16)[0]
        seq = struct.unpack_from("<H", rec, 0x10)[0]
        base = struct.unpack_from("<Q", rec, 0x20)[0] & 0xFFFFFFFFFFFF
        if base:
            return None                  # enregistrement d'extension
        at = self.attrs(rec)
        if at["_bad"]:
            self.issues.add("mft_partiel", "entrée MFT partiellement lisible", "entrées MFT partiellement lisibles",
                            "#%d" % n, at["_bad"])
        fns = [f for f in (self._fname(a) for a in at["_names"]) if f]
        if not fns:
            return None
        fn = sorted(fns, key=lambda f: {1: 0, 3: 0, 0: 1, 2: 2}.get(f["ns"], 3))[0]
        in_use, is_dir = bool(flags & 1), bool(flags & 2)
        info = (fn["parent"], fn["name"], in_use, seq, is_dir, fn["pseq"])
        if is_dir or n < 16:
            return None, info
        if in_use and not include_live:
            return None, info
        si = at.get((0x10, ""))
        mtime = _nt_time(struct.unpack_from("<Q", si["value"], 8)[0]) if si and len(si.get("value", b"")) >= 16 else None
        data = at.get((0x80, ""))
        entry = {"rec": n, "deleted": not in_use, "mtime": mtime, "runs": [], "data": None, "note": ""}
        if si and len(si.get("value", b"")) >= 32:
            entry["crtime"], entry["atime"] = (_nt_time(x) for x in struct.unpack_from("<Q16xQ", si["value"], 0))
        if data is None:
            if (0x20, "") in at:
                entry.update(size=fn["size"], status="partiel",
                             note="fichier très fragmenté (liste d'attributs) : non pris en charge")
            else:
                return None, info
        elif not data["nonres"]:
            entry.update(size=len(data["value"]), data=data["value"], status="intact",
                         note="données résidentes dans la MFT")
        else:
            size = data["size"]
            if size > self.total:
                self.issues.add("taille", "taille de fichier aberrante", "tailles de fichier aberrantes", "#%d" % n,
                                "%d octets annoncés pour un volume de %d" % (size, self.total))
                size = min(size, sum(c for _l, c in data["runs"]) * self.cs, self.total)
            if data["flags"] & 0x0001:
                entry.update(size=size, status="partiel", note="fichier compressé NTFS : non pris en charge")
            elif data["flags"] & 0x4000:
                entry.update(size=size, status="partiel", note="fichier chiffré EFS : illisible sans la clé")
            else:
                clipped = []
                entry["size"] = size
                entry["runs"] = self.runs_bytes(data["runs"], size, clipped)
                if data.get("init", size) < size:
                    entry["valid"] = data["init"]
                if in_use:
                    entry["status"] = "intact"
                else:
                    reused = any(off is not None and self.allocated((off - self.off) // self.cs,
                                                                    (length + self.cs - 1) // self.cs)
                                 for off, length in entry["runs"])
                    entry["status"] = "écrasé ?" if reused else "probable"
                    if reused:
                        entry["note"] = "des clusters ont été réattribués depuis la suppression"
                if clipped:
                    self.issues.add("runs_hors", "liste de fragments hors du volume", "listes de fragments hors du volume",
                                    "#%d" % n, "fragment au cluster %d" % clipped[0])
                    entry["status"] = "partiel"
                    entry["note"] = (entry["note"] + " ; " if entry["note"] else "") + \
                        "fragments hors du volume remplacés par des zéros"
        return (n, fn, entry), info

    def walk(self, include_live=False, stop=None, limit=None):
        nrec = self._mft_records()
        if limit:
            nrec = min(nrec, limit)
        info = {}
        files = []
        empty = 0
        for n in range(nrec):
            if stop and n % 4096 == 0 and stop():
                break
            why = []
            rec = self.record(n, why)
            if rec is None:
                if why:
                    self.issues.add("mft", "entrée MFT illisible", "entrées MFT illisibles", "#%d" % n, why[0])
                empty += 1
                if empty >= 1 << 16 and n >= 1 << 16:
                    # 65 536 emplacements de suite sans enregistrement : fin réelle de la MFT dépassée
                    self.issues.add("mft_fin", "fin de MFT présumée", "fins de MFT présumées", "#%d" % n,
                                    "65 536 enregistrements vides consécutifs : parcours arrêté")
                    break
                continue
            empty = 0
            try:
                got = self._entry(n, rec, include_live)
            except _PARSE_ERRORS as e:
                self.issues.add("mft", "entrée MFT illisible", "entrées MFT illisibles", "#%d" % n,
                                "structure invalide (%s)" % e.__class__.__name__)
                continue
            if got is None:
                continue
            item, info[n] = got
            if item is not None:
                files.append(item)
        # chemins d'origine par la chaîne des parents
        cache = {5: ""}

        def path_of(n, depth=0):
            if n in cache:
                return cache[n]
            if depth > 64 or n not in info:
                return None
            parent, name, _u, _s, _d, pseq = info[n]
            if parent == n:
                return None
            pp = path_of(parent, depth + 1)
            if pp is None or (parent in info and info[parent][3] != pseq and parent != 5):
                cache[n] = None
                return None
            cache[n] = (pp + "/" if pp else "") + name
            return cache[n]

        out = []
        for n, fn, e in files:
            parent_path = path_of(fn["parent"])
            par = info.get(fn["parent"])
            if par is not None and fn["parent"] != 5 and par[2] and par[3] != fn["pseq"]:
                parent_path = None          # le dossier d'origine a été supprimé et son entrée MFT réutilisée
            if parent_path is None and fn["parent"] != n:
                # chaîne des dossiers rompue (entrée MFT réutilisée) : les noms sont peut-être dans le journal USN
                parent_path = self.journal().chemin_dossier(fn["parent"], fn["pseq"]) if self.journal() else None
                if parent_path is not None:
                    e["note"] = (e["note"] + " ; " if e["note"] else "") + "dossier d'origine retrouvé dans le journal USN"
            if parent_path is None:
                e["path"] = "_Orphelins/" + fn["name"]
                e["note"] = (e["note"] + " ; " if e["note"] else "") + "dossier d'origine inconnu"
            else:
                e["path"] = (parent_path + "/" if parent_path else "") + fn["name"]
            out.append(e)
        return out


# ═════════════════════════════════════════════════════════════════════════════
#  Aiguillage et extraction
# ═════════════════════════════════════════════════════════════════════════════

_MFT_NAME = "$MFT".encode("utf-16-le")


def find_lost_ntfs(reader, stop=None, block=4 * 1024 * 1024, limit=8, progress=None, fin=None):
    """Cherche sur tout le support les MFT de volumes NTFS dont le secteur de démarrage a disparu
    (disque reformaté, partition supprimée, table de partitions écrasée).

    Repère l'enregistrement $MFT (signature FILE, nom « $MFT », données non résidentes) ;
    la taille de cluster se déduit de sa taille allouée, le début du volume de son premier fragment.
    Renvoie [(début du volume, taille de cluster, octet de l'enregistrement $MFT, taille d'enregistrement)]."""
    size, found, pos = _size_of(reader), [], 0
    if fin:
        size = min(size, fin)                  # zone fouillée bornée : la recherche par signature couvre le reste
    probe = NtfsVolume.__new__(NtfsVolume)
    probe.r, probe.bps, probe.issues = reader, 512, Issues(MODULE)
    while pos < size and len(found) < limit:
        if stop and stop():
            break
        try:
            b = reader.read(pos, block + 4096)
        except OSError:
            pos += block
            continue
        i = b.find(b"FILE")
        while i != -1 and i < block:
            if i % 512 == 0 and _MFT_NAME in b[i:i + 1024]:
                for rec_size in (1024, 4096):
                    probe.rec_size = rec_size
                    try:
                        d = probe._mft_data(probe.record_at(pos + i))
                    except _PARSE_ERRORS:
                        d = None
                    n = sum(c for _, c in d["runs"]) if d else 0
                    if not n or d["runs"][0][0] is None or not d.get("alloc") or d["alloc"] % n:
                        continue
                    cs = d["alloc"] // n
                    start = pos + i - d["runs"][0][0] * cs
                    if cs in [512 << k for k in range(13)] and start >= 0 and start % 512 == 0 and \
                            all(x[0] != start for x in found):
                        found.append((start, cs, pos + i, rec_size))
                        break
            i = b.find(b"FILE", i + 4)
        pos += block
        if progress:
            progress(min(pos, size), size)
    return found


def open_volume(reader, offset=0, issues=None, why=None):
    """Ouvre le système de fichiers pris en charge à l'octet `offset`, sinon None.

    issues : Issues où noter les anomalies non bloquantes du volume ; why : liste qui reçoit la
    raison du refus quand une signature est présente mais la structure inutilisable."""
    b = _rd(reader, offset, 512, issues)
    from turbo import fs_apple                       # HFS, HFS+ (même en conteneur HFS), MFS
    n_why = len(why) if why is not None else 0
    vol = fs_apple.open_volume(reader, offset, issues, why)
    if vol is not None or (why is not None and len(why) > n_why):
        return vol
    try:
        if b[3:11] == b"NTFS    ":
            return NtfsVolume(reader, offset, issues)
        if b[3:11] == b"EXFAT   ":
            return ExFatVolume(reader, offset, issues)
        if b[0:4] == b"XFSB":
            from turbo.fs_xfs import XfsVolume
            return XfsVolume(reader, offset, issues)
        from turbo import fs_ext                      # import tardif : fs_ext importe ce module
        if fs_ext.probe(reader, offset):
            return fs_ext.ExtVolume(reader, offset, issues)
        if len(b) >= 512 and b[510:512] == b"\x55\xaa" and b[0] in (0xEB, 0xE9) and (
                b[82:87] == b"FAT32" or b[54:57] == b"FAT"):
            return FatVolume(reader, offset, issues)
        from turbo import fs_btrfs                      # import tardif : fs_btrfs importe ce module
        if fs_btrfs.probe(reader, offset):
            return fs_btrfs.BtrfsVolume(reader, offset, issues)
        from turbo import fs_f2fs                     # import tardif : fs_f2fs importe ce module
        if fs_f2fs.probe(reader, offset):
            return fs_f2fs.F2fsVolume(reader, offset, issues)
        from turbo import fs_jfs
        if fs_jfs.probe(reader, offset):
            return fs_jfs.JfsVolume(reader, offset, issues)
        from turbo import fs_apfs
        if fs_apfs.probe(reader, offset):
            return fs_apfs.ApfsVolume(reader, offset, issues)
    except (ValueError, struct.error, IndexError, OverflowError) as e:
        if why is not None:
            why.append(str(e) or e.__class__.__name__)
        return None
    return None


def extract(reader, entry, dest, issues=None):
    """Écrit le fichier `entry` dans `dest`. Renvoie le nombre d'octets écrits.
    Zone illisible : remplacée par des zéros (et notée dans `issues`)."""
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    issues = issues if issues is not None else Issues(MODULE)
    n = 0
    valid = entry.get("valid")
    # contenu lu une seule fois : lecture exacte si le lecteur la propose (mosaik_app.source.Source),
    # sinon par morceaux de 64 Kio comme les métadonnées
    exact = getattr(reader, "read_exact", None)
    with open(dest, "wb") as f:
        if entry.get("data") is not None:
            f.write(entry["data"])
            n = len(entry["data"])
        elif entry.get("stream") is not None:        # extents compressés (Btrfs) : morceaux décodés à la volée
            for chunk in entry["stream"](issues):
                f.write(chunk)
                n += len(chunk)
        else:
            for off, ln in entry.get("runs") or []:
                p = 0
                while p < ln:
                    k = min(4 * 1024 * 1024, ln - p)
                    chunk = bytes(k) if off is None else (
                        exact(off + p, k) if exact else _rd_chunks(reader, off + p, k, issues)).ljust(k, b"\0")
                    if valid is not None and n + k > valid:
                        keep = max(0, valid - n)
                        chunk = chunk[:keep] + bytes(k - keep)
                    f.write(chunk)
                    n += k
                    p += k
    if entry.get("mtime"):
        try:
            os.utime(dest, (entry["mtime"], entry["mtime"]))
        except (OSError, OverflowError, ValueError):
            pass
    return n


def _bound(entry, reader_size, issues):
    """Dernier garde-fou avant l'écriture : aucune donnée lue hors du support et aucun fichier
    plus grand que le support (une taille corrompue ne doit pas remplir le disque de destination)."""
    if not reader_size or entry.get("data") is not None:
        return entry
    runs, total, cut = [], 0, False
    for off, ln in entry.get("runs") or []:
        if ln <= 0:
            continue
        if off is not None and (off < 0 or off >= reader_size):
            cut = True
            continue
        if off is not None and off + ln > reader_size:
            ln, cut = reader_size - off, True
        if total + ln > reader_size:
            ln, cut = reader_size - total, True
        if ln <= 0:
            break
        runs.append((off, ln))
        total += ln
    if cut:
        issues.add("hors_support", "fichier aux données hors du support", "fichiers aux données hors du support",
                   entry.get("path", "?")[:60], "fragments tronqués à la fin du support")
        entry = dict(entry, runs=runs, status="partiel",
                     note=(entry.get("note", "") + " ; " if entry.get("note") else "") + "données hors du support ignorées")
    return entry


def recover(reader, volumes, out_dir, include_live=False, stop=None, on_file=None, log=None, logger=None, kinds=None):
    """Parcourt les volumes [(offset, étiquette)] et extrait les fichiers supprimés.
    Un volume NTFS perdu s'écrit (offset, étiquette, (taille de cluster, octet de $MFT, taille d'enregistrement)).

    log    : fonction log(texte) pour les étapes ;
    logger : objet .log(statut, module, message, **m) (DenseLogger…) : les anomalies non bloquantes
             (entrée MFT illisible, chaîne FAT cassée, volume ignoré…) y sont écrites en WARN,
             agrégées par type. Sans logger, elles passent par `log` avec le mot « Avertissement ».
    kinds  : si donné, seuls les volumes de ces types (vol.kind : « Btrfs »…) sont traités.
    Renvoie la liste des fichiers écrits : dicts {dest, path, size, status, note, volume}."""
    written = []
    size = _size_of(reader)

    def say(status, msg, **m):
        if logger is not None:
            logger.log(status, MODULE, msg, **m)
        elif log:
            log(msg if status in ("INFO", "OK") else "Avertissement : " + msg)

    for v in volumes:
        offset, label, lost = v[0], v[1], (v[2] if len(v) > 2 else None)
        if stop and stop():
            break
        issues = Issues(MODULE)
        why = []
        if lost:                              # NTFS sans secteur de démarrage (find_lost_ntfs)
            try:
                vol = NtfsVolume.from_mft(reader, offset, lost[0], lost[1], lost[2], issues=issues)
            except _PARSE_ERRORS as e:
                vol = None
                why.append(str(e))
        else:
            vol = open_volume(reader, offset, issues, why)
        if not vol:
            if why:
                say("WARN", "%s : volume ignoré (structure inutilisable)" % label, octet=offset, raison=why[0])
            issues.emit(logger, log, prefix="%s : " % label)
            continue
        if kinds is not None and vol.kind not in kinds:
            continue
        if hasattr(vol, "stop"):
            vol.stop = stop                   # parcours interruptible (Btrfs)
        if log:
            log("%s : %s à l'octet %d — lecture des répertoires…" % (label, vol.kind, offset))
        try:
            entries = vol.walk(include_live=include_live)
        except Exception as e:   # noqa: BLE001 — dernier rempart, journalisé en ERR : on passe au volume suivant
            say("ERR", "%s : lecture interrompue (%s)" % (label, e.__class__.__name__), octet=offset, raison=str(e)[:200])
            issues.emit(logger, log, prefix="%s : " % label)
            continue
        entries = [_bound(e, size, issues) for e in entries]
        entries = [e for e in entries if e.get("data") is not None or (e.get("size", 0) > 0 and (e.get("runs") or e.get("stream")))]
        from turbo import fs_apple                   # iPod : artiste/titre rendus aux fichiers F00-F49
        entries = fs_apple.retitle_ipod(reader, entries, lambda m: say("OK", m))
        disparus = vol.journal().disparus() if vol.kind == "NTFS" and hasattr(vol, "journal") and vol.journal() else []
        if disparus:
            say("INFO", "%s : journal USN — %d fichier(s) supprimé(s) dont l'entrée MFT a été réutilisée : "
                "nom et dossier connus (ex. %s), contenu à chercher par la recherche profonde"
                % (label, len(disparus), disparus[0]["chemin"]))
        if log:
            log("%s : %d fichier(s) %s avec leur nom" % (label, len(entries),
                                                        "trouvé(s)" if include_live else "supprimé(s) retrouvé(s)"))
        folder = os.path.join(out_dir, safe_component("%s_%s" % (label, vol.kind)))
        used = set()
        for e in entries:
            if stop and stop():
                break
            rel = [safe_component(p) for p in e.get("dest_path", e["path"]).split("/") if p]
            dest = os.path.join(folder, *rel) if rel else os.path.join(folder, "sans_nom")
            if dest.lower() in used or os.path.exists(dest):
                root, ext = os.path.splitext(dest)
                k = 2
                while ("%s (%d)%s" % (root, k, ext)).lower() in used or os.path.exists("%s (%d)%s" % (root, k, ext)):
                    k += 1
                dest = "%s (%d)%s" % (root, k, ext)
            used.add(dest.lower())
            try:
                n = extract(reader, e, dest, issues)
            except OSError as exc:
                issues.add("ecriture", "fichier non écrit", "fichiers non écrits", e["path"][:60], _why(exc))
                continue
            rec = {"dest": dest, "path": e["path"], "size": n, "status": e["status"], "note": e.get("note", ""),
                   "volume": label, "fs": vol.kind, "deleted": e.get("deleted", True), "mtime": e.get("mtime"),
                   "crtime": e.get("crtime"), "atime": e.get("atime")}
            written.append(rec)
            if on_file:
                on_file(rec)
        issues.emit(logger, log, prefix="%s : " % label)
    return written
