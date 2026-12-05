"""Lecteur Btrfs en lecture seule (Python pur), sans outil externe.

Fonctionne sous Windows comme sous Linux. Ne lit que ce qu'il faut, n'écrit jamais sur la source.
  - superbloc (magic « _BHRfS_M », copies de secours à 64 Mio et 256 Gio, somme CRC32C) ;
  - table des « chunks » (adresses logiques -> physiques) : tableau système du superbloc puis chunk tree ;
    profils SINGLE, DUP et RAID1 (une copie lisible suffit) ; RAID0/5/6/10 signalés, non lus ;
  - arbres : arbre des racines, arbres de fichiers (FS_TREE, sous-volumes, instantanés), arbre des extents ;
  - fichiers : nom, dossier, dates (modification, accès, changement, création), extents en ligne (inline),
    réguliers, préalloués, trous ; extents compressés zlib, lzo (décodeur intégré) et zstd (Python 3.14+ :
    module `compression.zstd`) — sinon le fichier est signalé et non écrit, jamais écrit faux ;
  - fichiers supprimés : Btrfs copie les blocs à chaque écriture, les anciennes racines restent donc
    sur le disque tant que leurs blocs ne sont pas réutilisés. Les « backup_roots » du superbloc
    (4 dernières transactions) donnent d'anciens arbres des racines ; ceux dont les blocs sont encore
    valides (adresse + CRC32C + fsid) sont parcourus, et ce qu'ils contiennent de plus que l'arbre
    actuel est proposé comme fichier supprimé. Aucune garantie : tout dépend de la réutilisation des blocs.

Chaque entrée renvoyée : {path, size, deleted, status, runs=[(octet, longueur)] | data | stream, mtime,
atime, ctime, crtime, note}. `stream(issues)` est un générateur de morceaux d'octets (extents compressés).
  status : « intact », « probable » (extents libérés depuis la suppression, non vérifiables),
           « écrasé ? » (l'extent a été réattribué), « partiel » (données manquantes).
"""
import bisect
import collections
import struct
import zlib

from turbo.dense_logger import Issues
from turbo.fs_undelete import _rd, _rd_chunks, _size_of, _why

try:                                         # Python 3.14+ : zstd dans la bibliothèque standard
    from compression import zstd as _zstd    # type: ignore  # pragma: no cover
except ImportError:                          # pragma: no cover
    _zstd = None

MODULE = "BTRFS"
MAGIC = b"_BHRfS_M"
SB_OFFSETS = (0x10000, 0x4000000, 0x4000000000)      # superbloc et copies de secours
SB_SIZE = 4096
HDR = 101                                            # en-tête d'un bloc d'arbre
MAX_KEY = (1 << 64) - 1
MAX_ENTRIES = 200000
MAX_DEPTH = 8
MAX_RAM_EXTENT = 64 * 1024 * 1024                    # un extent décompressé ne dépasse jamais 128 Kio en vrai
CACHE_NODES = 2048

# types de clés
INODE_ITEM, DIR_ITEM, DIR_INDEX, EXTENT_DATA = 1, 84, 96, 108
ROOT_ITEM, EXTENT_ITEM, CHUNK_ITEM = 132, 168, 228
FS_TREE, EXTENT_TREE, FIRST_FREE = 5, 2, 256
# profils de chunk
_RAID_STRIPED = 0x8 | 0x40 | 0x80 | 0x100            # RAID0, RAID10, RAID5, RAID6
COMP_NAMES = {0: "aucune", 1: "zlib", 2: "lzo", 3: "zstd"}
_PARSE_ERRORS = (struct.error, ValueError, IndexError, OverflowError, KeyError, zlib.error)


# ═════════════════════════════════════════════════════════════════════════════
#  CRC32C (Castagnoli) et décompression LZO1X — Python pur
# ═════════════════════════════════════════════════════════════════════════════

def _crc_table():
    t = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0x82F63B78 if c & 1 else c >> 1
        t.append(c)
    return t


_CRC = _crc_table()


