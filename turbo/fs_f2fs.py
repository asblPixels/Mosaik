"""Lecteur F2FS en lecture seule (Python pur) : téléphones Android, cartes SD, clés « flash ».

Structures lues (disposition du noyau Linux, include/linux/f2fs_fs.h) :
  - superbloc (deux copies, à 1024 octets du début de chaque copie) ;
  - checkpoint : deux paquets, on garde le plus récent dont l'en-tête et le pied concordent ;
    journaux NAT / SIT du résumé compact (modifications pas encore écrites dans les tables) ;
  - NAT (nid → adresse du bloc, deux copies alternées) et SIT (blocs valides par segment) ;
  - SSA (résumés de segments : à qui appartient chaque bloc) ;
  - nœuds : inodes (données « en ligne », étendues d'attributs, xattr en ligne), nœuds directs,
    indirects, double indirects ; répertoires (blocs de dentries et dentries « en ligne »).

Récupération des fichiers supprimés (walk) :
  1. entrées de répertoire dont le bit est tombé mais dont le contenu est resté dans le bloc ;
  2. inodes supprimés retrouvés dans les segments de nœuds (SSA) : F2FS écrit en journal, l'ancienne
     version de l'inode et ses nœuds d'adresses restent sur le support tant que le segment n'est pas
     réutilisé ; on retient la version la plus récente qui porte encore des données ;
  3. avant d'extraire, chaque bloc est confronté à la SIT (réattribué ?) et au SSA (autre propriétaire ?).

Limites : fichiers chiffrés (FBE) et compressés ignorés (comptés dans le journal) ; SSA « packed »
non géré. Aucune écriture, jamais.

Chaque entrée renvoyée : {path, size, deleted, status, runs=[(octet|None, longueur)], data, mtime, note}
(même contrat que turbo.fs_undelete ; `None` = zone creuse, lue comme des zéros).
"""
import struct
import zlib

from turbo.dense_logger import Issues
from turbo.fs_undelete import _rd, _size_of

MODULE = "UNDEL"
F2FS_MAGIC = 0xF2F52010
SUPER_OFFSET = 1024
NULL_ADDR, NEW_ADDR, COMPRESS_ADDR = 0, 0xFFFFFFFF, 0xFFFFFFFE
F2FS_NAME_LEN = 255
MAX_DIR_ENTRIES = 200000
MAX_RUNS = 1 << 20
MAX_NODE_BLOCKS = 1 << 23            # plafond de blocs de nœuds lus lors du balayage des segments
MAX_DIR_BLOCKS = 1 << 16

# i_inline
INLINE_XATTR, INLINE_DATA, INLINE_DENTRY, DATA_EXIST, EXTRA_ATTR = 0x01, 0x02, 0x04, 0x08, 0x20
# i_advise
ADVISE_ENCRYPT = 0x04
# fonctionnalités du superbloc
FEAT_ENCRYPT, FEAT_FLEX_XATTR, FEAT_COMPRESSION, FEAT_PACKED_SSA = 0x1, 0x40, 0x2000, 0x10000
FEAT_SB_CHKSUM = 0x800
# drapeaux du checkpoint
CP_LARGE_NAT_BITMAP, CP_COMPACT_SUM = 0x400, 0x4
F2FS_COMPR_FL = 0x4

S_IFMT, S_IFREG, S_IFDIR = 0xF000, 0x8000, 0x4000
FT_REG, FT_DIR = 1, 2

_SB_HEAD = struct.Struct("<IHHIIIIIII")          # magic … checksum_offset (36 octets)
_SB_GEOM = struct.Struct("<QIIIIIIIIIIIIIII")    # block_count … meta_ino (offset 36)
_FOOTER = struct.Struct("<IIIQI")
_DENT = struct.Struct("<IIHB")


def crc32_le(seed, data):
    """CRC32 du noyau (crc32_le : ni inversion initiale ni finale) — somme de contrôle de F2FS."""
    return (~zlib.crc32(data, (~seed) & 0xFFFFFFFF)) & 0xFFFFFFFF


def _bit_msb(buf, nr):
    """Bitmap NAT/SIT du checkpoint : bit de poids fort en premier (f2fs_test_bit)."""
    i = nr >> 3
    return bool(i < len(buf) and buf[i] & (0x80 >> (nr & 7)))


