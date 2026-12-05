"""Supports Apple anciens et iPod, en lecture seule, Python pur (bibliothèque standard).

  - HFS classique (MDB 0x4244) : catalogue B-tree, fourchettes de données et de ressources,
    extensions de l'arbre de débordement ;
  - MFS (MDB 0xD2D7, disquettes de 1984) : répertoire plat, table d'allocation 12 bits ;
  - HFS+ / HFSX, y compris dans un conteneur HFS classique (« wrapper ») : catalogue, liens
    physiques (iNode), extensions de débordement ;
  - iPod : le dossier iPod_Control/Music (noms F00-F49 et fichiers à quatre lettres) est renommé
    « Artiste/Album/NN - Titre » grâce à iTunesDB, sinon aux balises ID3 (MP3) ou MP4 (M4A).

Chaque volume expose `kind` et `walk(include_live=False)`, comme les volumes de
turbo.fs_undelete, et `open_volume` s'y branche. Entrées renvoyées :
{path, size, deleted, status, runs=[(octet, longueur)], mtime, note}.
Les fichiers de ces systèmes sont toujours listés (aucun autre moteur intégré ne les lit) ; seul
MFS signale en plus les entrées supprimées (données supposées contiguës, état « probable »).
Limites : fichiers HFS+ compressés (decmpfs) et attributs étendus non lus ; HFS/HFS+ supprimés
non retrouvés ; journal HFS+ non rejoué.
"""
import re
import struct
import unicodedata

from turbo import fs_detect
from turbo.dense_logger import Issues
from turbo.fs_undelete import _rd

MODULE = "APPLE"
MAC_EPOCH = 2082844800                    # 1904-01-01 → 1970-01-01, en secondes
MAX_NODES = 4000000                       # garde-fou : nombre de nœuds B-tree parcourus
MAX_FILES = 2000000
MAX_DB = 64 * 1024 * 1024                 # iTunesDB lue au plus
MAX_TAG = 1024 * 1024                     # balises lues en tête de fichier
_ERR = (ValueError, struct.error, IndexError, OverflowError, MemoryError)


def _mtime(v):
    """Secondes depuis 1904 → epoch Unix (None si date vide ou aberrante)."""
    return v - MAC_EPOCH if v > MAC_EPOCH else None


def _macroman(raw):
    return raw.decode("mac_roman", "replace")


def _clean(name):
    """Nom lisible et sûr : « / » (Unix) devient « _ » ; safe_component fera le reste à l'écriture."""
    name = (name or "").replace("\x00", "").replace("/", "_").strip()
    return name or "sans_nom"


def _extent_runs(base, bs, extents, size, nblocks):
    """[(octet, longueur)] pour des extensions (premier bloc, nombre) ; coupe à `size`.
    Renvoie (runs, octets couverts, anomalie|None). Une extension hors du volume arrête la lecture."""
    runs, got, bad = [], 0, None
    for start, count in extents:
        if count <= 0:
            continue
        if got >= size:
            break
        if start + count > nblocks:
            bad = "extension hors du volume (bloc %d)" % start
            break
        ln = min(count * bs, size - got)
        if runs and runs[-1][0] + runs[-1][1] == base + start * bs:
            runs[-1] = (runs[-1][0], runs[-1][1] + ln)
        else:
            runs.append((base + start * bs, ln))
        got += ln
    return runs, got, bad


class _Runs:
    """Lecteur d'un fichier décrit par des fragments [(octet, longueur)] sur le support."""

    def __init__(self, reader, runs, size):
        self.reader, self.runs, self.size = reader, runs, size

    def read(self, off, n):
        if off < 0 or n <= 0 or off >= self.size:
            return b""
        n = min(n, self.size - off)
        out, pos = bytearray(), 0
        for o, ln in self.runs:
            if pos + ln > off and len(out) < n:
                s = max(0, off + len(out) - pos)
                k = min(ln - s, n - len(out))
                b = _rd(self.reader, o + s, k)
                out += b
                if len(b) < k:
                    break
            pos += ln
            if len(out) >= n:
                break
        return bytes(out)


# ═════════════════════════════════════════════════════════════════════════════
#  Arbre B (catalogue et débordement, HFS comme HFS+)
# ═════════════════════════════════════════════════════════════════════════════

