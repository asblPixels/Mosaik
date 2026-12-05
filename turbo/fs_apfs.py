"""Lecteur APFS (Apple File System) en lecture seule, Python pur, sans outil externe.

Fonctionne sous Windows comme sous Linux ; n'écrit jamais sur la source. Structures lues (référence
« Apple File System Reference ») :
  - conteneur NXSB : bloc 0 puis zone des descripteurs de checkpoint ; le checkpoint retenu est le plus
    récent dont le superbloc ET l'object map passent la somme Fletcher-64 ;
  - object map (B-tree physique oid/xid -> adresse) du conteneur puis de chaque volume ;
  - volumes APSB : nom, drapeaux ; volumes chiffrés (FileVault, protection des données iOS) détectés
    et signalés, jamais lus (pas de clé) ;
  - arbre du système de fichiers (nœuds virtuels) : inodes, entrées de répertoire (clés hachées ou non ;
    hachage CRC32C des noms contrôlé sur un échantillon), extents de fichiers (trous compris), attributs
    étendus (en ligne ou en flux), liens physiques, arbre « fext » des volumes scellés ;
  - fichiers compressés decmpfs : zlib et LZVN (en ligne ou dans la fourchette de ressources) décodés ;
    LZFSE / LZBITMAP signalés (« partiel », contenu non écrit) ;
  - instantanés (snapshots) listés : nom, xid, date.

Récupération des supprimés : APFS copie les nœuds à chaque écriture (copy-on-write) ; les anciens arbres
restent souvent sur le disque. Sont parcourus : les instantanés, les anciennes versions de la racine dans
l'object map, les anciens checkpoints (superblocs plus anciens de la zone des descripteurs, avec leur
object map d'alors). Seules les feuilles absentes de l'arbre courant sont lues ; tout nœud ancien doit
passer Fletcher-64 et porter l'identifiant attendu. Les inodes qui n'existent plus dans l'arbre courant
sont proposés ; leurs blocs sont confrontés aux extents et nœuds de l'arbre courant : chevauchement ->
« écrasé ? », sinon « probable » (« intact » pour un instantané, dont les blocs sont protégés).

Même contrat que turbo.fs_undelete : walk(include_live) -> [{path, size, deleted, status,
runs | data | stream, mtime, atime, ctime, crtime, note}].
"""
import bisect
import struct
import unicodedata
import zlib
from itertools import accumulate

from turbo.dense_logger import Issues
from turbo.fs_undelete import _rd, _rd_chunks, _size_of

MODULE = "APFS"
NX_MAGIC, APSB_MAGIC = b"NXSB", b"APSB"
MAX_BS = 65536
MAX_DESC = 4096                     # blocs de la zone des descripteurs examinés au plus
MAX_DEPTH = 12                      # profondeur d'un B-tree
MAX_NODES = 2000000                 # nœuds lus par arbre
MAX_RECORDS = 6000000               # enregistrements gardés par arbre
MAX_FILES = 2000000
MAX_GENS = 16                       # anciens arbres parcourus par volume
MAX_CHUNK = 1 << 20                 # bloc compressé decmpfs (64 Kio en vrai)
DECMPFS_BLOCK = 65536
HASH_SAMPLE = 5000
M32 = 0xFFFFFFFF

# types d'objets et drapeaux
T_NX, T_BTREE, T_NODE, T_OMAP, T_FS = 0x1, 0x2, 0x3, 0xB, 0xD
OBJ_PHYSICAL, OBJ_TYPE_MASK = 0x40000000, 0xFFFF
BTN_ROOT, BTN_LEAF, BTN_FIXED = 1, 2, 4
OMAP_DELETED, OMAP_ENCRYPTED = 1, 4
# enregistrements de l'arbre du système de fichiers
J_SNAP, J_INODE, J_XATTR, J_SIBLING, J_EXTENT, J_DREC = 1, 3, 4, 5, 8, 9
OBJ_ID_MASK = (1 << 60) - 1
ROOT_DIR = 2
DT_DIR, DT_REG = 4, 8
S_IFMT, S_IFDIR, S_IFREG = 0xF000, 0x4000, 0x8000
INO_NAME, INO_DSTREAM = 4, 8
UF_COMPRESSED = 0x20
XATTR_STREAM = 1
APFS_FS_UNENCRYPTED = 0x1
INCOMPAT_CASE_INSENSITIVE, INCOMPAT_NORM_INSENSITIVE, INCOMPAT_SEALED = 0x1, 0x8, 0x20
DECMPFS, RSRC = "com.apple.decmpfs", "com.apple.ResourceFork"
COMP_NAMES = {1: "brut", 3: "zlib", 4: "zlib", 5: "sparse", 7: "LZVN", 8: "LZVN", 9: "LZFSE", 10: "LZFSE",
              11: "LZBITMAP", 12: "LZBITMAP"}
_ERR = (struct.error, ValueError, IndexError, OverflowError, KeyError, zlib.error)


# ═════════════════════════════════════════════════════════════════════════════
#  Sommes de contrôle, hachage des noms, LZVN
# ═════════════════════════════════════════════════════════════════════════════

def fletcher64(block):
    """Somme Fletcher-64 d'un objet APFS (calculée sur tout l'objet sauf ses 8 premiers octets)."""
    n = (len(block) - 8) // 4
    w = struct.unpack_from("<%dI" % n, block, 8)
    s1 = sum(w) % M32
    s2 = sum(accumulate(w)) % M32
    c1 = M32 - ((s1 + s2) % M32)
    c2 = M32 - ((s1 + c1) % M32)
    return (c2 << 32) | c1


def obj_ok(block):
    return len(block) >= 64 and struct.unpack_from("<Q", block, 0)[0] == fletcher64(block)


def name_hash(name, insensitive=True):
    """Hachage 22 bits d'un nom de répertoire (clés hachées) : CRC32C du nom NFD (UTF-32), complémenté."""
    from turbo.fs_btrfs import crc32c
    s = unicodedata.normalize("NFD", name)
    if insensitive:
        s = unicodedata.normalize("NFD", s.casefold())
    return (crc32c(s.encode("utf-32-le")) ^ M32) & 0x3FFFFF