def _bit_le(buf, nr):
    """Bitmap des répertoires : bit de poids faible en premier (test_bit_le)."""
    i = nr >> 3
    return bool(i < len(buf) and buf[i] >> (nr & 7) & 1)


def _plausible_name(raw):
    if not raw or len(raw) > F2FS_NAME_LEN or b"\0" in raw or b"/" in raw:
        return False
    try:
        s = raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return not any(ord(c) < 32 or ord(c) == 127 for c in s)


def _name_str(raw):
    return raw.decode("utf-8", "replace").replace("�", "_")


def probe(reader, offset=0):
    """Superbloc F2FS plausible à `offset` ? Renvoie (taille_en_octets, étiquette) ou None."""
    b = _rd(reader, offset + SUPER_OFFSET, 1280)
    if len(b) < 160 or struct.unpack_from("<I", b, 0)[0] != F2FS_MAGIC:
        return None
    log_bs, log_bps = struct.unpack_from("<II", b, 16)[0], struct.unpack_from("<I", b, 20)[0]
    if not 12 <= log_bs <= 16 or log_bps != 9:
        return None
    blocks = struct.unpack_from("<Q", b, 36)[0]
    if not blocks:
        return None
    label = b[124:124 + 1024].decode("utf-16-le", "replace").split("\0")[0] if len(b) >= 1148 else ""
    return blocks << log_bs, label