class _Tree:
    """Arbre B d'un fichier-fourchette. `fork` : objet read(off, n). Lit les feuilles dans l'ordre."""

    def __init__(self, fork, issues, name):
        self.fork, self.issues, self.name = fork, issues, name
        h = fork.read(0, 512)
        if len(h) < 14 + 46 or h[8] != 1:
            raise ValueError("arbre %s : nœud d'en-tête illisible" % name)
        (self.depth, self.root, self.nrecs, self.first, self.last, self.nsize, _kl,
         self.total) = struct.unpack_from(">HIIIIHHI", h, 14)
        if self.nsize < 512 or self.nsize > 65536 or self.nsize & (self.nsize - 1):
            raise ValueError("arbre %s : taille de nœud invalide (%d)" % (name, self.nsize))

    def leaves(self):
        """Itère sur les enregistrements des feuilles (octets bruts)."""
        n, seen = self.first, set()
        while n and n not in seen and len(seen) < MAX_NODES and (not self.total or n < self.total):
            seen.add(n)
            node = self.fork.read(n * self.nsize, self.nsize)
            if len(node) < self.nsize:
                self.issues.add("noeud", "nœud d'arbre illisible", "nœuds d'arbre illisibles",
                                "%s #%d" % (self.name, n), "nœud tronqué ou hors du fichier")
                break
            kind, nrec = struct.unpack_from(">b", node, 8)[0], struct.unpack_from(">H", node, 10)[0]
            if kind != -1:
                self.issues.add("noeud", "nœud d'arbre illisible", "nœuds d'arbre illisibles",
                                "%s #%d" % (self.name, n), "ce n'est pas une feuille")
                break
            table = self.nsize - 2 * (nrec + 1)
            if nrec * 6 > self.nsize or table < 14:
                self.issues.add("noeud", "nœud d'arbre illisible", "nœuds d'arbre illisibles",
                                "%s #%d" % (self.name, n), "nombre d'enregistrements aberrant")
                break
            offs = struct.unpack_from(">%dH" % (nrec + 1), node, table)[::-1]
            for i in range(nrec):
                a, b = offs[i], offs[i + 1]
                if 14 <= a < b <= table:
                    yield node[a:b]
            n = struct.unpack_from(">I", node, 0)[0]


class _Fork:
    """Fourchette lue à travers ses extensions [(bloc, nombre)] (blocs d'allocation)."""

    def __init__(self, reader, base, bs, extents, size, nblocks):
        self.reader, self.size = reader, size
        self.runs, _got, _bad = _extent_runs(base, bs, extents, size, nblocks)
        self._io = _Runs(reader, self.runs, size)

    def read(self, off, n):
        return self._io.read(off, n)


# ═════════════════════════════════════════════════════════════════════════════
#  HFS classique
# ═════════════════════════════════════════════════════════════════════════════

def _hfs_ext(b, o):
    return [struct.unpack_from(">HH", b, o + 4 * i) for i in range(3)]