def crc32c(data, crc=0):
    """CRC32C standard (celui que Btrfs stocke en petit-boutiste dans les 4 premiers octets)."""
    crc ^= 0xFFFFFFFF
    tab = _CRC
    for b in data:
        crc = tab[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


def lzo1x_decompress(src, max_out):
    """Décompresse un flux LZO1X brut. Lève ValueError si le flux est incohérent ou dépasse `max_out`."""
    n = len(src)
    out = bytearray()
    ip = 0

    def need(k):
        if ip + k > n:
            raise ValueError("flux LZO tronqué")

    def lits(k):
        nonlocal ip
        need(k)
        if len(out) + k > max_out:
            raise ValueError("sortie LZO trop grande")
        out.extend(src[ip:ip + k])
        ip += k

    def ext(base):
        """Longueur étendue : zéros successifs (+255 chacun) puis un octet."""
        nonlocal ip
        t = 0
        while True:
            need(1)
            if src[ip] != 0:
                break
            t += 255
            ip += 1
            if t > 1 << 24:
                raise ValueError("longueur LZO absurde")
        t += base + src[ip]
        ip += 1
        return t

    def copy_match(dist, length):
        if dist <= 0 or dist > len(out):
            raise ValueError("distance LZO invalide")
        if len(out) + length > max_out:
            raise ValueError("sortie LZO trop grande")
        start = len(out) - dist
        if dist >= length:
            out.extend(out[start:start + length])
        else:
            for k in range(length):
                out.append(out[start + k])

    state = 0
    if n and src[0] > 17:
        t = src[0] - 17
        ip = 1
        lits(t)
        state = t if t < 4 else 4
    while True:
        need(1)
        t = src[ip]
        ip += 1
        if t < 16:
            if state == 0:
                if t == 0:
                    t = ext(15)
                lits(t + 3)
                state = 4
                continue
            need(1)
            if state != 4:                      # M1 court : 2 octets
                dist = 1 + (t >> 2) + (src[ip] << 2)
                ip += 1
                copy_match(dist, 2)
            else:                               # M1 après une longue série de littéraux : 3 octets
                dist = 0x801 + (t >> 2) + (src[ip] << 2)
                ip += 1
                copy_match(dist, 3)
            nxt = t & 3
        elif t >= 64:                           # M2
            need(1)
            dist = 1 + ((t >> 2) & 7) + (src[ip] << 3)
            ip += 1
            copy_match(dist, (t >> 5) + 1)
            nxt = t & 3
        elif t >= 32:                           # M3
            length = t & 31
            if length == 0:
                length = ext(31)
            need(2)
            v = src[ip] | (src[ip + 1] << 8)
            ip += 2
            copy_match(1 + (v >> 2), length + 2)
            nxt = v & 3
        else:                                   # M4 (16..31) : grande distance, ou fin de flux
            length = t & 7
            if length == 0:
                length = ext(7)
            need(2)
            v = src[ip] | (src[ip + 1] << 8)
            ip += 2
            dist = ((t & 8) << 11) + (v >> 2)
            if dist == 0:
                break                           # marqueur de fin
            copy_match(dist + 0x4000, length + 2)
            nxt = v & 3
        if nxt:
            lits(nxt)
        state = nxt
    return bytes(out)


def lzo_btrfs_decompress(raw, ram, sectorsize=4096):
    """Format LZO de Btrfs : longueur totale (4 octets) puis des segments [longueur 4 octets + flux LZO1X],
    chacun donnant au plus un secteur ; un en-tête de segment ne chevauche jamais deux secteurs."""
    if len(raw) < 4:
        raise ValueError("extent LZO trop court")
    total = struct.unpack_from("<I", raw, 0)[0]
    total = min(total, len(raw))
    pos, out = 4, bytearray()
    while pos < total and len(out) < ram:
        if sectorsize - (pos % sectorsize) < 4:
            pos += sectorsize - (pos % sectorsize)
            continue
        if pos + 4 > total:
            raise ValueError("segment LZO tronqué")
        seg = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        if seg == 0 or pos + seg > len(raw) or seg > 2 * sectorsize + 1024:
            raise ValueError("segment LZO invalide")
        out += lzo1x_decompress(raw[pos:pos + seg], sectorsize + 1024)
        pos += seg
    return bytes(out[:ram])


def _decode(comp, raw, ram, sectorsize):
    """Décompresse un extent. Lève ValueError/zlib.error en cas d'échec."""
    if ram > MAX_RAM_EXTENT:
        raise ValueError("extent décompressé trop grand")
    if comp == 1:
        out = zlib.decompressobj().decompress(raw, ram)
    elif comp == 2:
        out = lzo_btrfs_decompress(raw, ram, sectorsize)
    elif comp == 3:
        if _zstd is None:
            raise ValueError("zstd indisponible (Python 3.14 ou plus requis)")
        out = _zstd.decompress(raw)[:ram]
    else:
        raise ValueError("compression %d inconnue" % comp)
    return out


def comp_supported(comp):
    return comp in (0, 1, 2) or (comp == 3 and _zstd is not None)


# ═════════════════════════════════════════════════════════════════════════════
#  Volume
# ═════════════════════════════════════════════════════════════════════════════

def _ts(b, off):
    try:
        sec, nsec = struct.unpack_from("<qI", b, off)
    except struct.error:
        return None
    if sec <= 0 or sec > 4102444800:           # avant 1970 ou après 2100 : valeur absurde
        return None
    return sec + min(nsec, 999999999) / 1e9


class _Root:
    __slots__ = ("tid", "bytenr", "level", "dirid", "gen")

    def __init__(self, tid, bytenr, level, dirid, gen):
        self.tid, self.bytenr, self.level, self.dirid, self.gen = tid, bytenr, level, dirid, gen


class _Ctx:
    """État d'un parcours d'arbres de fichiers."""

    def __init__(self, roots, strict, want, live_paths=None, alive=None, gen_note="", seen=None):
        self.roots, self.strict, self.want = roots, strict, want
        self.live_paths = live_paths          # None : parcours de l'arbre actuel ; sinon ensemble des chemins vivants
        self.alive = alive
        self.gen_note = gen_note
        self.seen = seen if seen is not None else set()
        self.visited = set()
        self.entries = []
        self.paths = set()
        self.count = 0


def probe(reader, offset=0):
    """Vrai si un superbloc Btrfs (principal ou copie de secours) est présent à `offset`."""
    for so in SB_OFFSETS:
        if _rd(reader, offset + so + 0x40, 8) == MAGIC:
            return True
    return False


class BtrfsVolume:
    kind = "Btrfs"

    def __init__(self, reader, offset=0, issues=None):
        self.r, self.off = reader, offset
        self.issues = issues if issues is not None else Issues(MODULE)
        self.stop = None
        self._cache = collections.OrderedDict()
        self._read_super()
        self._load_chunks()
        self.roots = self._read_roots(self.sb_root, self.sb_root_level, strict=False)
        if not self.roots:
            raise ValueError("arbre des racines Btrfs illisible")

    # ---------------------------------------------------------------- superbloc
    def _read_super(self):
        best, weak = None, None
        size = _size_of(self.r)
        for so in SB_OFFSETS:
            if size and self.off + so + SB_SIZE > size:
                continue
            b = _rd(self.r, self.off + so, SB_SIZE, self.issues)
            if len(b) < SB_SIZE or b[0x40:0x48] != MAGIC:
                continue
            ok = True
            if struct.unpack_from("<H", b, 0xC4)[0] == 0:
                ok = struct.unpack_from("<I", b, 0)[0] == crc32c(b[32:SB_SIZE])
            gen = struct.unpack_from("<Q", b, 0x48)[0]
            if ok and (best is None or gen > best[0]):
                best = (gen, b, so)
            elif not ok and (weak is None or gen > weak[0]):
                weak = (gen, b, so)
        if best is None and weak is not None:
            best = weak
            self.issues.add("sb_csum", "superbloc Btrfs à somme de contrôle invalide (utilisé quand même)",
                            "superblocs Btrfs à somme de contrôle invalide (utilisés quand même)", "octet %d" % (self.off + weak[2]))
        if best is None:
            raise ValueError("superbloc Btrfs introuvable")
        self.generation, b, self.sb_at = best
        self.sb = b
        (self.fsid, self.sb_root, self.sb_chunk_root, self.total, self.used, self.sectorsize, self.nodesize) = (
            b[0x20:0x30], struct.unpack_from("<Q", b, 0x50)[0], struct.unpack_from("<Q", b, 0x58)[0],
            struct.unpack_from("<Q", b, 0x70)[0], struct.unpack_from("<Q", b, 0x78)[0],
            struct.unpack_from("<I", b, 0x90)[0], struct.unpack_from("<I", b, 0x94)[0])
        if self.nodesize < 4096 or self.nodesize > 65536 or self.nodesize & (self.nodesize - 1):
            raise ValueError("Btrfs : taille de nœud invalide (%d)" % self.nodesize)
        if self.sectorsize < 512 or self.sectorsize > 65536 or self.sectorsize & (self.sectorsize - 1):
            raise ValueError("Btrfs : taille de secteur invalide (%d)" % self.sectorsize)
        self.num_devices = struct.unpack_from("<Q", b, 0x88)[0]
        self.sys_size = struct.unpack_from("<I", b, 0xA0)[0]
        self.incompat = struct.unpack_from("<Q", b, 0xBC)[0]
        self.csum_type = struct.unpack_from("<H", b, 0xC4)[0]
        self.sb_root_level, self.sb_chunk_level = b[0xC6], b[0xC7]
        self.devid = struct.unpack_from("<Q", b, 0xC9)[0]
        self.label = b[0x12B:0x12B + 256].split(b"\0")[0].decode("utf-8", "replace")
        meta = b[0x23B:0x24B]
        self.node_fsid = meta if (self.incompat & 0x400 and any(meta)) else self.fsid
        if self.sb_root_level > MAX_DEPTH or self.sb_chunk_level > MAX_DEPTH or not self.sb_root or not self.sb_chunk_root:
            raise ValueError("Btrfs : racines invalides dans le superbloc")
        if self.num_devices > 1:
            self.issues.add("multi", "volume Btrfs sur plusieurs disques : seuls les blocs présents sur ce support sont lisibles",
                            where="%d disques" % self.num_devices)
        self.backups = []
        for i in range(4):
            p = 0xB2B + 168 * i
            if p + 168 > len(b):
                break
            tr, tg = struct.unpack_from("<QQ", b, p)
            if tr and tr != self.sb_root and b[p + 152] <= MAX_DEPTH:
                self.backups.append({"root": tr, "gen": tg, "level": b[p + 152]})
        self.backups.sort(key=lambda x: -x["gen"])

    # ---------------------------------------------------------------- chunks
    def _load_chunks(self):
        chunks = {}

        def add(logical, raw):
            if len(raw) < 48:
                return 0
            length, _owner, _sl, typ = struct.unpack_from("<QQQQ", raw, 0)
            ns = struct.unpack_from("<H", raw, 44)[0]
            if not ns or len(raw) < 48 + 32 * ns or length == 0 or length > 1 << 62:
                return 0
            stripes = [struct.unpack_from("<QQ", raw, 48 + 32 * i) for i in range(ns)]
            chunks[logical] = (logical, length, typ, stripes)
            return 48 + 32 * ns

        a = self.sb[0x32B:0x32B + min(self.sys_size, 2048)]
        p = 0
        while p + 17 + 48 <= len(a):
            key = struct.unpack_from("<QBQ", a, p)
            p += 17
            used = add(key[2], a[p:]) if key[1] == CHUNK_ITEM else 0
            if not used:
                self.issues.add("sys_chunk", "entrée du tableau système illisible", "entrées du tableau système illisibles")
                break
            p += used
        self._set_chunks(chunks)
        try:
            for key, data in self.iter_items(self.sb_chunk_root, self.sb_chunk_level, (0, CHUNK_ITEM, 0), (MAX_KEY, CHUNK_ITEM, MAX_KEY)):
                if key[1] == CHUNK_ITEM:
                    add(key[2], data)
        except _PARSE_ERRORS as e:
            self.issues.add("chunk_tree", "arbre des chunks illisible (tableau système seul utilisé)", where=_why(e))
        if not chunks:
            raise ValueError("Btrfs : aucun chunk lisible")
        self._set_chunks(chunks)

    def _set_chunks(self, chunks):
        self._chunks = sorted(chunks.values())
        self._starts = [c[0] for c in self._chunks]

    def map_logical(self, logical, length):
        """Adresse logique -> [(octet physique relatif au volume | None, longueur)]. None : non lisible."""
        out = []
        while length > 0:
            i = bisect.bisect_right(self._starts, logical) - 1
            c = self._chunks[i] if i >= 0 else None
            if c is None or logical >= c[0] + c[1]:
                nxt = self._starts[i + 1] if i + 1 < len(self._starts) else None
                k = length if nxt is None else min(length, max(1, nxt - logical))
                out.append((None, k))
                logical, length = logical + k, length - k
                continue
            k = min(length, c[0] + c[1] - logical)
            if c[2] & _RAID_STRIPED:
                self.issues.add("raid", "zone en RAID0/5/6/10 (non prise en charge)", "zones en RAID0/5/6/10 (non prises en charge)",
                                "logique %d" % logical)
                out.append((None, k))
            else:
                mine = [s for s in c[3] if s[0] == self.devid] or (c[3][:1] if self.num_devices <= 1 else [])
                out.append(((mine[0][1] + (logical - c[0])) if mine else None, k))
            logical, length = logical + k, length - k
        return out

    def read_logical(self, logical, n):
        buf = bytearray()
        for phys, k in self.map_logical(logical, n):
            if phys is None:
                return None
            b = _rd(self.r, self.off + phys, k, self.issues)
            if len(b) < k:
                return None
            buf += b
        return bytes(buf)

    # ---------------------------------------------------------------- arbres
    def read_node(self, logical, strict=False, level=None):
        """Bloc d'arbre -> (niveau, éléments) ou None. strict : adresse, fsid ET CRC32C doivent concorder."""
        ck = (logical, strict)
        hit = self._cache.get(ck)
        if hit is not None:
            self._cache.move_to_end(ck)
            return hit
        raw = self.read_logical(logical, self.nodesize)
        node = None
        why = ""
        if raw is None:
            why = "adresse non lisible"
        elif struct.unpack_from("<Q", raw, 0x30)[0] != logical:
            why = "adresse du bloc incohérente"
        elif strict and raw[0x20:0x30] != self.node_fsid:
            why = "fsid différent"
        elif strict and self.csum_type == 0 and struct.unpack_from("<I", raw, 0)[0] != crc32c(raw[32:]):
            why = "somme de contrôle invalide"
        else:
            try:
                node = self._parse_node(raw, level)
            except _PARSE_ERRORS as e:
                why = str(e) or e.__class__.__name__
        if node is None:
            self.issues.add("bloc", "bloc d'arbre Btrfs inutilisable", "blocs d'arbre Btrfs inutilisables",
                            "logique %d" % logical, why)
            return None
        self._cache[ck] = node
        if len(self._cache) > CACHE_NODES:
            self._cache.popitem(last=False)
        return node

    def _parse_node(self, raw, level):
        nritems, lvl = struct.unpack_from("<IB", raw, 0x60)
        if lvl > MAX_DEPTH or (level is not None and lvl != level):
            raise ValueError("niveau de bloc incohérent")
        body = len(raw) - HDR
        if lvl == 0:
            if nritems > body // 25:
                raise ValueError("trop d'éléments dans la feuille")
            items = []
            for i in range(nritems):
                off, sz = struct.unpack_from("<17xII", raw, HDR + 25 * i)
                if off + sz > body:
                    continue
                items.append((struct.unpack_from("<QBQ", raw, HDR + 25 * i), raw[HDR + off:HDR + off + sz]))
            return (0, items)
        if nritems > body // 33:
            raise ValueError("trop de pointeurs dans le nœud")
        items = [(struct.unpack_from("<QBQ", raw, HDR + 33 * i), struct.unpack_from("<Q", raw, HDR + 33 * i + 17)[0])
                 for i in range(nritems)]
        return (lvl, items)

    def iter_items(self, root, level, lo=None, hi=None, strict=False):
        """Éléments (clé, données) de l'arbre dont la clé est dans [lo, hi], dans l'ordre."""
        stack = [(root, level)]
        seen = set()
        budget = 1 << 22
        while stack and budget > 0:
            budget -= 1
            logical, lvl = stack.pop()
            if logical in seen:
                self.issues.add("boucle", "boucle dans un arbre Btrfs", "boucles dans un arbre Btrfs", "logique %d" % logical)
                continue
            seen.add(logical)
            node = self.read_node(logical, strict, lvl)
            if node is None:
                continue
            if node[0] == 0:
                for key, data in node[1]:
                    if lo is not None and key < lo:
                        continue
                    if hi is not None and key > hi:
                        return
                    yield key, data
            else:
                ptrs = node[1]
                sel = []
                for i, (k, p) in enumerate(ptrs):
                    if hi is not None and k > hi:
                        break
                    if lo is not None and i + 1 < len(ptrs) and ptrs[i + 1][0] <= lo:
                        continue
                    sel.append((p, node[0] - 1))
                stack.extend(reversed(sel))

    def _first(self, root, key, strict=False):
        for _k, d in self.iter_items(root.bytenr, root.level, key, key, strict):
            return d
        return None

    def _read_roots(self, bytenr, level, strict):
        """Arbre des racines -> {id d'arbre: _Root} (arbres de fichiers et arbre des extents)."""
        roots = {}
        for key, d in self.iter_items(bytenr, level, (0, ROOT_ITEM, 0), (MAX_KEY, ROOT_ITEM, MAX_KEY), strict):
            if key[1] != ROOT_ITEM or len(d) < 239:
                continue
            tid = key[0]
            if not (tid == FS_TREE or tid == EXTENT_TREE or FIRST_FREE <= tid < (1 << 63)):
                continue
            gen, dirid, byt = struct.unpack_from("<QQQ", d, 160)
            lvl = d[238]
            if not byt or lvl > MAX_DEPTH:
                continue
            if tid not in roots or gen >= roots[tid].gen:
                roots[tid] = _Root(tid, byt, lvl, dirid or FIRST_FREE, gen)
        return roots

    # ---------------------------------------------------------------- informations
    def subvolumes(self):
        """Sous-volumes et instantanés de l'arbre actuel : [{id, generation}] (5 = racine)."""
        return [{"id": t, "generation": r.gen} for t, r in sorted(self.roots.items()) if t != EXTENT_TREE]

    # ---------------------------------------------------------------- parcours
    def walk(self, include_live=False, include_old=True):
        """Fichiers du volume. include_live : fichiers actuels (tous les sous-volumes) ; include_old : fichiers
        supprimés retrouvés dans d'anciennes racines (backup_roots). Sans include_live : supprimés seulement."""
        out = []
        live = _Ctx(self.roots, False, include_live)
        for tid in self._fs_trees(self.roots):
            self._walk_tree(live, tid, "" if tid == FS_TREE else "subvol_%d" % tid)
        out += live.entries
        if include_old and self.backups and not (self.stop and self.stop()):
            out += self._old_entries(live.paths)
        return out

    def list_files(self):
        return self.walk(include_live=True)

    @staticmethod
    def _fs_trees(roots):
        return [t for t in sorted(roots) if t == FS_TREE or t >= FIRST_FREE]

    def _walk_tree(self, ctx, tid, prefix):
        """Parcourt l'arbre `tid` depuis son dossier racine ; les sous-volumes rencontrés sont suivis."""
        if (tid, "root") in ctx.visited:
            return
        ctx.visited.add((tid, "root"))
        stack = [(tid, ctx.roots[tid].dirid, prefix)]
        while stack:
            if self.stop and self.stop():
                return
            t, dirid, path = stack.pop()
            if (t, dirid) in ctx.visited:
                continue
            ctx.visited.add((t, dirid))
            ri = ctx.roots[t]
            children = []
            try:
                for key, d in self.iter_items(ri.bytenr, ri.level, (dirid, DIR_INDEX, 0), (dirid, DIR_INDEX, MAX_KEY), ctx.strict):
                    if key[1] != DIR_INDEX:
                        continue
                    p = 0
                    while p + 30 <= len(d):
                        loc = struct.unpack_from("<QBQ", d, p)
                        dl, nl, ft = struct.unpack_from("<HHB", d, p + 25)
                        if p + 30 + nl + dl > len(d):
                            break
                        children.append((loc, ft, d[p + 30:p + 30 + nl].decode("utf-8", "replace")))
                        p += 30 + nl + dl
            except _PARSE_ERRORS as e:
                self.issues.add("dossier", "dossier Btrfs illisible", "dossiers Btrfs illisibles", path or "/", _why(e))
            for loc, ft, name in children:
                if ctx.count >= MAX_ENTRIES:
                    self.issues.add("limite", "parcours Btrfs arrêté (trop d'entrées)", where=str(MAX_ENTRIES))
                    return
                sub = (path + "/" + name) if path else name
                if len(sub) > 4096:
                    continue
                if loc[1] == ROOT_ITEM:                     # sous-volume ou instantané
                    if loc[0] in ctx.roots:
                        stack.append((loc[0], ctx.roots[loc[0]].dirid, sub))
                        ctx.visited.add((loc[0], "root"))
                    else:
                        self.issues.add("subvol", "sous-volume Btrfs introuvable", "sous-volumes Btrfs introuvables", sub)
                elif ft == 2:                               # dossier
                    stack.append((t, loc[0], sub))
                elif ft == 1 and loc[1] == INODE_ITEM:      # fichier régulier
                    ctx.count += 1
                    self._file(ctx, ri, loc[0], sub)

    def _file(self, ctx, ri, oid, path):
        deleted = ctx.live_paths is not None
        if deleted and path in ctx.live_paths:
            return
        if not deleted:
            ctx.paths.add(path)
            if not ctx.want:
                return
        try:
            ino = self._first(ri, (oid, INODE_ITEM, 0), ctx.strict)
            if ino is None or len(ino) < 160:
                self.issues.add("inode", "fichier Btrfs sans inode lisible", "fichiers Btrfs sans inode lisible", path)
                return
            size = struct.unpack_from("<Q", ino, 16)[0]
            ident = (path, size, _ts(ino, 136))
            if deleted:
                if ident in ctx.seen:
                    return
                ctx.seen.add(ident)
            e = self._build(ctx, ri, oid, ino, size, path, deleted)
        except _PARSE_ERRORS as ex:
            self.issues.add("fichier", "fichier Btrfs illisible", "fichiers Btrfs illisibles", path, _why(ex) if isinstance(ex, OSError) else str(ex))
            return
        if e is not None:
            ctx.entries.append(e)

    def _build(self, ctx, ri, oid, ino, size, path, deleted):
        total_cap = max(self.total, _size_of(self.r)) * 4 + (1 << 30)
        if size > total_cap:
            self.issues.add("taille", "fichier Btrfs de taille incohérente", "fichiers Btrfs de taille incohérente", path, str(size))
            return None
        pieces, pos, problems, regs = [], 0, [], []

        def zeros(n):
            if n > 0:
                pieces.append(("zero", n))

        lo, hi = (oid, EXTENT_DATA, 0), (oid, EXTENT_DATA, MAX_KEY)
        for key, d in self.iter_items(ri.bytenr, ri.level, lo, hi, ctx.strict):
            if key[1] != EXTENT_DATA or pos >= size:
                continue
            foff = key[2]
            if len(d) < 21:
                problems.append("extent illisible")
                continue
            ram, comp, enc, other, typ = struct.unpack_from("<8xQBBHB", d, 0)
            if foff < pos:
                problems.append("extents qui se chevauchent")
                continue
            if enc or other:
                self.issues.add("chiffre", "fichier Btrfs chiffré (non pris en charge)", "fichiers Btrfs chiffrés (non pris en charge)", path)
                return None
            if comp and not comp_supported(comp):
                self.issues.add("comp", "fichier Btrfs compressé en %s non pris en charge (ignoré)" % COMP_NAMES.get(comp, comp),
                                "fichiers Btrfs compressés dans un format non pris en charge (ignorés)",
                                path, "zstd : Python 3.14 ou plus requis" if comp == 3 else "compression %s" % comp)
                return None
            zeros(min(foff, size) - pos)
            pos = min(foff, size)
            if typ == 0:                                    # extent en ligne
                payload = d[21:]
                if comp:
                    try:
                        payload = _decode(comp, payload, ram, self.sectorsize)
                    except _PARSE_ERRORS as ex:
                        problems.append("extent en ligne illisible (%s)" % ex)
                        payload = bytes(min(ram, size - pos))
                payload = payload[:size - pos]
                pieces.append(("bytes", payload))
                pos += len(payload)
            elif typ in (1, 2) and len(d) >= 53:
                disk, dnum, eoff, nb = struct.unpack_from("<QQQQ", d, 21)
                nb = min(nb, size - pos)
                if nb <= 0:
                    continue
                if typ == 2 or disk == 0:
                    zeros(nb)
                elif comp:
                    pieces.append(("comp", comp, disk, dnum, ram, eoff, nb))
                    regs.append((disk, dnum))
                else:
                    runs = []
                    for ph, k in self.map_logical(disk + eoff, nb):
                        if ph is None:
                            problems.append("extent hors zone lisible")
                        runs.append((None if ph is None else self.off + ph, k))
                    pieces.append(("raw", runs))
                    regs.append((disk, dnum))
                pos += nb
            else:
                problems.append("extent de type inconnu")
        zeros(size - pos)
        entry = {"path": path, "size": size, "deleted": deleted, "mtime": _ts(ino, 136), "atime": _ts(ino, 112),
                 "ctime": _ts(ino, 124), "crtime": _ts(ino, 148), "tree": ri.tid, "inode": oid}
        status, note = "intact", []
        if deleted:
            note.append("supprimé (ancienne racine, génération %s)" % ctx.gen_note)
            status = self._alive_status(regs) if regs else "intact"
            if status == "probable":
                note.append("extents libérés depuis : données non garanties")
            elif status == "écrasé ?":
                note.append("un extent a été réattribué")
        if problems:
            status = "partiel"
            note.append("; ".join(sorted(set(problems))))
        entry["status"], entry["note"] = status, " ; ".join(note)
        kinds = {p[0] for p in pieces}
        if kinds <= {"zero", "raw"}:
            runs = []
            for p in pieces:
                for off, k in ([(None, p[1])] if p[0] == "zero" else p[1]):
                    if runs and runs[-1][0] is None and off is None:
                        runs[-1] = (None, runs[-1][1] + k)
                    elif runs and off is not None and runs[-1][0] is not None and runs[-1][0] + runs[-1][1] == off:
                        runs[-1] = (runs[-1][0], runs[-1][1] + k)
                    else:
                        runs.append((off, k))
            entry["runs"] = runs
        elif kinds <= {"bytes"} or (kinds <= {"bytes", "zero"} and size <= 1 << 20):
            entry["data"] = b"".join(bytes(p[1]) if p[0] == "zero" else p[1] for p in pieces)
        else:
            entry["stream"] = self._stream(pieces)
        return entry

    def _alive_status(self, regs):
        """Les extents sont-ils encore référencés dans l'arbre des extents ACTUEL ? (jamais réécrits sur place)"""
        er = self.roots.get(EXTENT_TREE)
        worst = "intact"
        for disk, dnum in regs[:64]:
            if er is None:
                return "probable"
            found = [k[2] for k, _d in self.iter_items(er.bytenr, er.level, (disk, EXTENT_ITEM, 0), (disk, EXTENT_ITEM, MAX_KEY))
                     if k[1] == EXTENT_ITEM]
            if dnum in found:
                continue
            if found:
                return "écrasé ?"
            worst = "probable"
        return worst

    def _stream(self, pieces):
        def gen(issues=None):
            iss = issues if issues is not None else self.issues
            for p in pieces:
                if p[0] == "zero":
                    n = p[1]
                    while n > 0:
                        k = min(n, 1 << 20)
                        yield bytes(k)
                        n -= k
                elif p[0] == "bytes":
                    yield p[1]
                elif p[0] == "raw":
                    for off, ln in p[1]:
                        q = 0
                        while q < ln:
                            k = min(1 << 20, ln - q)
                            yield bytes(k) if off is None else _rd_chunks(self.r, off + q, k, iss).ljust(k, b"\0")
                            q += k
                else:
                    _t, comp, disk, dnum, ram, eoff, nb = p
                    try:
                        if dnum > MAX_RAM_EXTENT:
                            raise ValueError("extent trop grand")
                        raw = self.read_logical(disk, dnum)
                        if raw is None:
                            raise ValueError("extent illisible")
                        out = _decode(comp, raw, ram, self.sectorsize)[eoff:eoff + nb]
                    except _PARSE_ERRORS as ex:
                        iss.add("decomp", "extent compressé illisible (remplacé par des zéros)",
                                "extents compressés illisibles (remplacés par des zéros)", "logique %d" % disk, str(ex))
                        out = b""
                    yield out.ljust(nb, b"\0")
        return gen

    # ---------------------------------------------------------------- anciennes racines
    def _old_entries(self, live_paths):
        entries, seen = [], set()
        done_roots = set()
        for bk in self.backups:
            if bk["root"] in done_roots:
                continue
            done_roots.add(bk["root"])
            try:
                old = self._read_roots(bk["root"], bk["level"], strict=True)
            except _PARSE_ERRORS:
                old = {}
            if not old:
                self.issues.add("ancienne", "ancienne racine Btrfs déjà écrasée", "anciennes racines Btrfs déjà écrasées",
                                "génération %d" % bk["gen"])
                continue
            ctx = _Ctx(old, True, True, live_paths=live_paths, gen_note=str(bk["gen"]), seen=seen)
            for tid in self._fs_trees(old):
                cur = self.roots.get(tid)
                if cur is not None and cur.bytenr == old[tid].bytenr:
                    continue                             # arbre inchangé depuis
                if (self.stop and self.stop()):
                    return entries + ctx.entries
                self._walk_tree(ctx, tid, "" if tid == FS_TREE else "subvol_%d" % tid)
            entries += ctx.entries
        return entries