def lzvn_decode(src, max_out):
    """Décompresse un flux LZVN brut (format d'Apple). ValueError si incohérent ou plus grand que max_out."""
    n, ip, d = len(src), 0, 0
    out = bytearray()

    def need(k):
        if ip + k > n:
            raise ValueError("flux LZVN tronqué")

    while ip < n:
        op = src[ip]
        if op == 0x06:                                   # fin de flux
            break
        if op in (0x0E, 0x16):                           # nop
            ip += 1
            continue
        lit, m = 0, 0
        if op >= 0xF0:                                   # correspondance seule (distance précédente)
            if op == 0xF0:
                need(2)
                m = src[ip + 1] + 16
                ip += 2
            else:
                m = op & 0xF
                ip += 1
        elif op >= 0xE0:                                 # littéraux seuls
            if op == 0xE0:
                need(2)
                lit = src[ip + 1] + 16
                ip += 2
            else:
                lit = op & 0xF
                ip += 1
        elif 0xD0 <= op or 0x70 <= op < 0x80:
            raise ValueError("opcode LZVN invalide 0x%02x" % op)
        elif 0xA0 <= op < 0xC0:                          # distance moyenne
            need(3)
            b1, b2 = src[ip + 1], src[ip + 2]
            lit, m, d = (op >> 3) & 3, (((op & 7) << 2) | (b1 & 3)) + 3, (b2 << 6) | (b1 >> 2)
            ip += 3
        else:
            low = op & 7
            lit, m = (op >> 6) & 3, ((op >> 3) & 7) + 3
            if low == 6:                                 # distance précédente
                if op < 0x40:
                    raise ValueError("opcode LZVN invalide 0x%02x" % op)
                ip += 1
            elif low == 7:                               # grande distance
                need(3)
                d = src[ip + 1] | (src[ip + 2] << 8)
                ip += 3
            else:                                        # petite distance
                need(2)
                d = (low << 8) | src[ip + 1]
                ip += 2
        if lit:
            need(lit)
            if len(out) + lit > max_out:
                raise ValueError("sortie LZVN trop grande")
            out += src[ip:ip + lit]
            ip += lit
        if m:
            if d <= 0 or d > len(out):
                raise ValueError("distance LZVN invalide")
            if len(out) + m > max_out:
                raise ValueError("sortie LZVN trop grande")
            if d >= m:
                s = len(out) - d
                out += out[s:s + m]
            else:
                for _ in range(m):
                    out.append(out[-d])
    return bytes(out)


def _zlib(raw, max_out):
    z = zlib.decompressobj()
    out = z.decompress(raw, max_out)
    if z.unconsumed_tail:
        raise ValueError("sortie zlib trop grande")
    return out


def _ts(v):
    return v // 1000000000 if v else None


def _clean(name):
    name = (name or "").replace("\x00", "").replace("/", "_").strip()
    return name or "sans_nom"


def _cstr(b):
    return b.split(b"\0", 1)[0].decode("utf-8", "replace")


# ═════════════════════════════════════════════════════════════════════════════
#  Structures de travail
# ═════════════════════════════════════════════════════════════════════════════

class _Omap:
    """Object map : oid -> [(xid, adresse, drapeaux)] (toutes les versions encore présentes)."""

    def __init__(self, entries):
        self.map = {}
        for oid, xid, flags, paddr in entries:
            self.map.setdefault(oid, []).append((xid, paddr, flags))
        for v in self.map.values():
            v.sort()

    def resolve(self, oid, xid):
        best = None
        for x, p, f in self.map.get(oid, ()):
            if x <= xid:
                best = (p, f)
            else:
                break
        if best is None or best[1] & (OMAP_DELETED | OMAP_ENCRYPTED):
            return None
        return best[0]

    def versions(self, oid):
        return [x for x, _p, f in self.map.get(oid, ()) if not f & OMAP_DELETED]


class _Tree:
    """Enregistrements d'un arbre de fichiers (ou de ses feuilles propres, pour un ancien arbre)."""

    def __init__(self, hashed):
        self.hashed = hashed
        self.inodes, self.drecs, self.extents, self.xattrs = {}, {}, {}, {}
        self.n, self.full, self.hash_checked, self.hash_bad = 0, False, 0, 0

    def add(self, k, v):
        if v is None or len(k) < 8:
            return
        if self.n >= MAX_RECORDS:
            self.full = True
            return
        self.n += 1
        hdr = struct.unpack_from("<Q", k, 0)[0]
        oid, typ = hdr & OBJ_ID_MASK, hdr >> 60
        if typ == J_INODE and len(v) >= 92:
            self.inodes[oid] = _inode(v)
        elif typ == J_DREC and len(v) >= 18:
            nh = struct.unpack_from("<I", k, 8)[0] if len(k) >= 12 else 0
            if len(k) == 12 + (nh & 0x3FF):
                raw, h = k[12:], nh >> 10
            else:
                nl = struct.unpack_from("<H", k, 8)[0]
                if len(k) != 10 + nl:
                    raise ValueError("clé de répertoire incohérente")
                raw, h = k[10:], None
            name = _cstr(raw)
            if h is not None and self.hash_checked < HASH_SAMPLE:
                self.hash_checked += 1
                if name_hash(name, self.hashed) != h:
                    self.hash_bad += 1
            fid, _added, flags = struct.unpack_from("<QQH", v, 0)
            self.drecs.setdefault(oid, []).append((name, fid & OBJ_ID_MASK, flags & 0xF))
        elif typ == J_EXTENT and len(k) >= 16 and len(v) >= 16:
            lf, phys = struct.unpack_from("<QQ", v, 0)
            self.extents.setdefault(oid, []).append((struct.unpack_from("<Q", k, 8)[0], lf & ((1 << 56) - 1), phys))
        elif typ == J_XATTR and len(k) >= 10 and len(v) >= 4:
            nl = struct.unpack_from("<H", k, 8)[0]
            name = _cstr(k[10:10 + nl])
            flags, xl = struct.unpack_from("<HH", v, 0)
            data = bytes(v[4:4 + xl]) if name in (DECMPFS, RSRC) else b""
            self.xattrs.setdefault(oid, {})[name] = (flags, data)