class HfsVolume:
    kind = "HFS"

    def __init__(self, reader, offset=0, issues=None):
        self.reader, self.offset = reader, offset
        self.issues = issues if issues is not None else Issues(MODULE)
        m = _rd(reader, offset + 1024, 162, self.issues)
        if len(m) < 162 or struct.unpack_from(">H", m, 0)[0] != 0x4244:
            raise ValueError("volume HFS : bloc maître (MDB) absent")
        self.nblocks, self.bs, self.first_sector = (struct.unpack_from(">H", m, 18)[0],
                                                    struct.unpack_from(">I", m, 20)[0],
                                                    struct.unpack_from(">H", m, 28)[0])
        if not self.nblocks or self.bs < 512 or self.bs % 512 or self.bs > (1 << 24):
            raise ValueError("volume HFS : taille de bloc d'allocation invalide (%d)" % self.bs)
        self.label = _macroman(m[37:37 + min(m[36], 27)])
        self.created = _mtime(struct.unpack_from(">I", m, 2)[0])
        self.base = offset + self.first_sector * 512
        self.embed = None
        if m[124:126] == b"H+" or m[124:126] == b"HX":                   # HFS+ dans un conteneur HFS
            start, count = struct.unpack_from(">HH", m, 126)
            if count:
                self.embed = self.base + start * self.bs
        self.xt = (struct.unpack_from(">I", m, 130)[0], _hfs_ext(m, 134))
        self.ct = (struct.unpack_from(">I", m, 146)[0], _hfs_ext(m, 150))
        self._over = None
        if self.embed is None:
            self.catalog = _Tree(self._fork(4, 0, *self.ct), self.issues, "catalogue")

    def _fork(self, fid, fork, size, ext3):
        return _Fork(self.reader, self.base, self.bs, self._exts(fid, fork, size, ext3), size, self.nblocks)

    def _overflow(self):
        """Extensions de débordement : {(fichier, fourchette): {premier bloc: [extensions]}}."""
        if self._over is None:
            self._over = {}
            try:
                tree = _Tree(_Fork(self.reader, self.base, self.bs, self.xt[1], self.xt[0], self.nblocks),
                             self.issues, "extensions")
                for rec in tree.leaves():
                    if len(rec) >= 8 + 12 and rec[0] == 7:
                        fork, fid, sb = rec[1], struct.unpack_from(">I", rec, 2)[0], struct.unpack_from(">H", rec, 6)[0]
                        self._over.setdefault((fid, fork), {})[sb] = _hfs_ext(rec, 8)
            except _ERR as e:
                self.issues.add("debordement", "arbre des extensions illisible", "arbres des extensions illisibles",
                                "volume", str(e)[:80])
        return self._over

    def _exts(self, fid, fork, size, ext3):
        """Extensions d'une fourchette : les 3 du catalogue puis celles de l'arbre de débordement."""
        exts = list(ext3)
        covered = sum(c for _s, c in exts)
        need = (size + self.bs - 1) // self.bs
        guard = 0
        while covered < need and guard < 4096:
            guard += 1
            nxt = self._overflow().get((fid, fork), {}).get(covered)
            if not nxt:
                break
            exts += nxt
            covered += sum(c for _s, c in nxt)
        return exts

    def _runs(self, fid, fork, size, ext3):
        """Fragments d'une fourchette. Renvoie (runs, anomalie)."""
        runs, got, bad = _extent_runs(self.base, self.bs, self._exts(fid, fork, size, ext3), size, self.nblocks)
        if got < size and not bad:
            bad = "données incomplètes (extensions manquantes)"
        return runs, bad

    def walk(self, include_live=False):
        dirs, files = {2: (1, "")}, []
        for rec in self.catalog.leaves():
            if len(files) + len(dirs) > MAX_FILES:
                self.issues.add("limite", "catalogue trop grand : lecture arrêtée", "catalogues trop grands", "HFS", "")
                break
            try:
                kl = rec[0]
                if kl < 6 or len(rec) < 2 + kl:
                    continue
                par, nl = struct.unpack_from(">IB", rec, 2)[0], rec[6]
                name = _clean(_macroman(rec[7:7 + nl]))
                d = (1 + kl + 1) & ~1
                t = rec[d] if len(rec) > d else 0
                if t == 1 and len(rec) >= d + 70:
                    dirs[struct.unpack_from(">I", rec, d + 6)[0]] = (par, name)
                elif t == 2 and len(rec) >= d + 98:
                    files.append((par, name, rec[d:d + 98]))
            except _ERR:
                self.issues.add("enreg", "enregistrement de catalogue illisible", "enregistrements de catalogue illisibles",
                                "HFS", "")
        res = []
        for par, name, r in files:
            base = _dir_path(dirs, par, self.issues)
            fid = struct.unpack_from(">I", r, 20)[0]
            mt = _mtime(struct.unpack_from(">I", r, 48)[0])
            ftype = r[4:8].decode("latin-1", "replace")
            creator = r[8:12].decode("latin-1", "replace")
            for fork, off_len, off_ext, suffix in ((0, 26, 74, ""), (0xFF, 36, 86, ".rsrc")):
                size = struct.unpack_from(">I", r, off_len)[0]
                if not size:
                    continue
                runs, bad = self._runs(fid, fork, size, _hfs_ext(r, off_ext))
                if not runs:
                    continue
                note = "type %s / créateur %s" % (ftype, creator)
                res.append({"path": (base + "/" if base else "") + name + suffix, "size": size, "deleted": False,
                            "status": "partiel" if bad else "intact", "runs": runs, "mtime": mt,
                            "note": note + (" ; fourchette de ressources" if suffix else "") + (" ; " + bad if bad else "")})
        return res


def _dir_path(dirs, par, issues):
    """Chemin d'un dossier (ID) depuis la racine ; dossier perdu ou boucle : préfixe « _dossier_ID »."""
    parts, seen = [], set()
    while par != 2:
        if par in seen or par not in dirs or len(parts) > 256:
            issues.add("orphelin", "fichier dans un dossier introuvable", "fichiers dans un dossier introuvable",
                       "dossier %d" % par, "dossier absent du catalogue ou en boucle")
            parts.append("_dossier_%d" % par)
            break
        seen.add(par)
        p, nm = dirs[par]
        parts.append(nm)
        par = p
    return "/".join(reversed(parts))


# ═════════════════════════════════════════════════════════════════════════════
#  MFS (disquettes Macintosh de 1984)
# ═════════════════════════════════════════════════════════════════════════════