class F2fsVolume:
    kind = "F2FS"

    def __init__(self, reader, offset=0, issues=None, deep=True, keep_encrypted=False):
        self.r, self.off = reader, offset
        self.issues = issues if issues is not None else Issues(MODULE)
        self.deep = deep
        self.keep_encrypted = keep_encrypted
        self._nat_cache, self._sit_cache, self._ssa_cache = {}, {}, {}
        self._stale = None                   # index des nœuds anciens, construit à la demande
        self._load_super()
        self._load_checkpoint()
        self._load_journals()

    # ------------------------------------------------------------------ lecture bas niveau

    def _blk(self, addr, count=1):
        if addr < 0 or addr >= self.total_blocks:
            return b""
        return _rd(self.r, self.off + addr * self.bs, self.bs * count, self.issues)

    # ------------------------------------------------------------------ superbloc

    def _load_super(self):
        last = "superbloc F2FS absent"
        for copy in (0, 1):
            pos = self.off + copy * 4096 + SUPER_OFFSET
            b = _rd(self.r, pos, 3072, self.issues)
            if len(b) < 2184:
                continue
            try:
                self._parse_super(b)
                if copy:
                    self.issues.add("sb_copie", "superbloc principal illisible : copie de secours utilisée",
                                    "superblocs principaux illisibles : copie de secours utilisée", "octet %d" % self.off,
                                    last)
                return
            except ValueError as e:
                last = str(e)
        raise ValueError(last)

    def _parse_super(self, b):
        magic, _maj, _min, lss, lspb, lbs, lbps, sps, spz, cks = _SB_HEAD.unpack_from(b, 0)
        if magic != F2FS_MAGIC:
            raise ValueError("signature F2FS invalide")
        if not 12 <= lbs <= 16 or lbps != 9 or not 9 <= lss <= lbs or lspb != lbs - lss:
            raise ValueError("géométrie F2FS invalide (bloc 2^%d, segment 2^%d blocs)" % (lbs, lbps))
        (blocks, secs, segs, s_ckpt, s_sit, s_nat, s_ssa, s_main, seg0, cp, sit, nat, ssa, main,
         root, node, ) = _SB_GEOM.unpack_from(b, 36)[:16]
        meta = struct.unpack_from("<I", b, 104)[0]
        if not sps or not spz or sps > 1 << 12 or spz > 1 << 12:
            raise ValueError("sections F2FS invalides")
        if not (seg0 <= cp < sit < nat < ssa < main) or not blocks or not s_main:
            raise ValueError("ordre des zones F2FS incohérent (checkpoint/SIT/NAT/SSA/principale)")
        if max(s_ckpt, s_sit, s_nat, s_ssa, s_main, segs) > 1 << 23 or s_ckpt != 2 or s_nat < 2:
            raise ValueError("nombre de segments F2FS invalide")
        bps = 1 << lbps
        if cp + s_ckpt * bps > sit or sit + s_sit * bps > nat or nat + s_nat * bps > ssa or \
                ssa + s_ssa * bps > main or main + s_main * bps > seg0 + segs * bps:
            raise ValueError("zones F2FS qui se chevauchent ou débordent")
        if root < 3 or root == node or root == meta:
            raise ValueError("inode racine F2FS invalide (%d)" % root)
        self.bs, self.bps = 1 << lbs, bps
        self.log_bs = lbs
        self.block_count = blocks
        self.seg0, self.cp_blk, self.sit_blk, self.nat_blk, self.ssa_blk, self.main_blk = seg0, cp, sit, nat, ssa, main
        self.segs_main, self.segs_nat, self.segs_sit = s_main, s_nat, s_sit
        self.root_ino, self.node_ino, self.meta_ino = root, node, meta
        self.feature = struct.unpack_from("<I", b, 2180)[0]
        self.cp_payload = struct.unpack_from("<I", b, 1664)[0]
        self.label = b[124:124 + 1024].decode("utf-16-le", "replace").split("\0")[0]
        self.total_blocks = seg0 + segs * bps
        if self.feature & FEAT_SB_CHKSUM and 0 < cks <= len(b) - 4:
            if crc32_le(F2FS_MAGIC, b[:cks]) != struct.unpack_from("<I", b, cks)[0]:
                self.issues.add("sb_crc", "somme de contrôle du superbloc invalide",
                                "sommes de contrôle de superbloc invalides", "octet %d" % self.off)
        avail = _size_of(self.r)
        if avail:
            need = self.off + self.total_blocks * self.bs
            if need > avail:
                self.issues.add("tronque", "volume tronqué", "volumes tronqués", "octet %d" % self.off,
                                "F2FS : %d octets présents sur %d déclarés" % (max(0, avail - self.off),
                                                                              self.total_blocks * self.bs))
        # constantes dérivées
        self.apb = (self.bs - 24) // 4                       # adresses / nids par bloc de nœud
        self.def_addrs = (self.bs - 360 - 20 - 24) // 4
        self.nat_per_blk = self.bs // 9
        self.sit_per_blk = self.bs // 74
        self.max_nid = (s_nat // 2) * bps * self.nat_per_blk
        self.sum_journal = self.bs - 5 - 512 * 7
        self.packed_ssa = bool(self.feature & FEAT_PACKED_SSA)
        if self.packed_ssa:
            self.issues.add("ssa_packed", "SSA « packed » non géré (propriétaires de blocs non vérifiés)",
                            "volumes SSA « packed » non gérés")

    # ------------------------------------------------------------------ checkpoint

    def _load_checkpoint(self):
        best = None
        for pack in (0, 1):
            start = self.cp_blk + pack * self.bps
            h = self._blk(start)
            if len(h) < self.bs:
                continue
            ver = struct.unpack_from("<Q", h, 0)[0]
            total = struct.unpack_from("<I", h, 136)[0]
            cks = struct.unpack_from("<I", h, 164)[0]
            if not 5 <= total <= self.bps or not 192 <= cks <= self.bs - 4:
                continue
            foot = self._blk(start + total - 1)
            if len(foot) < 8 or struct.unpack_from("<Q", foot, 0)[0] != ver:
                continue                                      # paquet à moitié écrit
            crc_ok = crc32_le(F2FS_MAGIC, h[:cks]) == struct.unpack_from("<I", h, cks)[0]
            key = (crc_ok, ver)
            if best is None or key > best[0]:
                best = (key, start, h)
        if best is None:
            raise ValueError("aucun checkpoint F2FS valide")
        (crc_ok, ver), start, h = best
        if not crc_ok:
            self.issues.add("cp_crc", "somme de contrôle du checkpoint non concordante",
                            "sommes de contrôle de checkpoint non concordantes", "octet %d" % (self.off + start * self.bs))
        self.cp_start, self.cp_ver = start, ver
        (self.cp_flags, self.cp_total, self.cp_start_sum, self.valid_nodes, self.valid_inodes, self.next_free_nid,
         sit_bytes, nat_bytes) = struct.unpack_from("<IIIIIIII", h, 132)
        payload = self.cp_payload
        bm = 192
        if self.cp_flags & CP_LARGE_NAT_BITMAP:
            self.nat_bitmap = h[bm + 4:bm + 4 + nat_bytes]
            self.sit_bitmap = h[bm + 4 + nat_bytes:bm + 4 + nat_bytes + sit_bytes]
        elif payload > 0:
            self.nat_bitmap = h[bm:bm + nat_bytes]
            self.sit_bitmap = self._blk(start + 1)[:sit_bytes]
        else:
            self.sit_bitmap = h[bm:bm + sit_bytes]
            self.nat_bitmap = h[bm + sit_bytes:bm + sit_bytes + nat_bytes]

    def _load_journals(self):
        """Journaux NAT et SIT du résumé de données du checkpoint : entrées plus récentes que les tables."""
        self.nat_journal, self.sit_journal = {}, {}
        if self.packed_ssa:
            return
        base = self.cp_start + self.cp_start_sum
        if self.cp_flags & CP_COMPACT_SUM:
            blk = self._blk(base)
            nat_raw, sit_raw = blk[:self.sum_journal], blk[self.sum_journal:2 * self.sum_journal]
        else:
            j = 512 * 7
            nat_raw = self._blk(base)[j:j + self.sum_journal]
            sit_raw = self._blk(base + 2)[j:j + self.sum_journal]
        if len(nat_raw) >= 2:
            n = min(struct.unpack_from("<H", nat_raw, 0)[0], (len(nat_raw) - 2) // 13)
            for i in range(n):
                nid, ver, ino, addr = struct.unpack_from("<IBII", nat_raw, 2 + 13 * i)
                self.nat_journal[nid] = (ver, ino, addr)
        if len(sit_raw) >= 2:
            n = min(struct.unpack_from("<H", sit_raw, 0)[0], (len(sit_raw) - 2) // 78)
            for i in range(n):
                segno = struct.unpack_from("<I", sit_raw, 2 + 78 * i)[0]
                self.sit_journal[segno] = sit_raw[2 + 78 * i + 4:2 + 78 * i + 4 + 74]

    # ------------------------------------------------------------------ NAT / SIT / SSA

    def _meta_addr(self, base, index, bitmap, flip=False):
        a = base + (index << 1) - (index & (self.bps - 1))
        if _bit_msb(bitmap, index) != flip:
            a += self.bps
        return a

    def _cached(self, cache, key, loader):
        v = cache.get(key)
        if v is None:
            if len(cache) > 512:
                cache.clear()
            v = cache[key] = loader()
        return v

    def _nat_raw(self, nid, flip=False):
        if nid < 0 or nid >= self.max_nid:
            return None
        bi = nid // self.nat_per_blk
        addr = self._meta_addr(self.nat_blk, bi, self.nat_bitmap, flip)
        blk = self._cached(self._nat_cache, addr, lambda: self._blk(addr))
        o = (nid % self.nat_per_blk) * 9
        if len(blk) < o + 9:
            return None
        ver, ino, a = struct.unpack_from("<BII", blk, o)
        return ver, ino, a

    def nat_entry(self, nid):
        """(version, ino, adresse de bloc) : journal d'abord, puis copie courante de la table NAT."""
        if nid in self.nat_journal:
            return self.nat_journal[nid]
        return self._nat_raw(nid)

    def _sit_entry(self, segno):
        if segno in self.sit_journal:
            return self.sit_journal[segno]
        if not 0 <= segno < self.segs_main:
            return None
        bi = segno // self.sit_per_blk
        addr = self._meta_addr(self.sit_blk, bi, self.sit_bitmap)
        blk = self._cached(self._sit_cache, addr, lambda: self._blk(addr))
        o = (segno % self.sit_per_blk) * 74
        return blk[o:o + 74] if len(blk) >= o + 74 else None

    def block_valid(self, addr):
        """Le bloc `addr` appartient-il à un fichier actuel (SIT) ? None si on ne peut pas le savoir."""
        if addr < self.main_blk:
            return None
        segno, bo = divmod(addr - self.main_blk, self.bps)
        e = self._sit_entry(segno)
        if not e:
            return None
        return _bit_msb(e[2:66], bo)                 # valid_map : bit de poids fort en premier

    def _ssa_block(self, segno):
        if self.packed_ssa or not 0 <= segno < self.segs_main:
            return b""
        a = self.ssa_blk + segno
        return self._cached(self._ssa_cache, a, lambda: self._blk(a))

    def _ssa_nid(self, addr):
        segno, bo = divmod(addr - self.main_blk, self.bps)
        s = self._ssa_block(segno)
        if len(s) < (bo + 1) * 7:
            return None
        return struct.unpack_from("<I", s, bo * 7)[0]

    def overwritten(self, addr, owner):
        """Bloc réattribué depuis la suppression ? (SIT : valide aujourd'hui ; SSA : autre propriétaire)."""
        if self.block_valid(addr):
            return True
        s = self._ssa_nid(addr)
        return bool(s and s != owner)

    # ------------------------------------------------------------------ nœuds et inodes

    def _footer(self, blk):
        if len(blk) < self.bs:
            return None
        return _FOOTER.unpack_from(blk, self.bs - 24)

    def node_block(self, nid):
        """Bloc du nœud `nid` d'après la NAT courante, ou None (absent / incohérent)."""
        e = self.nat_entry(nid)
        if not e or e[2] in (NULL_ADDR, NEW_ADDR) or not self.main_blk <= e[2] < self.total_blocks:
            return None
        blk = self._blk(e[2])
        f = self._footer(blk)
        if not f or f[0] != nid:
            self.issues.add("nid_incoherent", "nœud F2FS incohérent avec la NAT", "nœuds F2FS incohérents avec la NAT",
                            "nid %d" % nid)
            return None
        return blk

    def _stale_node_block(self, nid):
        """Ancienne version d'un nœud (supprimé) : autre copie de la NAT, puis index des segments."""
        e = self._nat_raw(nid, flip=True)
        if e and e[2] not in (NULL_ADDR, NEW_ADDR) and self.main_blk <= e[2] < self.total_blocks:
            blk = self._blk(e[2])
            f = self._footer(blk)
            if f and f[0] == nid:
                return blk
        idx = self._stale_index()
        v = idx["nodes"].get(nid)
        if v is not None:
            blk = self._blk(v & 0xFFFFFFFF)
            f = self._footer(blk)
            if f and f[0] == nid:
                return blk
        return None

    def parse_inode(self, blk, nid):
        """Décode un bloc d'inode. None si ce n'est pas un inode plausible de ce numéro."""
        f = self._footer(blk)
        if not f or f[0] != nid or f[1] != nid:
            return None
        mode, adv, inl = struct.unpack_from("<HBB", blk, 0)
        if mode & S_IFMT not in (S_IFREG, S_IFDIR, 0xA000, 0x2000, 0x6000, 0x1000, 0xC000):
            return None
        size, = struct.unpack_from("<Q", blk, 16)
        mtime, = struct.unpack_from("<Q", blk, 48)
        flags, pino, namelen = struct.unpack_from("<III", blk, 80)
        name = blk[92:92 + min(namelen, F2FS_NAME_LEN)]
        extra = 0
        if inl & EXTRA_ATTR:
            extra = struct.unpack_from("<H", blk, 360)[0]
            if extra % 4 or extra > 4 * 64 or extra < 4:
                return None
        if self.feature & FEAT_FLEX_XATTR:
            xattr = struct.unpack_from("<H", blk, 362)[0] if extra else 0
        else:
            xattr = 50 if inl & (INLINE_XATTR | INLINE_DENTRY) else 0
        cur = self.def_addrs - extra // 4
        naddr = cur - xattr
        if naddr < 2 or xattr < 0:
            return None
        base = 360 + extra
        addrs = struct.unpack_from("<%dI" % naddr, blk, base)
        nids = struct.unpack_from("<5I", blk, self.bs - 24 - 20)
        return {"ino": nid, "mode": mode, "advise": adv, "inline": inl, "size": size, "mtime": mtime, "flags": flags,
                "pino": pino, "name": name, "addrs": addrs, "nids": nids, "cp_ver": f[3],
                "inline_off": base + 4, "inline_max": 4 * (naddr - 1), "blk": blk}

    def live_inode(self, ino):
        blk = self.node_block(ino)
        return self.parse_inode(blk, ino) if blk else None

    # ------------------------------------------------------------------ plan d'adresses d'un fichier

    def _iter_map(self, info, nodefn):
        """Génère (adresse, nombre, propriétaire) : adresse 0 avec nombre > 1 = zone creuse en bloc."""
        ino, apb = info["ino"], self.apb
        for a in info["addrs"]:
            yield a, 1, ino
        for slot, nid in enumerate(info["nids"]):
            depth = (0, 0, 1, 1, 2)[slot]
            span = apb ** (depth + 1)
            if not nid or nid >= self.max_nid:
                yield 0, span, ino
                continue
            for item in self._iter_node(nid, depth, nodefn, span):
                yield item

    def _iter_node(self, nid, depth, nodefn, span):
        blk = nodefn(nid)
        if blk is None:
            self.issues.add("noeud_manquant", "nœud d'adresses introuvable", "nœuds d'adresses introuvables", "nid %d" % nid)
            yield 0, span, nid
            return
        vals = struct.unpack_from("<%dI" % self.apb, blk, 0)
        if depth == 0:
            for a in vals:
                yield a, 1, nid
            return
        sub = self.apb ** depth
        for child in vals:
            if not child or child >= self.max_nid:
                yield 0, sub, nid
            else:
                for item in self._iter_node(child, depth - 1, nodefn, sub):
                    yield item

    def _file_runs(self, info, nodefn, check):
        """Plan de lecture d'un fichier : (runs, nb de blocs réattribués, nb d'adresses hors volume, compressé)."""
        size = info["size"]
        nblocks = (size + self.bs - 1) // self.bs
        runs, got, over, bad = [], 0, 0, 0
        lo, hi = self.main_blk, self.main_blk + self.segs_main * self.bps

        def hole(n):
            if runs and runs[-1][0] is None:
                runs[-1][1] += n * self.bs
            else:
                runs.append([None, n * self.bs])

        end_addr = None
        for addr, cnt, owner in self._iter_map(info, nodefn):
            if got >= nblocks or len(runs) > MAX_RUNS:
                break
            take = min(cnt, nblocks - got)
            if addr in (NULL_ADDR, NEW_ADDR):
                hole(take)
                end_addr = None
            elif addr == COMPRESS_ADDR or not lo <= addr < hi:
                if addr != COMPRESS_ADDR:
                    bad += 1
                hole(take)
                end_addr = None
            else:
                if check and self.overwritten(addr, owner):
                    over += 1
                if runs and end_addr == addr and runs[-1][0] is not None:
                    runs[-1][1] += self.bs
                else:
                    runs.append([self.off + addr * self.bs, self.bs])
                end_addr = addr + 1
            got += take
        if got < nblocks:
            hole(nblocks - got)
        total = sum(r[1] for r in runs)
        while runs and total > size:
            cut = min(total - size, runs[-1][1])
            runs[-1][1] -= cut
            total -= cut
            if runs[-1][1] <= 0:
                runs.pop()
        return [tuple(r) for r in runs], over, bad

    def _inline_bytes(self, info):
        b = info["blk"]
        o = info["inline_off"]
        return b[o:o + info["inline_max"]]

    # ------------------------------------------------------------------ répertoires

    def _dentry_geometry(self, area_len):
        nr = area_len * 8 // (19 * 8 + 1)
        bm = (nr + 7) // 8
        return nr, bm, area_len - (19 * nr + bm)

    def _parse_dentry_area(self, area, out, area_len):
        nr, bm, rsv = self._dentry_geometry(area_len)
        bitmap = area[:bm]
        d0 = bm + rsv
        n0 = d0 + 11 * nr
        i = 0
        while i < nr:
            if n0 + 8 * nr > len(area):
                break
            hash_, ino, nlen, ftype = _DENT.unpack_from(area, d0 + 11 * i)
            slots = (nlen + 7) // 8
            live = _bit_le(bitmap, i)
            if live:
                if nlen and ino and i + slots <= nr:
                    raw = bytes(area[n0 + 8 * i:n0 + 8 * i + nlen])
                    out.append((raw, ino, ftype, True))
                    i += max(1, slots)
                    continue
            elif ino and 0 < nlen <= F2FS_NAME_LEN and 1 <= ftype <= 7 and i + slots <= nr and \
                    ino < self.max_nid:
                raw = bytes(area[n0 + 8 * i:n0 + 8 * i + nlen])
                if _plausible_name(raw) and not any(_bit_le(bitmap, i + k) for k in range(slots)):
                    out.append((raw, ino, ftype, False))
                    i += slots
                    continue
            i += 1

    def dir_entries(self, info, nodefn=None):
        """Entrées d'un répertoire : [(nom en octets, ino, type, vivante)] — les supprimées y sont aussi."""
        out = []
        if info["inline"] & INLINE_DENTRY:
            area = self._inline_bytes(info)
            self._parse_dentry_area(area, out, len(area))
            return out
        nodefn = nodefn or self.node_block
        nblocks = min((info["size"] + self.bs - 1) // self.bs, MAX_DIR_BLOCKS)
        n = 0
        for addr, cnt, _owner in self._iter_map(info, nodefn):
            if n >= nblocks:
                break
            if cnt > 1 or addr in (NULL_ADDR, NEW_ADDR):
                n += cnt
                continue
            n += 1
            if self.main_blk <= addr < self.total_blocks:
                self._parse_dentry_area(self._blk(addr), out, self.bs)
        return out

    # ------------------------------------------------------------------ index des nœuds anciens

    def _stale_index(self):
        """Balaye les segments de nœuds (SSA) : meilleure version de chaque nœud / inode, supprimés compris."""
        if self._stale is not None:
            return self._stale
        idx = self._stale = {"nodes": {}, "inodes": {}, "inodes_data": {}}
        if not self.deep or self.packed_ssa:
            return idx
        read = 0
        bs = self.bs
        for segno in range(self.segs_main):
            ssa = self._ssa_block(segno)
            if len(ssa) < bs or ssa[bs - 5] != 1:                      # SUM_TYPE_NODE
                continue
            wanted = [(i, struct.unpack_from("<I", ssa, i * 7)[0]) for i in range(self.bps)]
            wanted = [(i, n) for i, n in wanted if 0 < n < self.max_nid]
            if not wanted:
                continue
            if read + len(wanted) > MAX_NODE_BLOCKS:
                self.issues.add("balayage_limite", "balayage des nœuds F2FS interrompu (limite atteinte)",
                                "balayages des nœuds F2FS interrompus (limite atteinte)", "segment %d" % segno)
                break
            read += len(wanted)
            base = self.main_blk + segno * self.bps
            buf = _rd(self.r, self.off + base * bs, self.bps * bs, self.issues)
            for i, nid in wanted:
                blk = buf[i * bs:(i + 1) * bs]
                if len(blk) < bs:
                    break
                f = _FOOTER.unpack_from(blk, bs - 24)
                if f[0] != nid:
                    continue
                key = (f[3] << 32) | (base + i)
                if f[1] == nid:
                    if key > idx["inodes"].get(nid, -1):
                        idx["inodes"][nid] = key
                    size, = struct.unpack_from("<Q", blk, 16)
                    if size and key > idx["inodes_data"].get(nid, -1):
                        idx["inodes_data"][nid] = key
                elif key > idx["nodes"].get(nid, -1):
                    idx["nodes"][nid] = key
        return idx

    def _stale_inode(self, ino):
        """Meilleure version retrouvable d'un inode supprimé (avec données de préférence)."""
        cands = []
        e = self._nat_raw(ino, flip=True)
        if e and e[2] not in (NULL_ADDR, NEW_ADDR) and self.main_blk <= e[2] < self.total_blocks:
            cands.append(e[2])
        idx = self._stale_index()
        for k in ("inodes_data", "inodes"):
            v = idx[k].get(ino)
            if v is not None:
                cands.append(v & 0xFFFFFFFF)
        best = None
        for a in cands:
            info = self.parse_inode(self._blk(a), ino)
            if info and (info["size"] or best is None):
                if info["size"]:
                    return info
                best = best or info
        return best

    # ------------------------------------------------------------------ parcours

    def _entry(self, info, path, deleted):
        mode = info["mode"] & S_IFMT
        if mode != S_IFREG:
            return None
        if info["advise"] & ADVISE_ENCRYPT and not self.keep_encrypted:
            self.issues.add("chiffre", "fichier F2FS chiffré (FBE) ignoré : illisible sans la clé",
                            "fichiers F2FS chiffrés (FBE) ignorés : illisibles sans la clé", path[:60])
            return None
        if info["flags"] & F2FS_COMPR_FL:
            self.issues.add("compresse", "fichier F2FS compressé ignoré (décompression non prise en charge)",
                            "fichiers F2FS compressés ignorés (décompression non prise en charge)", path[:60])
            return None
        size = info["size"]
        if size > 1 << 46:
            self.issues.add("taille_aberrante", "fichier F2FS de taille aberrante ignoré",
                            "fichiers F2FS de taille aberrante ignorés", path[:60])
            return None
        e = {"path": path, "size": size, "deleted": deleted, "mtime": info["mtime"] or None, "note": ""}
        if info["inline"] & INLINE_DATA:
            data = self._inline_bytes(info)[:min(size, info["inline_max"])] if info["inline"] & DATA_EXIST else b""
            e.update(data=data, size=len(data), status="probable" if deleted else "intact", runs=[])
            return e
        nodefn = self._stale_node_block if deleted else self.node_block
        runs, over, bad = self._file_runs(info, nodefn, deleted)
        notes = []
        if deleted and all(r[0] is None for r in runs):
            return None                         # version tronquée : aucune adresse de données retrouvée
        if bad:
            notes.append("%d adresse(s) hors du volume ignorée(s)" % bad)
        status = "intact"
        if deleted:
            status = "probable"
            if over:
                status = "écrasé ?"
                notes.append("%d bloc(s) réattribué(s) depuis la suppression" % over)
        e.update(runs=runs, status=status, note=" ; ".join(notes))
        return e

    def walk(self, include_live=False):
        res = []
        live_inos, dirs = set(), {}
        dead = []                               # (chemin du parent, nom, ino, type)
        seen_dirs = set()
        stack = [(self.root_ino, "")]
        count = 0
        while stack:
            ino, path = stack.pop()
            if ino in seen_dirs:
                continue
            seen_dirs.add(ino)
            info = self.live_inode(ino)
            if not info or info["mode"] & S_IFMT != S_IFDIR:
                continue
            dirs[ino] = path
            enc = bool(info["advise"] & ADVISE_ENCRYPT)
            for raw, cino, ftype, live in self.dir_entries(info):
                count += 1
                if count > MAX_DIR_ENTRIES:
                    self.issues.add("trop_entrees", "répertoires F2FS trop gros : lecture limitée",
                                    "répertoires F2FS trop gros : lecture limitée")
                    stack = []
                    break
                if raw in (b".", b".."):
                    continue
                name = ("chiffre_%d" % cino) if enc else _name_str(raw)
                p = (path + "/" + name) if path else name
                if not live:
                    dead.append((path, name, cino, ftype))
                    continue
                live_inos.add(cino)
                if ftype == FT_DIR:
                    stack.append((cino, p))
                elif include_live and ftype == FT_REG:
                    ci = self.live_inode(cino)
                    e = self._entry(ci, p, False) if ci else None
                    if e:
                        res.append(e)
        # supprimés : entrées de répertoire effacées, puis inodes retrouvés dans les segments de nœuds
        done = set(live_inos) | seen_dirs
        known = dict(dirs)
        queue = [(p, n, i, t) for p, n, i, t in dead]
        while queue:
            ppath, name, ino, ftype = queue.pop()
            if ino in done:
                continue
            done.add(ino)
            path = (ppath + "/" + name) if ppath else name
            info = self._stale_inode(ino)
            if not info:
                continue
            kind = info["mode"] & S_IFMT
            if kind == S_IFDIR:
                known[ino] = path
                for raw, cino, ct, live in self.dir_entries(info, self._stale_node_block):
                    if raw not in (b".", b"..") and _plausible_name(raw):
                        queue.append((path, _name_str(raw), cino, ct))
                continue
            e = self._entry(info, path, True)
            if e:
                res.append(e)
        for ino, key in sorted(self._stale_index()["inodes_data"].items()):
            if ino in done or ino < 3 or ino in (self.node_ino, self.meta_ino):
                continue
            done.add(ino)
            info = self._stale_inode(ino)
            if not info or info["mode"] & S_IFMT != S_IFREG or not _plausible_name(info["name"]):
                continue
            parent = known.get(info["pino"])
            path = ("%s/%s" % (parent, _name_str(info["name"]))) if parent else \
                "_inodes_orphelins/dossier_%d/%s" % (info["pino"], _name_str(info["name"]))
            nat = self.nat_entry(ino)
            e = self._entry(info, path, True)
            if e:
                if nat and nat[2] not in (NULL_ADDR, NEW_ADDR):
                    e["note"] = (e["note"] + " ; " if e["note"] else "") + "inode encore présent mais rattaché à aucun dossier"
                res.append(e)
        return res


def _enregistrer():
    from turbo import fs_detect, fs_vue
    fs_detect.enregistrer("f2fs", fs_vue.ouvrir_avec(F2fsVolume))


_enregistrer()