def _inode(v):
    """Champs utiles d'un j_inode_val_t (+ nom et taille du flux de données dans les xfields)."""
    parent, priv, cr, mt, ch, at, _iflags, nlink, _pc, _wg, bsd, _ow, _gr, mode = \
        struct.unpack_from("<QQQQQQQiIIIIIH", v, 0)
    name, size = None, 0
    if len(v) >= 96:
        num, _used = struct.unpack_from("<HH", v, 92)
        num = min(num, 32)
        p = 96 + 4 * num
        for i in range(num):
            if 96 + 4 * i + 4 > len(v):
                break
            xt, _xf, xs = struct.unpack_from("<BBH", v, 96 + 4 * i)
            data = v[p:p + xs]
            if xt == INO_NAME:
                name = _cstr(data)
            elif xt == INO_DSTREAM and len(data) >= 8:
                size = struct.unpack_from("<Q", data, 0)[0]
            p += (xs + 7) & ~7
    return {"parent": parent & OBJ_ID_MASK, "priv": priv, "crtime": cr, "mtime": mt, "ctime": ch, "atime": at,
            "nlink": nlink, "bsd": bsd, "mode": mode, "name": name, "size": size}


class _Gen:
    """Ancien arbre d'un volume à parcourir (instantané, ancienne racine ou ancien checkpoint)."""

    def __init__(self, xid, omap, root_oid, label, protected):
        self.xid, self.omap, self.root_oid, self.label, self.protected = xid, omap, root_oid, label, protected


class _Vol:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _RunReader:
    """Lecture à une position logique dans une liste de runs [(octet | None, longueur)]."""

    def __init__(self, reader, runs, issues):
        self.r, self.runs, self.issues = reader, runs, issues

    def read(self, off, n):
        out, pos, end = bytearray(), 0, off + n
        for o, ln in self.runs:
            a, b = max(pos, off), min(pos + ln, end)
            if a < b:
                out += bytes(b - a) if o is None else _rd_chunks(self.r, o + a - pos, b - a, self.issues).ljust(b - a, b"\0")
            pos += ln
            if pos >= end:
                break
        return bytes(out)


def probe(reader, offset=0):
    """Superbloc de conteneur APFS plausible ? (taille de bloc, nombre de blocs) ou None."""
    b = _rd(reader, offset, 4096)
    if len(b) < 0x100 or b[32:36] != NX_MAGIC:
        return None
    bs, nb = struct.unpack_from("<IQ", b, 36)
    if bs < 4096 or bs > MAX_BS or bs & (bs - 1) or not nb:
        return None
    return bs, nb


# ═════════════════════════════════════════════════════════════════════════════
#  Conteneur et volumes
# ═════════════════════════════════════════════════════════════════════════════