class MfsVolume:
    kind = "MFS"

    def __init__(self, reader, offset=0, issues=None):
        self.reader, self.offset = reader, offset
        self.issues = issues if issues is not None else Issues(MODULE)
        m = _rd(reader, offset + 1024, 64, self.issues)
        if len(m) < 64 or struct.unpack_from(">H", m, 0)[0] != 0xD2D7:
            raise ValueError("volume MFS : bloc maître (MDB) absent")
        (self.dir_start, self.dir_len, self.nblocks, self.bs, self.first_sector) = (
            struct.unpack_from(">H", m, 14)[0], struct.unpack_from(">H", m, 16)[0],
            struct.unpack_from(">H", m, 18)[0], struct.unpack_from(">I", m, 20)[0],
            struct.unpack_from(">H", m, 28)[0])
        if not self.nblocks or self.bs < 512 or self.bs % 512 or self.bs > (1 << 20) or not 0 < self.dir_len <= 64:
            raise ValueError("volume MFS : paramètres d'allocation invalides")
        self.label = _macroman(m[37:37 + min(m[36], 27)])
        n = (self.nblocks * 12 + 7) // 8
        self.amap = _rd(reader, offset + 1024 + 64, n, self.issues)
        self.base = offset + self.first_sector * 512

    def _next(self, k):
        """Entrée 12 bits de la table d'allocation pour le bloc k (≥ 2)."""
        i = (k - 2) * 3
        o = i // 2
        if o + 1 >= len(self.amap):
            return None
        return ((self.amap[o] << 4) | (self.amap[o + 1] >> 4)) if i % 2 == 0 else (
            ((self.amap[o] & 0x0F) << 8) | self.amap[o + 1])

    def _chain(self, first, size, contiguous=False):
        need = (size + self.bs - 1) // self.bs
        blocks, k, seen = [], first, set()
        while len(blocks) < need and 2 <= k < self.nblocks + 2 and k not in seen:
            seen.add(k)
            blocks.append(k)
            k = k + 1 if contiguous else self._next(k)
            if k is None or (not contiguous and k < 2):
                break
        runs, left = [], size
        for b in blocks:
            o = self.base + (b - 2) * self.bs
            ln = min(self.bs, left)
            if runs and runs[-1][0] + runs[-1][1] == o:
                runs[-1] = (runs[-1][0], runs[-1][1] + ln)
            else:
                runs.append((o, ln))
            left -= ln
        return runs, size - left

    def walk(self, include_live=False):
        res = []
        for s in range(self.dir_len):
            sec = _rd(self.reader, self.offset + (self.dir_start + s) * 512, 512, self.issues)
            pos = 0
            while pos + 53 <= len(sec):
                nl = sec[pos + 52]
                if nl == 0 or pos + 53 + nl > len(sec):
                    break
                e = sec[pos:pos + 53 + nl]
                pos += (53 + nl + 1) & ~1
                used = bool(e[0] & 0x80)
                name = _clean(_macroman(e[53:53 + nl]))
                ftype, creator = e[4:8].decode("latin-1", "replace"), e[8:12].decode("latin-1", "replace")
                mt = _mtime(struct.unpack_from(">I", e, 48)[0])
                for fork, o_st, o_len, suffix in ((0, 24, 26, ""), (1, 34, 36, ".rsrc")):
                    first, size = struct.unpack_from(">H", e, o_st)[0], struct.unpack_from(">I", e, o_len)[0]
                    if not size or not first:
                        continue
                    runs, got = self._chain(first, size, contiguous=not used)
                    if not runs:
                        continue
                    note = "type %s / créateur %s" % (ftype, creator)
                    if not used:
                        note += " ; entrée supprimée : blocs supposés contigus"
                    res.append({"path": name + suffix, "size": size, "deleted": not used,
                                "status": ("probable" if not used else "partiel" if got < size else "intact"),
                                "runs": runs, "mtime": mt,
                                "note": note + (" ; fourchette de ressources" if suffix else "")})
        return res


# ═════════════════════════════════════════════════════════════════════════════
#  HFS+ / HFSX
# ═════════════════════════════════════════════════════════════════════════════

def _hp_fork(b, o):
    """Fourchette HFS+ : (taille logique, total de blocs, [(bloc, nombre) × 8])."""
    size, _clump, total = struct.unpack_from(">QII", b, o)
    return size, total, [struct.unpack_from(">II", b, o + 16 + 8 * i) for i in range(8)]


class HfsPlusVolume:
    kind = "HFS+"

    def __init__(self, reader, offset=0, issues=None):
        self.reader, self.offset = reader, offset
        self.issues = issues if issues is not None else Issues(MODULE)
        v = _rd(reader, offset + 1024, 512, self.issues)
        if len(v) < 512 or v[0:2] not in (b"H+", b"HX"):
            raise ValueError("volume HFS+ : en-tête de volume absent")
        if v[0:2] == b"HX":
            self.kind = "HFSX"
        self.bs, self.nblocks = struct.unpack_from(">II", v, 40)
        if self.bs < 512 or self.bs & (self.bs - 1) or self.bs > (1 << 27) or not self.nblocks:
            raise ValueError("volume HFS+ : taille de bloc invalide (%d)" % self.bs)
        self.base = offset
        self.journaled = bool(struct.unpack_from(">I", v, 4)[0] & 0x2000)
        self.xt = _hp_fork(v, 192)
        self.ct = _hp_fork(v, 272)
        self._over = None
        self.catalog = _Tree(self._fork(4, 0, self.ct), self.issues, "catalogue")

    def _overflow(self):
        if self._over is None:
            self._over = {}
            try:
                size, _t, exts = self.xt
                tree = _Tree(_Fork(self.reader, self.base, self.bs, exts, size, self.nblocks), self.issues, "extensions")
                for rec in tree.leaves():
                    if len(rec) >= 12 + 64 and struct.unpack_from(">H", rec, 0)[0] == 10:
                        fork, fid, sb = rec[2], struct.unpack_from(">I", rec, 4)[0], struct.unpack_from(">I", rec, 8)[0]
                        self._over.setdefault((fid, fork), {})[sb] = [
                            struct.unpack_from(">II", rec, 12 + 8 * i) for i in range(8)]
            except _ERR as e:
                self.issues.add("debordement", "arbre des extensions illisible", "arbres des extensions illisibles",
                                "volume", str(e)[:80])
        return self._over

    def _extents(self, fid, fork, size, exts):
        exts = list(exts)
        covered = sum(c for _s, c in exts)
        need = (size + self.bs - 1) // self.bs
        guard = 0
        while covered < need and guard < 4096:
            guard += 1
            nxt = self._overflow().get((fid, fork), {}).get(covered)
            if not nxt:
                break
            exts += nxt
            covered += sum(c for _s, c in nxt)
        return exts

    def _fork(self, fid, fork, spec):
        size, _t, exts = spec
        return _Fork(self.reader, self.base, self.bs, self._extents(fid, fork, size, exts), size, self.nblocks)

    def _name(self, rec):
        nl = struct.unpack_from(">H", rec, 6)[0]
        raw = rec[8:8 + 2 * nl]
        return _clean(unicodedata.normalize("NFC", raw.decode("utf-16-be", "replace")))

    def walk(self, include_live=False):
        dirs, files, private = {2: (1, "")}, [], None
        for rec in self.catalog.leaves():
            if len(files) + len(dirs) > MAX_FILES:
                self.issues.add("limite", "catalogue trop grand : lecture arrêtée", "catalogues trop grands", "HFS+", "")
                break
            try:
                kl = struct.unpack_from(">H", rec, 0)[0]
                if kl < 6 or len(rec) < 2 + kl + 2:
                    continue
                par = struct.unpack_from(">I", rec, 2)[0]
                d = (2 + kl + 1) & ~1
                t = struct.unpack_from(">H", rec, d)[0]
                if t == 1 and len(rec) >= d + 88:
                    fid = struct.unpack_from(">I", rec, d + 8)[0]
                    nm = self._name(rec)
                    dirs[fid] = (par, nm)
                    if nm.startswith("HFS+ Private Data") and par == 2:
                        private = fid
                elif t == 2 and len(rec) >= d + 248:
                    files.append((par, self._name(rec), rec[d:d + 248]))
            except _ERR:
                self.issues.add("enreg", "enregistrement de catalogue illisible", "enregistrements de catalogue illisibles",
                                "HFS+", "")
        inodes = {}
        if private is not None:
            for par, name, r in files:
                if par == private and name.startswith("iNode"):
                    inodes[name[5:]] = r
        res = []
        for par, name, r in files:
            if par == private:
                continue
            link = None
            if r[48:52] == b"hlnk" and r[52:56] == b"hfs+":          # lien physique : données dans l'iNode
                link = inodes.get(str(struct.unpack_from(">I", r, 44)[0]))
                if link is None:
                    self.issues.add("lien", "lien physique sans iNode", "liens physiques sans iNode", name[:60], "")
                    continue
            src = link or r
            fid = struct.unpack_from(">I", src, 8)[0]
            base = _dir_path(dirs, par, self.issues)
            mt = _mtime(struct.unpack_from(">I", r, 16)[0])
            ftype, creator = src[48:52].decode("latin-1", "replace"), src[52:56].decode("latin-1", "replace")
            compressed = bool(src[41] & 0x20)                            # UF_COMPRESSED : contenu dans decmpfs
            for fork, o, suffix in ((0, 88, ""), (0xFF, 168, ".rsrc")):
                size, _t, exts = _hp_fork(src, o)
                if not size:
                    if compressed and not suffix:
                        self.issues.add("compresse", "fichier HFS+ compressé non lu", "fichiers HFS+ compressés non lus",
                                        name[:60], "contenu dans l'attribut decmpfs")
                    continue
                exts = self._extents(fid, fork, size, exts)
                runs, got, bad = _extent_runs(self.base, self.bs, exts, size, self.nblocks)
                if not runs:
                    continue
                if got < size and not bad:
                    bad = "données incomplètes (extensions manquantes)"
                note = "type %s / créateur %s" % (ftype, creator) if ftype.strip("\0") else ""
                if suffix:
                    note += (" ; " if note else "") + "fourchette de ressources"
                if bad:
                    note += (" ; " if note else "") + bad
                res.append({"path": (base + "/" if base else "") + name + suffix, "size": size, "deleted": False,
                            "status": "partiel" if bad else "intact", "runs": runs, "mtime": mt, "note": note})
        return res


# ═════════════════════════════════════════════════════════════════════════════
#  Branchement dans turbo.fs_undelete.open_volume
# ═════════════════════════════════════════════════════════════════════════════