class ApfsVolume:
    kind = "APFS"

    def __init__(self, reader, offset=0, issues=None):
        self.r, self.off = reader, offset
        self.issues = issues if issues is not None else Issues(MODULE)
        self.stop = None
        try:
            self._open()
        except (struct.error, IndexError, KeyError, OverflowError) as e:
            raise ValueError("conteneur APFS endommagé : %s" % (str(e) or e.__class__.__name__))

    def _open(self):
        reader, offset = self.r, self.off
        p = probe(reader, offset)
        if not p:
            raise ValueError("superbloc APFS absent ou incohérent")
        self.bs, self.nblocks = p
        size = _size_of(reader)
        if size and offset + self.nblocks * self.bs > size:
            self.issues.add("tronque", "conteneur APFS plus grand que le support (image tronquée ?)",
                            where="%d blocs" % self.nblocks)
        self._leaf_cache, self._index_cache = {}, {}
        self.live_nodes = set()          # nœuds de l'arbre courant (feuilles et index), toutes structures
        self.sb, older = self._checkpoint()
        self.xid = self.sb["xid"]
        self.omap = self._omap(self.sb["omap"], strict=False)
        if self.omap is None:
            raise ValueError("object map du conteneur APFS illisible")
        self.volumes, self.encrypted = [], []
        for idx, oid in enumerate(self.sb["fs_oids"]):
            v = self._volume(self.omap, oid, self.xid, idx, strict=False)
            if v is None:
                self.issues.add("vol", "volume APFS illisible", "volumes APFS illisibles", "oid %d" % oid)
            elif v.encrypted:
                self.encrypted.append(v.name)
                self.issues.add("chiffre", "volume APFS chiffré (FileVault / protection iOS) : non lu, clé absente",
                                "volumes APFS chiffrés (FileVault / protection iOS) : non lus, clé absente", v.name)
            else:
                self.volumes.append(v)
        if not self.volumes:
            if self.encrypted:
                raise ValueError("volume(s) APFS chiffré(s) (%s) : lecture impossible sans la clé "
                                 "(FileVault / iOS)" % ", ".join(self.encrypted))
            raise ValueError("aucun volume APFS lisible dans le conteneur")
        self.older = older
        self.label = self.volumes[0].name
        self.snapshots = []
        for v in self.volumes:
            v.snaps = self._snapshots(v)
            for s in v.snaps:
                self.snapshots.append(dict(s, volume=v.name))

    # ---------------------------------------------------------------- lecture d'objets
    def _block(self, paddr):
        if paddr <= 0 or paddr >= self.nblocks:
            return b""
        return _rd(self.r, self.off + paddr * self.bs, self.bs, self.issues)

    def _obj(self, paddr, types, strict, oid=None, maxxid=None):
        """Objet à l'adresse physique `paddr` dont le type est dans `types` (None si invalide).
        Hors mode strict, une somme Fletcher-64 fausse est notée mais l'objet est gardé."""
        b = self._block(paddr)
        if len(b) < self.bs:
            return None
        o_oid, o_xid, o_type = struct.unpack_from("<QQI", b, 8)
        if o_type & OBJ_TYPE_MASK not in types:
            return None
        if not obj_ok(b):
            if strict:
                return None
            self.issues.add("cksum", "objet APFS à somme Fletcher-64 invalide (lu quand même)",
                            "objets APFS à somme Fletcher-64 invalide (lus quand même)", "bloc %d" % paddr)
        if strict and ((oid is not None and o_oid != oid) or (maxxid is not None and o_xid > maxxid)):
            return None
        return b

    def _checkpoint(self):
        """Superbloc du checkpoint valide le plus récent (zone des descripteurs), et les plus anciens."""
        b0 = self._block_at0()
        desc_blocks, desc_base = struct.unpack_from("<IQ", b0, 0x68)[0] & 0x7FFFFFFF, struct.unpack_from("<Q", b0, 0x70)[0]
        cands = []
        if struct.unpack_from("<I", b0, 0x68)[0] & 0x80000000:
            self.issues.add("xp", "zone des checkpoints APFS non contiguë : superbloc du bloc 0 utilisé")
        else:
            for i in range(min(desc_blocks, MAX_DESC)):
                b = self._block(desc_base + i)
                if len(b) >= 0x500 and b[32:36] == NX_MAGIC and struct.unpack_from("<I", b, 24)[0] & OBJ_TYPE_MASK == T_NX \
                        and obj_ok(b):
                    cands.append(b)
        if obj_ok(b0):
            cands.append(b0)
        elif not cands:
            self.issues.add("sb", "superbloc APFS du bloc 0 à somme invalide (lu quand même)")
            cands.append(b0)
        parsed, seen = [], set()
        for b in cands:
            s = self._parse_nx(b)
            if s and s["xid"] not in seen:
                seen.add(s["xid"])
                parsed.append(s)
        parsed.sort(key=lambda s: -s["xid"])
        if not parsed:
            raise ValueError("superbloc APFS illisible")
        for i, s in enumerate(parsed):
            if self._obj(s["omap"], (T_OMAP,), True) is not None:
                if i:
                    self.issues.add("xp_old", "dernier checkpoint APFS inutilisable : checkpoint précédent utilisé",
                                    where="xid %d" % parsed[0]["xid"])
                return s, parsed[i + 1:]
        self.issues.add("omap", "object map du conteneur APFS à somme invalide (lue quand même)")
        return parsed[0], parsed[1:]

    def _block_at0(self):
        b = _rd(self.r, self.off, self.bs, self.issues)
        if len(b) < self.bs:
            raise ValueError("superbloc APFS tronqué")
        return b

    def _parse_nx(self, b):
        if b[32:36] != NX_MAGIC or struct.unpack_from("<I", b, 36)[0] != self.bs:
            return None
        xid = struct.unpack_from("<Q", b, 16)[0]
        omap = struct.unpack_from("<Q", b, 0xA0)[0]
        nmax = min(struct.unpack_from("<I", b, 0xB4)[0] or 100, 100)
        fs = [x for x in struct.unpack_from("<%dQ" % nmax, b, 0xB8) if x]
        return {"xid": xid, "omap": omap, "fs_oids": fs}

    # ---------------------------------------------------------------- B-trees
    def _parse_node(self, b, info=None):
        """(niveau, feuille, [(clé, valeur|None)]) ; info = (taille clé, taille valeur) des arbres fixes."""
        flags, level, nkeys = struct.unpack_from("<HHI", b, 32)
        toff, tlen = struct.unpack_from("<HH", b, 40)
        leaf = bool(flags & BTN_LEAF)
        if leaf != (level == 0) or level > MAX_DEPTH:
            raise ValueError("nœud APFS incohérent")
        toc = 56 + toff
        kstart = toc + tlen
        vend = self.bs - (40 if flags & BTN_ROOT else 0)
        fixed = flags & BTN_FIXED
        esz = 4 if fixed else 8
        if nkeys * esz > tlen or kstart > vend:
            raise ValueError("table des clés APFS incohérente")
        if fixed:
            if flags & BTN_ROOT:
                info = struct.unpack_from("<II", b, self.bs - 32)
            ks, vs = info or (16, 16)
            if not leaf:
                vs = 8
        items = []
        for i in range(nkeys):
            if fixed:
                ko, vo = struct.unpack_from("<HH", b, toc + 4 * i)
                kl, vl = ks, vs
            else:
                ko, kl, vo, vl = struct.unpack_from("<HHHH", b, toc + 8 * i)
            if kstart + ko + kl > vend:
                raise ValueError("clé APFS hors du nœud")
            k = b[kstart + ko:kstart + ko + kl]
            if vo == 0xFFFF:
                v = None
            else:
                if vend - vo < kstart or vend - vo + vl > vend:
                    raise ValueError("valeur APFS hors du nœud")
                v = b[vend - vo:vend - vo + vl]
            items.append((k, v))
        return level, leaf, items, (info if fixed else None)

    def _leaves(self, root, omap, xid, strict, skip=None, seen=None, expect_type=(T_BTREE, T_NODE)):
        """Génère (adresse, [(clé, valeur)]) pour chaque feuille de l'arbre. omap None : arbre physique.
        skip : feuilles déjà lues ailleurs (non relues) ; seen : reçoit toutes les adresses de nœuds visités."""
        stack, count = [(root, 0, None)], 0
        visited = set()
        while stack:
            if self.stop and self.stop():
                return
            ref, depth, info = stack.pop()
            if depth > MAX_DEPTH:
                self.issues.add("prof", "B-tree APFS trop profond (coupé)")
                continue
            paddr = ref if omap is None else omap.resolve(ref, xid)
            if not paddr or paddr in visited:
                if not strict and not paddr:
                    self.issues.add("oid", "nœud APFS introuvable dans l'object map",
                                    "nœuds APFS introuvables dans l'object map", "oid %d" % ref)
                continue
            visited.add(paddr)
            if seen is not None:
                seen.add(paddr)
            count += 1
            if count > MAX_NODES:
                self.issues.add("limite", "parcours APFS arrêté (trop de nœuds)", where=str(MAX_NODES))
                return
            cached = self._index_cache.get(paddr)
            if cached is not None:                   # nœud d'index déjà lu : ses enfants peuvent avoir changé
                for c in reversed(cached[0]):
                    stack.append((c, depth + 1, cached[1]))
                continue
            if skip is not None and paddr in skip:   # feuille déjà lue dans un arbre plus récent
                continue
            b = self._obj(paddr, expect_type, strict, oid=ref, maxxid=xid if omap is not None else None)
            if b is None:
                if not strict:
                    self.issues.add("noeud", "nœud APFS illisible", "nœuds APFS illisibles", "bloc %d" % paddr)
                continue
            try:
                level, leaf, items, info2 = self._parse_node(b, info)
            except _ERR as e:
                if not strict:
                    self.issues.add("noeud", "nœud APFS illisible", "nœuds APFS illisibles", "bloc %d" % paddr, str(e))
                continue
            if leaf:
                yield paddr, items
            else:
                kids = [struct.unpack_from("<Q", v, 0)[0] for _k, v in items if v is not None and len(v) >= 8]
                if len(self._index_cache) < 200000:
                    self._index_cache[paddr] = (kids, info2)
                for c in reversed(kids):
                    stack.append((c, depth + 1, info2))

    def _omap(self, paddr, strict, maxxid=None):
        """Object map à l'adresse physique `paddr` (feuilles mises en cache : partagées entre versions)."""
        b = self._obj(paddr, (T_OMAP,), strict, oid=paddr if strict else None, maxxid=maxxid)
        if b is None:
            return None
        tree = struct.unpack_from("<Q", b, 0x30)[0]
        entries = []
        seen = None if strict else self.live_nodes
        for leaf, items in self._leaves(tree, None, None, strict, seen=seen):
            got = self._leaf_cache.get(leaf)
            if got is None:
                got = []
                for k, v in items:
                    if v is None or len(k) < 16 or len(v) < 16:
                        continue
                    oid, xid = struct.unpack_from("<QQ", k, 0)
                    flags, _sz, pa = struct.unpack_from("<IIQ", v, 0)
                    got.append((oid, xid, flags, pa))
                if len(self._leaf_cache) < 100000:
                    self._leaf_cache[leaf] = got
            entries += got
        return _Omap(entries)

    def _volume(self, cmap, oid, xid, idx, strict):
        paddr = cmap.resolve(oid, xid)
        if not paddr:
            return None
        b = self._obj(paddr, (T_FS,), strict, oid=oid, maxxid=xid if strict else None)
        if b is None or b[32:36] != APSB_MAGIC:
            return None
        if not strict:
            self.live_nodes.add(paddr)
        incompat = struct.unpack_from("<Q", b, 0x38)[0]
        fs_flags = struct.unpack_from("<Q", b, 0x108)[0]
        name = _clean(_cstr(b[0x2C0:0x3C0])) or "volume%d" % idx
        v = _Vol(idx=idx, oid=oid, paddr=paddr, name=name, incompat=incompat, xid=xid,
                 encrypted=not fs_flags & APFS_FS_UNENCRYPTED,
                 root_type=struct.unpack_from("<I", b, 0x74)[0], snap_type=struct.unpack_from("<I", b, 0x7C)[0],
                 omap_paddr=struct.unpack_from("<Q", b, 0x80)[0], root_oid=struct.unpack_from("<Q", b, 0x88)[0],
                 snap_oid=struct.unpack_from("<Q", b, 0x98)[0], uuid=bytes(b[0xF0:0x100]),
                 fext_oid=struct.unpack_from("<Q", b, 0x408)[0] if len(b) >= 0x410 else 0,
                 hashed=bool(incompat & (INCOMPAT_CASE_INSENSITIVE | INCOMPAT_NORM_INSENSITIVE)),
                 insensitive=bool(incompat & INCOMPAT_CASE_INSENSITIVE), snaps=[], omap=None)
        return v

    def _vol_omap(self, v):
        if v.omap is None:
            v.omap = self._omap(v.omap_paddr, strict=False)
            if v.omap is None:
                self.issues.add("vomap", "object map de volume APFS illisible", "object maps de volume APFS illisibles", v.name)
                v.omap = _Omap([])
        return v.omap

    def _snapshots(self, v):
        """Instantanés du volume : [{nom, xid, date, sblock}] (arbre des métadonnées d'instantanés)."""
        out = []
        if not v.snap_oid:
            return out
        try:
            omap = None if v.snap_type & OBJ_PHYSICAL else self._vol_omap(v)
            for _leaf, items in self._leaves(v.snap_oid, omap, v.xid, False, seen=self.live_nodes):
                for k, val in items:
                    if val is None or len(k) < 8 or len(val) < 50:
                        continue
                    hdr = struct.unpack_from("<Q", k, 0)[0]
                    if hdr >> 60 != J_SNAP:
                        continue
                    _er, sblock, created = struct.unpack_from("<QQQ", val, 0)
                    nl = struct.unpack_from("<H", val, 48)[0]
                    out.append({"nom": _cstr(val[50:50 + nl]) or "sans_nom", "xid": hdr & OBJ_ID_MASK,
                                "date": _ts(created), "sblock": sblock})
        except _ERR as e:
            self.issues.add("snap", "liste des instantanés APFS illisible", where=v.name, reason=str(e))
        return out

    # ---------------------------------------------------------------- arbres de fichiers
    def _collect(self, v, omap, xid, root_oid, strict, skip=None, seen=None, tree=None):
        tree = tree if tree is not None else _Tree(v.insensitive)
        physical = v.root_type & OBJ_PHYSICAL
        for _leaf, items in self._leaves(root_oid, None if physical else omap, xid, strict, skip=skip, seen=seen):
            for k, val in items:
                try:
                    tree.add(k, val)
                except _ERR:
                    if not strict:
                        self.issues.add("rec", "enregistrement APFS illisible", "enregistrements APFS illisibles", v.name)
            if tree.full:
                self.issues.add("limite_rec", "arbre APFS trop grand : lecture coupée", where=v.name)
                break
        return tree

    def _fext(self, v, tree):
        """Volumes scellés : extents des fichiers dans l'arbre « fext » (physique, clés fixes)."""
        if not (v.incompat & INCOMPAT_SEALED and v.fext_oid):
            return
        for _leaf, items in self._leaves(v.fext_oid, None, None, False, seen=self.live_nodes):
            for k, val in items:
                if val is None or len(k) < 16 or len(val) < 16:
                    continue
                priv, log = struct.unpack_from("<QQ", k, 0)
                lf, phys = struct.unpack_from("<QQ", val, 0)
                tree.extents.setdefault(priv, []).append((log, lf & ((1 << 56) - 1), phys))

    def _runs(self, exts, size, problems, regs):
        """[(octet | None, longueur)] couvrant `size` octets à partir d'extents (logique, longueur, bloc)."""
        runs, pos = [], 0
        for log, ln, phys in sorted(exts):
            if pos >= size:
                break
            if log < pos:
                problems.append("extents qui se chevauchent")
                continue
            if log > pos:
                runs.append((None, min(log, size) - pos))
                pos = min(log, size)
                if pos >= size:
                    break
            k = min(ln, size - pos)
            if k <= 0:
                continue
            if phys == 0:
                runs.append((None, k))
            elif phys + (k + self.bs - 1) // self.bs > self.nblocks:
                problems.append("extent hors du conteneur")
                runs.append((None, k))
            else:
                runs.append((self.off + phys * self.bs, k))
                regs.append((phys, (ln + self.bs - 1) // self.bs))
            pos += k
        if pos < size:
            if not exts:
                problems.append("aucun extent")
            runs.append((None, size - pos))
        merged = []
        for o, k in runs:
            if merged and merged[-1][0] is None and o is None:
                merged[-1] = (None, merged[-1][1] + k)
            elif merged and o is not None and merged[-1][0] is not None and merged[-1][0] + merged[-1][1] == o:
                merged[-1] = (merged[-1][0], merged[-1][1] + k)
            else:
                merged.append((o, k))
        return merged

    def _entry(self, tree, ino_id, ino, path, deleted, lookup=None):
        """Entrée de fichier ; lookup(oid) -> (extents, xattrs) pour un ancien arbre (repli sur l'arbre courant)."""
        problems, regs, note = [], [], []
        xattrs = tree.xattrs.get(ino_id) or (lookup(ino_id)[1] if lookup else {}) or {}
        priv = ino["priv"] or ino_id
        exts = tree.extents.get(priv) or (lookup(priv)[0] if lookup else []) or []
        size = ino["size"]
        e = {"path": path, "deleted": deleted, "mtime": _ts(ino["mtime"]), "atime": _ts(ino["atime"]),
             "ctime": _ts(ino["ctime"]), "crtime": _ts(ino["crtime"]), "inode": ino_id}
        cap = max(self.nblocks * self.bs, _size_of(self.r)) * 4 + (1 << 30)
        dec = xattrs.get(DECMPFS)
        if ino["bsd"] & UF_COMPRESSED and dec is not None:
            self._compressed(e, tree, ino_id, xattrs, dec, problems, regs, lookup)
        else:
            if size > cap:
                self.issues.add("taille", "fichier APFS de taille incohérente", "fichiers APFS de taille incohérente", path, str(size))
                size = 0
                problems.append("taille incohérente")
            e["size"] = size
            e["runs"] = self._runs(exts, size, problems, regs) if size else []
        if ino["nlink"] > 1:
            note.append("lien physique (%d noms)" % ino["nlink"])
        others = sorted(n for n in xattrs if n not in (DECMPFS, RSRC))
        if others:
            e["xattrs"] = others
        e["_regs"] = regs
        e["_problems"] = problems
        e["_note"] = note
        return e

    def _compressed(self, e, tree, ino_id, xattrs, dec, problems, regs, lookup):
        flags, data = dec
        if flags & XATTR_STREAM:
            data = self._xattr_stream(tree, data, problems, regs, lookup, limit=1 << 20)
        if len(data) < 16 or data[:4] != b"fpmc":
            problems.append("en-tête decmpfs invalide")
            e["size"], e["data"] = 0, b""
            return
        ctype, usize = struct.unpack_from("<IQ", data, 4)
        cap = max(self.nblocks * self.bs, _size_of(self.r)) * 64 + (1 << 30)
        if usize > cap:
            problems.append("taille decmpfs incohérente")
            e["size"], e["data"] = 0, b""
            return
        e["size"] = usize
        e["compression"] = COMP_NAMES.get(ctype, str(ctype))
        payload = bytes(data[16:])
        if ctype in (1, 3, 7):
            e["stream"] = self._inline_stream(ctype, payload, usize)
        elif ctype in (4, 8):
            rf = xattrs.get(RSRC)
            if rf is None:
                problems.append("fourchette de ressources absente")
                e["data"] = b""
                return
            rflags, rdata = rf
            if rflags & XATTR_STREAM:
                if len(rdata) < 16:
                    problems.append("fourchette de ressources illisible")
                    e["data"] = b""
                    return
                xoid, rsize = struct.unpack_from("<QQ", rdata, 0)
                exts = tree.extents.get(xoid) or (lookup(xoid)[0] if lookup else []) or []
                src = _RunReader(self.r, self._runs(exts, rsize, problems, regs), self.issues)
            else:
                rsize = len(rdata)
                src = _Bytes(rdata)
            e["stream"] = self._rsrc_stream(ctype, src, rsize, usize)
        else:
            problems.append("compression %s non décodée : contenu non écrit" % COMP_NAMES.get(ctype, ctype))
            e["data"] = b""
            self.issues.add("comp", "fichier APFS compressé dans un format non pris en charge (non écrit)",
                            "fichiers APFS compressés dans un format non pris en charge (non écrits)",
                            e["path"], COMP_NAMES.get(ctype, str(ctype)))

    def _xattr_stream(self, tree, data, problems, regs, lookup, limit):
        if len(data) < 16:
            return b""
        xoid, xsize = struct.unpack_from("<QQ", data, 0)
        exts = tree.extents.get(xoid) or (lookup(xoid)[0] if lookup else []) or []
        n = min(xsize, limit)
        return _RunReader(self.r, self._runs(exts, n, problems, regs), self.issues).read(0, n)

    def _inline_stream(self, ctype, payload, usize):
        def gen(issues=None):
            iss = issues if issues is not None else self.issues
            try:
                if ctype == 1 or not payload:
                    out = payload
                elif ctype == 3:
                    out = payload[1:] if payload[0] & 0x0F == 0x0F else _zlib(payload, usize)
                else:
                    out = payload[1:] if payload[0] == 0x06 else lzvn_decode(payload, usize)
            except _ERR as ex:
                iss.add("decomp", "données compressées APFS illisibles (remplacées par des zéros)",
                        "données compressées APFS illisibles (remplacées par des zéros)", reason=str(ex))
                out = b""
            yield bytes(out[:usize]).ljust(usize, b"\0")
        return gen

    def _rsrc_stream(self, ctype, src, rsize, usize):
        def blocks():
            """[(position, longueur)] des blocs compressés dans la fourchette de ressources."""
            if ctype == 4:
                hdr = src.read(0, 16)
                doff = struct.unpack_from(">I", hdr, 0)[0]
                base = doff + 4
                nb = struct.unpack_from("<I", src.read(base, 4), 0)[0]
                if nb > usize // DECMPFS_BLOCK + 2 or base + 4 + 8 * nb > rsize:
                    raise ValueError("table de blocs zlib incohérente")
                tab = src.read(base + 4, 8 * nb)
                return [(base + o, ln) for o, ln in struct.iter_unpack("<II", tab)]
            first = struct.unpack_from("<I", src.read(0, 4), 0)[0]
            nb = first // 4 - 1
            if first % 4 or nb < 0 or nb > usize // DECMPFS_BLOCK + 2 or first > rsize:
                raise ValueError("table de blocs LZVN incohérente")
            offs = struct.unpack_from("<%dI" % (nb + 1), src.read(0, first), 0)
            return [(offs[i], offs[i + 1] - offs[i]) for i in range(nb)]

        def gen(issues=None):
            iss = issues if issues is not None else self.issues
            done = 0
            try:
                tab = blocks()
            except _ERR as ex:
                iss.add("decomp", "données compressées APFS illisibles (remplacées par des zéros)",
                        "données compressées APFS illisibles (remplacées par des zéros)", reason=str(ex))
                tab = []
            for off, ln in tab:
                if done >= usize:
                    break
                want = min(DECMPFS_BLOCK, usize - done)
                try:
                    if ln <= 0 or ln > MAX_CHUNK or off < 0 or off + ln > rsize:
                        raise ValueError("bloc compressé hors de la fourchette")
                    raw = src.read(off, ln)
                    if ctype == 4:
                        out = raw[1:] if raw[:1] == b"\xff" else _zlib(raw, want)
                    else:
                        out = raw[1:] if raw[:1] == b"\x06" else lzvn_decode(raw, want)
                except _ERR as ex:
                    iss.add("decomp", "données compressées APFS illisibles (remplacées par des zéros)",
                            "données compressées APFS illisibles (remplacées par des zéros)", reason=str(ex))
                    out = b""
                out = bytes(out[:want]).ljust(want, b"\0")
                done += len(out)
                yield out
            while done < usize:
                k = min(1 << 20, usize - done)
                yield bytes(k)
                done += k
        return gen

    # ---------------------------------------------------------------- parcours
    def walk(self, include_live=False, include_old=True):
        """Fichiers du conteneur. include_live : fichiers actuels ; include_old : fichiers supprimés retrouvés
        dans les anciens arbres (instantanés, anciennes versions, anciens checkpoints)."""
        multi = len(self.volumes) > 1
        out, lives = [], []
        for v in self.volumes:
            omap = self._vol_omap(v)
            tree = self._collect(v, omap, v.xid, v.root_oid, False, seen=self.live_nodes)
            self._fext(v, tree)
            if tree.hash_bad:
                self.issues.add("hash", "nom APFS dont le hachage ne correspond pas",
                                "noms APFS dont le hachage ne correspond pas", v.name,
                                "%d sur %d contrôlés" % (tree.hash_bad, tree.hash_checked))
            lives.append(tree)
            prefix = v.name if multi else ""
            if include_live:
                out += self._live_entries(v, tree, prefix)
        if include_old and not (self.stop and self.stop()):
            iv = self._live_intervals(lives)
            for v, tree in zip(self.volumes, lives):
                out += self._old_entries(v, tree, v.name if multi else "", iv)
        return [self._finish(e) for e in out]

    def list_files(self):
        return self.walk(include_live=True)

    def _finish(self, e):
        st = e.pop("_status", "intact")
        problems, note = e.pop("_problems", []), e.pop("_note", [])
        e.pop("_regs", None)
        if problems:
            st = "partiel"
            note.append("; ".join(sorted(set(problems))))
        e["status"], e["note"] = st, " ; ".join(note)
        if e.get("runs") is None and e.get("data") is None and e.get("stream") is None:
            e["runs"] = []
        return e

    def _live_entries(self, v, tree, prefix):
        out = []
        stack, done = [(ROOT_DIR, prefix, 0)], set()
        while stack:
            if self.stop and self.stop():
                break
            d, path, depth = stack.pop()
            if d in done or depth > 256:
                continue
            done.add(d)
            for name, child, dtype in tree.drecs.get(d, ()):
                p = (path + "/" + _clean(name)) if path else _clean(name)
                ino = tree.inodes.get(child)
                if dtype == 0 and ino is not None:
                    dtype = DT_DIR if ino["mode"] & S_IFMT == S_IFDIR else (DT_REG if ino["mode"] & S_IFMT == S_IFREG else 0)
                if dtype == DT_DIR:
                    stack.append((child, p, depth + 1))
                elif dtype == DT_REG:
                    if len(out) >= MAX_FILES:
                        self.issues.add("limite_f", "parcours APFS arrêté (trop de fichiers)", where=str(MAX_FILES))
                        return out
                    if ino is None:
                        self.issues.add("inode", "fichier APFS sans inode lisible", "fichiers APFS sans inode lisible", p)
                        continue
                    try:
                        out.append(self._entry(tree, child, ino, p, False))
                    except _ERR as ex:
                        self.issues.add("fichier", "fichier APFS illisible", "fichiers APFS illisibles", p, str(ex))
        return out

    def _live_intervals(self, lives):
        """Blocs utilisés par l'arbre courant : extents des fichiers et nœuds de métadonnées."""
        spans = []
        for tree in lives:
            for exts in tree.extents.values():
                for _log, ln, phys in exts:
                    if phys:
                        spans.append((phys, phys + max(1, (ln + self.bs - 1) // self.bs)))
        spans += [(p, p + 1) for p in self.live_nodes]
        spans.sort()
        merged = []
        for a, b in spans:
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        return [m[0] for m in merged], [m[1] for m in merged]

    @staticmethod
    def _overlaps(iv, regs):
        """Un des blocs est-il utilisé par l'arbre courant ? (un clone encore vivant compte aussi : « ? »)"""
        a_list, b_list = iv
        for phys, n in regs:
            i = bisect.bisect_right(a_list, phys + n - 1) - 1
            if i >= 0 and b_list[i] > phys:
                return True
        return False

    def _generations(self, v):
        """Anciens arbres du volume, du plus récent au plus ancien, sans doublon de racine."""
        gens = []
        omap = self._vol_omap(v)
        cur = omap.resolve(v.root_oid, v.xid)
        for s in v.snaps:
            root = v.root_oid
            b = self._obj(s["sblock"], (T_FS,), True) if s.get("sblock") else None
            if b is not None and b[32:36] == APSB_MAGIC:
                root = struct.unpack_from("<Q", b, 0x88)[0]
            gens.append(_Gen(s["xid"], omap, root, "instantané « %s »" % s["nom"], True))
        for x in omap.versions(v.root_oid):
            if x < v.xid:
                gens.append(_Gen(x, omap, v.root_oid, "ancienne version de l'object map, xid %d" % x, False))
        for sb in self.older:
            try:
                cmap = self._omap(sb["omap"], strict=True, maxxid=sb["xid"])
                if cmap is None:
                    continue
                oid = v.oid if v.idx >= len(sb["fs_oids"]) else sb["fs_oids"][v.idx]
                ov = self._volume(cmap, oid, sb["xid"], v.idx, strict=True)
                if ov is None or ov.uuid != v.uuid or ov.encrypted:
                    continue
                vom = self._omap(ov.omap_paddr, strict=True, maxxid=sb["xid"])
                if vom is not None:
                    gens.append(_Gen(sb["xid"], vom, ov.root_oid, "ancien checkpoint, xid %d" % sb["xid"], False))
            except _ERR:
                continue
        gens.sort(key=lambda g: (-g.xid, not g.protected))
        out, roots = [], {cur}
        for g in gens:
            r = g.omap.resolve(g.root_oid, g.xid) if not v.root_type & OBJ_PHYSICAL else g.root_oid
            if not r or r in roots:
                continue
            roots.add(r)
            out.append(g)
            if len(out) >= MAX_GENS:
                break
        return out

    def _old_entries(self, v, live, prefix, iv):
        gens = self._generations(v)
        if not gens:
            return []
        seen_leaves = set(self.live_nodes)
        found = []                                   # [(gen, tree)] : feuilles propres de chaque ancien arbre
        for g in gens:
            if self.stop and self.stop():
                break
            nodes = set()
            t = self._collect(v, g.omap, g.xid, g.root_oid, True, skip=seen_leaves, seen=nodes)
            seen_leaves |= nodes
            found.append((g, t))

        def lookup(oid):
            for _g, t in found:
                if oid in t.extents or oid in t.xattrs:
                    return t.extents.get(oid, []), t.xattrs.get(oid, {})
            return live.extents.get(oid, []), live.xattrs.get(oid, {})

        def any_inode(i):
            if i in live.inodes:
                return live.inodes[i]
            for _g, t in found:
                if i in t.inodes:
                    return t.inodes[i]
            return None

        names = {}                                   # enfant -> nom, d'après les entrées de répertoire anciennes
        for _g, t in found:
            for _parent, lst in t.drecs.items():
                for name, child, _dt in lst:
                    names.setdefault(child, name)
        memo = {ROOT_DIR: prefix}

        def dir_path(d, depth=0):
            if d in memo:
                return memo[d]
            ino = any_inode(d)
            if ino is None or depth > 256 or d < ROOT_DIR:
                p = "/".join(x for x in (prefix, "_orphelins") if x)
            else:
                parent = dir_path(ino["parent"], depth + 1)
                nm = _clean(ino["name"] or names.get(d) or "dossier_%d" % d)
                p = (parent + "/" + nm) if parent else nm
            memo[d] = p
            return p

        out, done = [], set()
        for g, t in found:
            for ino_id, ino in t.inodes.items():
                if ino_id in live.inodes or ino_id in done or ino_id < 16 or ino["mode"] & S_IFMT != S_IFREG:
                    continue
                done.add(ino_id)
                if len(out) >= MAX_FILES:
                    return out
                parent = dir_path(ino["parent"])
                nm = _clean(ino["name"] or names.get(ino_id) or "inode_%d" % ino_id)
                path = (parent + "/" + nm) if parent else nm
                try:
                    e = self._entry(t, ino_id, ino, path, True, lookup)
                except _ERR as ex:
                    self.issues.add("fichier", "fichier APFS illisible", "fichiers APFS illisibles", path, str(ex))
                    continue
                note = ["supprimé (%s)" % g.label]
                if self._overlaps(iv, e["_regs"]):
                    e["_status"] = "écrasé ?"
                    note.append("des blocs sont réutilisés par l'arbre courant")
                else:
                    e["_status"] = "intact" if g.protected else "probable"
                    if not g.protected:
                        note.append("blocs libérés depuis : données non garanties")
                e["_note"] = note + e["_note"]
                out.append(e)
        return out

    # ---------------------------------------------------------------- informations
    def info(self):
        return {"systeme": "APFS", "xid": self.xid, "volumes": [v.name for v in self.volumes],
                "chiffres": list(self.encrypted), "instantanes": list(self.snapshots)}


class _Bytes:
    def __init__(self, b):
        self.b = b

    def read(self, off, n):
        return self.b[off:off + n]


def _enregistrer():
    from turbo import fs_detect, fs_vue
    fs_detect.enregistrer("apfs", fs_vue.ouvrir_avec(ApfsVolume))


_enregistrer()