def probe(reader, offset=0):
    """'hfs', 'mfs', 'hfs+', 'hfsx' ou None, d'après le bloc maître à offset+1024."""
    b = _rd(reader, offset + 1024, 512)
    if len(b) < 160:
        return None
    sig = b[0:2]
    if sig == b"BD":
        return "hfs"
    if sig == b"\xd2\xd7":
        return "mfs"
    if sig == b"H+":
        return "hfs+"
    if sig == b"HX":
        return "hfsx"
    return None


def open_volume(reader, offset=0, issues=None, why=None):
    """HFS, MFS, HFS+ ou HFS+ en conteneur HFS à l'octet `offset`, sinon None (why : raison du refus)."""
    kind = probe(reader, offset)
    if not kind:
        return None
    try:
        if kind == "mfs":
            return MfsVolume(reader, offset, issues)
        if kind == "hfs":
            v = HfsVolume(reader, offset, issues)
            return HfsPlusVolume(reader, v.embed, issues) if v.embed is not None else v
        return HfsPlusVolume(reader, offset, issues)
    except _ERR as e:
        if why is not None:
            why.append(str(e) or e.__class__.__name__)
        return None


# ═════════════════════════════════════════════════════════════════════════════
#  iPod : iTunesDB et balises
# ═════════════════════════════════════════════════════════════════════════════

_IPOD_FILE = re.compile(r"(?:^|/)ipod_control/music/f\d\d/[^/]+$", re.I)
_IPOD_DB = re.compile(r"(?:^|/)ipod_control/itunes/itunesdb$", re.I)
_MHOD = {1: "title", 2: "location", 3: "album", 4: "artist", 5: "genre"}


def _text(raw):
    """Texte d'un champ iTunesDB : UTF-16 LE (octets nuls un sur deux) ou UTF-8."""
    if raw.count(b"\0") * 4 >= len(raw) > 1:
        return raw.decode("utf-16-le", "replace").strip("\0 ")
    return raw.decode("utf-8", "replace").strip("\0 ")


def _ipod_key(location):
    parts = [p for p in re.split(r"[:/\\]", location) if p]
    return "/".join(parts[-2:]).lower() if len(parts) >= 2 else ""


def parse_itunesdb(data):
    """iTunesDB → {« f07/abcd.mp3 » : {title, artist, album, genre, track, year}}. Tolérant aux bases tronquées."""
    out = {}
    if data[0:4] != b"mhbd" or len(data) < 24:
        return out
    try:
        pos = struct.unpack_from("<I", data, 4)[0]
        while pos + 16 <= len(data) and data[pos:pos + 4] == b"mhsd":
            hl, tl, typ = struct.unpack_from("<III", data, pos + 4)
            if tl < hl or hl < 16:
                break
            if typ == 1 and data[pos + hl:pos + hl + 4] == b"mhlt":
                p = pos + hl + struct.unpack_from("<I", data, pos + hl + 4)[0]
                end = min(len(data), pos + tl)
                while p + 24 <= end and data[p:p + 4] == b"mhit" and len(out) < 500000:
                    mh, mt, nmhod = struct.unpack_from("<III", data, p + 4)
                    if mt < mh or mh < 24:
                        break
                    info = {}
                    if mh >= 0x38:
                        info["track"] = struct.unpack_from("<I", data, p + 0x2C)[0]
                        info["year"] = struct.unpack_from("<I", data, p + 0x34)[0]
                    q = p + mh
                    for _ in range(min(nmhod, 64)):
                        if q + 40 > p + mt or data[q:q + 4] != b"mhod":
                            break
                        ml, mtyp = struct.unpack_from("<II", data, q + 8)
                        if ml < 40:
                            break
                        if mtyp in _MHOD:
                            ln = struct.unpack_from("<I", data, q + 28)[0]
                            if 0 < ln <= ml - 40:
                                info[_MHOD[mtyp]] = _text(data[q + 40:q + 40 + ln])
                        q += ml
                    key = _ipod_key(info.pop("location", ""))
                    if key:
                        out[key] = info
                    p += mt
            pos += tl
    except _ERR:
        pass
    return out


def _syncsafe(b):
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _id3_text(b):
    if not b:
        return ""
    enc, raw = b[0], b[1:]
    codec = {0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}.get(enc, "latin-1")
    try:
        s = raw.decode(codec, "replace")
    except (UnicodeError, LookupError):
        s = raw.decode("latin-1", "replace")
    return s.split("\0")[0].strip()


def _id3v2(head):
    if head[0:3] != b"ID3" or len(head) < 10 or head[3] not in (2, 3, 4):
        return {}
    ver, flags = head[3], head[5]
    body = head[10:10 + _syncsafe(head[6:10])]
    if flags & 0x80:
        body = body.replace(b"\xff\x00", b"\xff")
    pos = 0
    if flags & 0x40 and len(body) >= 4:                                     # en-tête étendu
        pos = (_syncsafe(body[0:4]) if ver == 4 else struct.unpack_from(">I", body, 0)[0] + 4)
    names = {"TIT2": "title", "TPE1": "artist", "TALB": "album", "TRCK": "track", "TYER": "year", "TDRC": "year",
             "TCON": "genre", "TT2": "title", "TP1": "artist", "TAL": "album", "TRK": "track", "TYE": "year",
             "TCO": "genre"}
    out = {}
    hl = 6 if ver == 2 else 10
    while pos + hl <= len(body) and body[pos] != 0:
        fid = body[pos:pos + (3 if ver == 2 else 4)].decode("latin-1")
        if ver == 2:
            size = int.from_bytes(body[pos + 3:pos + 6], "big")
        elif ver == 4:
            size = _syncsafe(body[pos + 4:pos + 8])
        else:
            size = struct.unpack_from(">I", body, pos + 4)[0]
        if size <= 0 or pos + hl + size > len(body):
            break
        if fid in names:
            out.setdefault(names[fid], _id3_text(body[pos + hl:pos + hl + size]))
        pos += hl + size
    return out


def _mp4_items(moov):
    """Balises iTunes d'un atome moov (moov/udta/meta/ilst)."""
    def atoms(b):
        p = 0
        while p + 8 <= len(b):
            sz, nm = struct.unpack_from(">I4s", b, p)
            if sz == 1 and p + 16 <= len(b):
                sz = struct.unpack_from(">Q", b, p + 8)[0]
            if sz < 8 or p + sz > len(b):
                break
            yield nm, b[p + 8:p + sz]
            p += sz

    node = moov
    for name, skip in ((b"udta", 0), (b"meta", 4), (b"ilst", 0)):
        nxt = next((body[skip:] for nm, body in atoms(node) if nm == name), None)
        if nxt is None:
            return {}
        node = nxt
    keys = {b"\xa9nam": "title", b"\xa9ART": "artist", b"\xa9alb": "album", b"\xa9day": "year", b"\xa9gen": "genre",
            b"trkn": "track"}
    out = {}
    for nm, body in atoms(node):
        if nm in keys:
            for n2, d in atoms(body):
                if n2 == b"data" and len(d) >= 8:
                    payload = d[8:]
                    if nm == b"trkn" and len(payload) >= 6:
                        out["track"] = str(struct.unpack_from(">H", payload, 2)[0])
                    elif nm != b"trkn":
                        out[keys[nm]] = payload.decode("utf-8", "replace").strip("\0 ")
    return out


def read_tags(rd, size):
    """Balises d'un fichier audio : `rd(off, n)` lit des octets. ID3v2, ID3v1 (MP3) ou iTunes (M4A)."""
    try:
        head = rd(0, 10)
        if head[0:3] == b"ID3":
            tag = _id3v2(rd(0, min(MAX_TAG, 10 + _syncsafe(head[6:10]))))
            if tag.get("title"):
                return tag
        if head[4:8] == b"ftyp" or rd(4, 4) == b"ftyp":
            pos = 0
            while pos + 8 <= size and pos < size:
                h = rd(pos, 16)
                if len(h) < 8:
                    break
                sz, nm = struct.unpack_from(">I4s", h, 0)
                hdr = 8
                if sz == 1 and len(h) >= 16:
                    sz, hdr = struct.unpack_from(">Q", h, 8)[0], 16
                if sz < hdr:
                    break
                if nm == b"moov" and sz <= 16 * 1024 * 1024:
                    return _mp4_items(rd(pos + hdr, sz - hdr))
                pos += sz
            return {}
        if size >= 128:
            t = rd(size - 128, 128)
            if t[0:3] == b"TAG":
                def f(a, b):
                    return t[a:b].split(b"\0")[0].decode("latin-1").strip()
                out = {"title": f(3, 33), "artist": f(33, 63), "album": f(63, 93), "year": f(93, 97)}
                if t[125] == 0 and t[126]:
                    out["track"] = str(t[126])
                return out
    except _ERR:
        pass
    return {}


def _num(v):
    m = re.match(r"\d+", str(v or ""))
    return int(m.group()) if m else 0


def ipod_path(meta, orig_name):
    """Nouveau chemin « Musique iPod/Artiste/Album/NN - Titre.ext » d'après les balises, ou None."""
    title = (meta.get("title") or "").strip()
    if not title:
        return None
    ext = ""
    if "." in orig_name:
        ext = orig_name[orig_name.rfind("."):].lower()
        if not re.match(r"^\.[a-z0-9]{1,5}$", ext):
            ext = ""
    artist = (meta.get("artist") or "").strip() or "Artiste inconnu"
    album = (meta.get("album") or "").strip() or "Sans album"
    tr = _num(meta.get("track"))
    stem = ("%02d - " % tr if 0 < tr < 1000 else "") + title
    parts = [_clean(artist)[:80], _clean(album)[:80], _clean(stem)[:120] + ext]
    return "Musique iPod/" + "/".join(parts)


def retitle_ipod(reader, entries, say=None):
    """Donne artiste/titre aux fichiers de iPod_Control/Music (F00-F49…) : ajoute `dest_path` aux entrées.

    Source des titres : iTunesDB si présente, sinon balises ID3 / MP4 du fichier. Les entrées
    ne sont pas modifiées en place (`path`, le chemin d'origine, reste intact). Renvoie la nouvelle liste."""
    music = [e for e in entries if _IPOD_FILE.search(e["path"]) and e.get("runs")]
    if not music:
        return entries
    db = {}
    for e in entries:
        if _IPOD_DB.search(e["path"]) and e.get("runs") and 0 < e["size"] <= MAX_DB:
            db = parse_itunesdb(_Runs(reader, e["runs"], e["size"]).read(0, e["size"]))
            break
    by_db = by_tag = 0
    out = []
    for e in entries:
        if e not in music:
            out.append(e)
            continue
        name = e["path"].rsplit("/", 1)[-1]
        key = "/".join(e["path"].split("/")[-2:]).lower()
        meta, src = db.get(key), "iTunesDB"
        if not meta or not meta.get("title"):
            meta, src = read_tags(_Runs(reader, e["runs"], e["size"]).read, e["size"]), "balises du fichier"
        new = ipod_path(meta, name)
        if not new:
            out.append(e)
            continue
        by_db += src == "iTunesDB"
        by_tag += src != "iTunesDB"
        note = (e.get("note", "") + " ; " if e.get("note") else "") + "titre retrouvé via " + src
        out.append(dict(e, dest_path=new, note=note))
    if say and (by_db or by_tag):
        say("iPod : %d titre(s) retrouvé(s) via iTunesDB, %d via les balises" % (by_db, by_tag))
    return out


# ═════════════════════════════════════════════════════════════════════════════
#  Lecteurs enregistrés dans turbo.fs_detect (clés « hfs », « hfsplus », « mfs »)
# ═════════════════════════════════════════════════════════════════════════════

class VolumeApple:
    """Interface fs_detect : lister(chemin), lire(chemin, offset, n), fermer(), infos."""

    def __init__(self, reader, vol):
        self.reader, self.vol = reader, vol
        self.fichiers, self.dossiers = {}, {"": set()}
        for e in vol.walk():
            parts = [p for p in e["path"].split("/") if p]
            if not parts:
                continue
            for i in range(len(parts)):
                parent, nom = "/".join(parts[:i]), parts[i]
                self.dossiers.setdefault(parent, set()).add(nom)
                if i < len(parts) - 1:
                    self.dossiers.setdefault("/".join(parts[:i + 1]), set())
            self.fichiers["/".join(parts)] = e
        self.infos = {"systeme": vol.kind, "etiquette": getattr(vol, "label", ""), "fichiers": len(self.fichiers),
                      "avertissements": [m for m, _d in vol.issues.lines()] if hasattr(vol.issues, "lines") else []}

    @staticmethod
    def _cle(chemin):
        return "/".join(p for p in (chemin or "/").replace("\\", "/").split("/") if p)

    def lister(self, chemin="/"):
        c = self._cle(chemin)
        if c in self.fichiers:
            raise NotADirectoryError(chemin)
        if c not in self.dossiers:
            raise FileNotFoundError(chemin)
        out = []
        for nom in sorted(self.dossiers[c]):
            k = (c + "/" + nom) if c else nom
            e = self.fichiers.get(k)
            if e is not None and k not in self.dossiers:
                out.append({"nom": nom, "dir": False, "taille": e["size"], "mtime": e.get("mtime")})
            else:
                out.append({"nom": nom, "dir": True, "taille": 0, "mtime": None})
        return out

    def lire(self, chemin, offset=0, n=None):
        c = self._cle(chemin)
        if c in self.dossiers and c not in self.fichiers:
            raise IsADirectoryError(chemin)
        e = self.fichiers.get(c)
        if e is None:
            raise FileNotFoundError(chemin)
        offset = max(0, int(offset or 0))
        n = e["size"] - offset if n is None else max(0, min(int(n), e["size"] - offset))
        return _Runs(self.reader, e["runs"], e["size"]).read(offset, n) if n > 0 else b""

    def fermer(self):
        self.fichiers, self.dossiers = {}, {"": set()}


def _ouvrir(reader, offset=0, taille=None):
    why = []
    vol = open_volume(reader, offset or 0, None, why)
    if vol is None:
        raise fs_detect.LectureImpossible("Volume Apple illisible : %s" % (why[0] if why else "signature absente"))
    try:
        return VolumeApple(reader, vol)
    except _ERR as e:
        raise fs_detect.LectureImpossible("Volume Apple endommagé : %s" % (str(e) or e.__class__.__name__))


for _cle in ("hfs", "hfsplus", "mfs"):
    fs_detect.enregistrer(_cle, _ouvrir)
