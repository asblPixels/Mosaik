"""Lecteur ext2 / ext3 / ext4 en lecture seule (Python pur) : liste, extraction et fichiers supprimés.

Pris en charge :
  - superbloc 0xEF53 (révisions 0 et 1), blocs de 1 à 64 Kio, groupes de blocs à descripteurs de
    32 ou 64 octets (64BIT), META_BG, FLEX_BG (tables d'inodes regroupées), groupes non initialisés ;
  - inodes de toute taille (128 octets et plus), dates avec nanosecondes, bits d'époque étendus et
    date de création (crtime) quand l'inode est assez grand ;
  - données : blocs directs / indirects / doubles / triples (ext2/3), arbres d'extents (ext4),
    extents non écrits et trous (rendus en zéros), données en ligne (INLINE_DATA, inode + attribut
    « system.data ») ;
  - répertoires linéaires, en ligne et indexés (htree : les blocs d'index sont reconnus et sautés,
    les blocs feuilles sont lus comme des blocs linéaires) ; liens symboliques rapides et lents.

Fichiers supprimés — trois méthodes, du plus simple au plus utile sur ext4 :
  1. entrées de répertoire effacées : le noyau ajoute la longueur d'une entrée supprimée à celle de
     l'entrée précédente (rec_len absorbé) ; le nom et le numéro d'inode restent dans l'espace libéré
     et sont relus. Les noyaux Linux récents effacent ce nom : la méthode 3 prend
     alors le relais grâce aux copies des blocs de répertoire restées dans le journal ;
  2. inodes libérés dont les pointeurs ou l'arbre d'extents sont encore là (ext2, outils comme
     debugfs, volume non démonté proprement) ;
  3. journal (jbd2) : les blocs de table d'inodes journalisés avant la suppression contiennent
     l'inode complet (taille, dates, arbre d'extents ou pointeurs). C'est la méthode qui fonctionne
     réellement sur ext3/ext4, dont le noyau vide les pointeurs à la suppression. Les blocs d'arbre
     ou d'indirection vidés depuis sont relus, eux aussi, dans leur copie journalisée.
Chaque bloc d'un fichier supprimé est comparé à la bitmap de blocs : réattribué → « écrasé ? ».
Les fichiers dont le nom n'a pas été retrouvé sont rangés dans « _Orphelins ».

Limites honnêtes : le journal est circulaire, seules les transactions encore présentes y sont lues ;
un fichier supprimé longtemps après sa dernière écriture n'y figure plus. Journal sur un périphérique
externe et dossiers chiffrés (fscrypt) : non lus (les noms et contenus chiffrés sont rendus tels quels).

Interface identique aux autres volumes de fs_undelete : `kind`, `walk(include_live, stop, limit)`,
`list_files()`, `extract()`. Entrées : {path, size, deleted, status, runs, data, mtime, note} plus atime,
ctime, crtime, dtime et ino. status : « intact », « probable », « écrasé ? », « partiel ».
"""
import bisect

from turbo.dense_logger import Issues
from turbo.fs_undelete import MODULE, _PARSE_ERRORS, _rd, _size_of

MAGIC = 0xEF53
JBD2_MAGIC = 0xC03B3998
EXT_MAGIC = 0xF30A
S_IFMT, S_IFREG, S_IFDIR, S_IFLNK = 0o170000, 0o100000, 0o040000, 0o120000
ROOT_INO = 2

# fonctionnalités
COMPAT_HAS_JOURNAL = 0x4
INCOMPAT_FILETYPE, INCOMPAT_JOURNAL_DEV, INCOMPAT_META_BG = 0x2, 0x8, 0x10
INCOMPAT_EXTENTS, INCOMPAT_64BIT, INCOMPAT_FLEX_BG, INCOMPAT_INLINE = 0x40, 0x80, 0x200, 0x8000
RO_SPARSE_SUPER, RO_HUGE_FILE, RO_GDT_CSUM, RO_METADATA_CSUM = 0x1, 0x8, 0x10, 0x400
COMPAT_SPARSE_SUPER2 = 0x200
# drapeaux d'inode
FL_INDEX, FL_HUGE_FILE, FL_EXTENTS, FL_ENCRYPT, FL_INLINE = 0x1000, 0x40000, 0x80000, 0x800, 0x10000000
# drapeaux de groupe
BG_INODE_UNINIT, BG_BLOCK_UNINIT = 0x1, 0x2

MAX_GROUPS = 1 << 22
MAX_EXTENTS = 1 << 20                 # fragments lus pour un seul fichier
MAX_TREE_BLOCKS = 1 << 18             # blocs d'arbre / d'indirection visités pour un fichier
MAX_DIR_BLOCKS = 1 << 18              # blocs lus pour un seul répertoire
MAX_LINKS = 4000000
MAX_JOURNAL_BLOCKS = 1 << 21          # blocs du journal examinés
MAX_JOURNAL_TAGS = 1 << 21            # copies de blocs indexées
MAX_JOURNAL_DIR_TRIES = 1 << 16       # copies journalisées essayées comme blocs de répertoire
MAX_BITMAP_CACHE = 4096
ITABLE_CHUNK = 1 << 20
MAX_NAME = 255


def _u16(b, o):
    return int.from_bytes(b[o:o + 2], "little")


def _u32(b, o):
    return int.from_bytes(b[o:o + 4], "little")


def _be32(b, o):
    return int.from_bytes(b[o:o + 4], "big")


def _clean_name(raw):
    """Nom d'entrée de répertoire utilisable (str) ou None."""
    if not raw or len(raw) > MAX_NAME or b"/" in raw or b"\x00" in raw or raw in (b".", b".."):
        return None
    if any(c < 0x20 or c == 0x7F for c in raw):
        return None
    return raw.decode("utf-8", "replace")


def probe(reader, offset=0):
    """Vrai si un superbloc ext2/3/4 plausible se trouve à `offset` + 1024."""
    b = _rd(reader, offset + 1024, 128)
    if len(b) < 128 or _u16(b, 56) != MAGIC:
        return False
    return _u32(b, 24) <= 6 and _u32(b, 32) > 0 and _u32(b, 40) > 0 and _u32(b, 4) > 0


def _ts(sec, extra):
    """Date ext (secondes 32 bits signées + champ « extra » : 2 bits d'époque, 30 bits de ns) ou None."""
    if sec >= 1 << 31:
        sec -= 1 << 32
    ns = 0
    if extra is not None:
        sec += (extra & 3) << 32
        ns = extra >> 2
    if sec == 0 and not ns:
        return None
    if not 0 <= sec < 1 << 34:
        return None
    return sec + (ns / 1e9 if ns < 1000000000 else 0)


class ExtVolume:
    kind = "ext4"

    def __init__(self, reader, offset=0, issues=None):
        self.r, self.off = reader, offset
        self.issues = issues if issues is not None else Issues(MODULE)
        self.stop = None
        sb = _rd(reader, offset + 1024, 1024, self.issues)
        if len(sb) < 1024 or _u16(sb, 56) != MAGIC:
            raise ValueError("superbloc ext invalide")
        self.sb = sb
        log = _u32(sb, 24)
        if log > 6:
            raise ValueError("taille de bloc ext invalide")
        self.bs = bs = 1024 << log
        self.compat, self.incompat, self.ro = _u32(sb, 92), _u32(sb, 96), _u32(sb, 100)
        if self.incompat & INCOMPAT_JOURNAL_DEV:
            raise ValueError("périphérique de journal ext externe (pas un système de fichiers)")
        self.is64 = bool(self.incompat & INCOMPAT_64BIT)
        self.blocks = _u32(sb, 4) | ((_u32(sb, 0x150) << 32) if self.is64 else 0)
        self.inodes = _u32(sb, 0)
        self.first_data = _u32(sb, 20)
        self.bpg, self.ipg = _u32(sb, 32), _u32(sb, 40)
        rev = _u32(sb, 76)
        self.isize = _u16(sb, 88) if rev >= 1 else 128
        self.first_ino = _u32(sb, 84) if rev >= 1 else 11
        self.desc = (_u16(sb, 0xFE) or 32) if self.is64 else 32
        if not 0 < self.bpg <= 8 * bs or not 0 < self.ipg <= 8 * bs:
            raise ValueError("géométrie des groupes ext invalide")
        if self.isize < 128 or self.isize > bs or self.isize & (self.isize - 1):
            raise ValueError("taille d'inode ext invalide")
        if self.desc < 32 or self.desc > 1024 or self.desc & (self.desc - 1) or self.desc > bs:
            raise ValueError("taille de descripteur de groupe ext invalide")
        if self.first_data > 1 or self.blocks <= self.first_data or self.blocks >= 1 << 48:
            raise ValueError("nombre de blocs ext invalide")
        self.ngroups = -(-(self.blocks - self.first_data) // self.bpg)
        if self.ngroups > MAX_GROUPS or not 0 < self.inodes <= self.ngroups * self.ipg:
            raise ValueError("nombre de groupes ou d'inodes ext invalide")
        self.first_ino = max(self.first_ino, 3)
        # inodes internes au-delà de first_ino : journal, quotas, fichier d'orphelins (orphan_file, mke2fs ≥ 1.47)
        self.hidden = {_u32(sb, o) for o in (0xE0, 0x240, 0x244, 0x26C, 0x280)} - {0, ROOT_INO}
        self.filetype = bool(self.incompat & INCOMPAT_FILETYPE)
        self.csum = bool(self.ro & (RO_GDT_CSUM | RO_METADATA_CSUM))
        self.label = sb[120:136].split(b"\0")[0].decode("utf-8", "replace")
        if self.incompat & (INCOMPAT_EXTENTS | INCOMPAT_64BIT | INCOMPAT_FLEX_BG | INCOMPAT_INLINE) \
                or self.ro & 0x78:
            self.kind = "ext4"
        elif self.compat & COMPAT_HAS_JOURNAL:
            self.kind = "ext3"
        else:
            self.kind = "ext2"
        self.total = self.blocks * bs
        size = _size_of(reader)
        if size and offset + self.total > size:
            self.issues.add("tronque", "volume ext tronqué", "volumes ext tronqués", None,
                            "%d octets annoncés, %d disponibles" % (self.total, max(0, size - offset)))
        self._gd_cache, self._bmp, self._ibmp = {}, {}, {}
        self._jindex = None                 # bloc du volume -> [(séquence, octet absolu, échappé)]
        self._itables = None
        if self.ngroups and self._gd(0) is None:
            raise ValueError("descripteurs de groupe ext illisibles")

    # ───────────────────────── groupes ─────────────────────────
    def _has_super(self, g):
        if g == 0:
            return True
        if self.compat & COMPAT_SPARSE_SUPER2:
            return g in (_u32(self.sb, 0x24C), _u32(self.sb, 0x250))
        if not self.ro & RO_SPARSE_SUPER or g == 1:
            return True
        for p in (3, 5, 7):
            n = p
            while n < g:
                n *= p
            if n == g:
                return True
        return False

    def _gd_block(self, g):
        dpb = self.bs // self.desc
        mg = g // dpb
        if self.incompat & INCOMPAT_META_BG and mg >= _u32(self.sb, 0x104):
            first = mg * dpb
            return self.first_data + first * self.bpg + (1 if self._has_super(first) else 0)
        return self.first_data + 1 + mg

    def _gd(self, g):
        """Descripteur du groupe g : dict ou None si illisible."""
        if g in self._gd_cache:
            return self._gd_cache[g]
        if not 0 <= g < self.ngroups:
            return None
        blk = self._gd_block(g)
        if blk >= self.blocks:
            self._gd_cache[g] = None
            return None
        o = (g % (self.bs // self.desc)) * self.desc
        b = _rd(self.r, self.off + blk * self.bs + o, self.desc, self.issues)
        res = None
        if len(b) >= 32:
            hi = self.desc >= 64 and len(b) >= 64
            res = {"bbitmap": _u32(b, 0) | ((_u32(b, 0x20) << 32) if hi else 0),
                   "ibitmap": _u32(b, 4) | ((_u32(b, 0x24) << 32) if hi else 0),
                   "itable": _u32(b, 8) | ((_u32(b, 0x28) << 32) if hi else 0),
                   "flags": _u16(b, 0x12) if self.csum else 0,
                   "unused": (_u16(b, 0x1C) | ((_u16(b, 0x32) << 16) if hi else 0)) if self.csum else 0}
            if not 0 < res["itable"] < self.blocks:
                self.issues.add("groupe", "descripteur de groupe invalide", "descripteurs de groupe invalides",
                                "groupe %d" % g, "table d'inodes hors du volume")
                res = None
        self._gd_cache[g] = res
        return res

    def _itable_blocks(self):
        return -(-self.ipg * self.isize // self.bs)

    def _block_owner_itable(self, blk):
        """(groupe, index du bloc dans sa table d'inodes) si `blk` appartient à une table d'inodes."""
        if self._itables is None:
            n = self._itable_blocks()
            lst = []
            for g in range(self.ngroups):
                gd = self._gd(g)
                if gd:
                    lst.append((gd["itable"], gd["itable"] + n, g))
            lst.sort()
            self._itables = ([x[0] for x in lst], lst)
        starts, lst = self._itables
        i = bisect.bisect_right(starts, blk) - 1
        if i >= 0 and blk < lst[i][1]:
            return lst[i][2], blk - lst[i][0]
        return None

    # ───────────────────────── bitmaps ─────────────────────────
    def _bitmap(self, cache, g, which, uninit_flag):
        if g in cache:
            return cache[g]
        if len(cache) >= MAX_BITMAP_CACHE:
            cache.clear()
        gd = self._gd(g)
        res = None
        if gd is not None:
            if gd["flags"] & uninit_flag:
                res = b""                                 # groupe non initialisé : tout est libre
            elif 0 < gd[which] < self.blocks:
                b = _rd(self.r, self.off + gd[which] * self.bs, self.bs, self.issues)
                res = b if len(b) == self.bs else None
        if res is None:
            self.issues.add("bitmap", "bitmap illisible", "bitmaps illisibles", "groupe %d" % g,
                            "occupation non vérifiable")
        cache[g] = res
        return res

    def _block_used(self, blk):
        """Vrai/faux si le bloc est marqué occupé ; None si on ne peut pas le savoir."""
        if not self.first_data <= blk < self.blocks:
            return None
        g, i = divmod(blk - self.first_data, self.bpg)
        bm = self._bitmap(self._bmp, g, "bbitmap", BG_BLOCK_UNINIT)
        if bm is None:
            return None
        if bm == b"":
            return False
        return bool(bm[i >> 3] >> (i & 7) & 1) if (i >> 3) < len(bm) else None

    def _range_state(self, start, count):
        """(un bloc occupé ?, un bloc non vérifiable ?) pour les blocs start..start+count-1."""
        used = unknown = False
        b = start
        end = start + count
        while b < end:
            if not self.first_data <= b < self.blocks:
                unknown = True
                break
            g, i = divmod(b - self.first_data, self.bpg)
            n = min(end - b, self.bpg - i)
            bm = self._bitmap(self._bmp, g, "bbitmap", BG_BLOCK_UNINIT)
            if bm is None:
                unknown = True
            elif bm != b"":
                for k in range(i, i + n):
                    if (k >> 3) >= len(bm):
                        unknown = True
                        break
                    if bm[k >> 3] >> (k & 7) & 1:
                        return True, unknown
            b += n
        return used, unknown

    def _inode_allocated(self, ino):
        g, i = divmod(ino - 1, self.ipg)
        bm = self._bitmap(self._ibmp, g, "ibitmap", BG_INODE_UNINIT)
        if bm is None:
            return None
        if bm == b"":
            return False
        return bool(bm[i >> 3] >> (i & 7) & 1) if (i >> 3) < len(bm) else None

    # ───────────────────────── inodes ─────────────────────────
    def _ino_abs(self, ino):
        if not 0 < ino <= self.inodes:
            return None
        g, i = divmod(ino - 1, self.ipg)
        gd = self._gd(g)
        if gd is None:
            return None
        return self.off + gd["itable"] * self.bs + i * self.isize

    def parse_inode(self, b, ino):
        """Décode un inode (octets bruts) ; None si l'emplacement est vide ou inexploitable."""
        if len(b) < 128:
            return None
        mode = _u16(b, 0)
        if not mode:
            return None
        extra_isize = _u16(b, 128) if self.isize > 128 and len(b) >= 130 else 0
        if extra_isize > self.isize - 128 or extra_isize & 3:
            extra_isize = 0
        ext_end = 128 + extra_isize

        def extra(o):
            return _u32(b, o) if ext_end >= o + 4 else None
        flags = _u32(b, 32)
        size = _u32(b, 4) | (_u32(b, 108) << 32)
        crtime = _ts(_u32(b, 144), extra(148)) if ext_end >= 148 else None
        return {"ino": ino, "mode": mode, "size": size, "links": _u16(b, 26), "flags": flags,
                "atime": _ts(_u32(b, 8), extra(140)), "ctime": _ts(_u32(b, 12), extra(132)),
                "mtime": _ts(_u32(b, 16), extra(136)), "dtime": _u32(b, 20) or None, "crtime": crtime,
                "gen": _u32(b, 100), "iblock": bytes(b[40:100]), "raw": bytes(b[:self.isize]),
                "xattr_start": ext_end}

    def read_inode(self, ino):
        at = self._ino_abs(ino)
        if at is None:
            return None
        return self.parse_inode(_rd(self.r, at, self.isize, self.issues), ino)

    # ───────────────────────── journal (jbd2) ─────────────────────────
    def _journal_index(self):
        """Index des copies de blocs du journal : {bloc du volume: [(séquence, octet absolu, échappé)]}."""
        if self._jindex is not None:
            return self._jindex
        self._jindex = {}
        if not self.compat & COMPAT_HAS_JOURNAL:
            return self._jindex
        jino = _u32(self.sb, 0xE0) or 8
        info = self.read_inode(jino)
        if info is None:
            self.issues.add("journal", "journal illisible", "journaux illisibles", None, "inode du journal invalide")
            return self._jindex
        try:
            exts, _bad = self.block_map(info, False)
        except _PARSE_ERRORS:
            exts = []
        if not exts:
            self.issues.add("journal", "journal illisible", "journaux illisibles", None, "blocs du journal introuvables")
            return self._jindex
        starts = [e[0] for e in exts]

        def phys(lb):
            i = bisect.bisect_right(starts, lb) - 1
            if i < 0:
                return None
            s, p, n, _u = exts[i]
            if lb >= s + n or not 0 < p + lb - s < self.blocks:
                return None
            return self.off + (p + lb - s) * self.bs

        at = phys(0)
        jsb = _rd(self.r, at, 1024, self.issues) if at is not None else b""
        if len(jsb) < 64 or _be32(jsb, 0) != JBD2_MAGIC or _be32(jsb, 4) not in (3, 4) or _be32(jsb, 12) != self.bs:
            self.issues.add("journal", "journal illisible", "journaux illisibles", None, "superbloc du journal invalide")
            return self._jindex
        maxlen, first = _be32(jsb, 16), _be32(jsb, 20)
        incompat = _be32(jsb, 0x28) if _be32(jsb, 4) == 4 else 0
        j64, csum3, csum2 = bool(incompat & 0x2), bool(incompat & 0x10), bool(incompat & 0x8)
        if csum3:
            tagsz = 16
        else:
            tagsz = 12 + (2 if csum2 else 0) - (0 if j64 else 4)
        tail = 4 if (csum2 or csum3) else 0
        mapped = max(s + n for s, _p, n, _u in exts)
        end = min(maxlen, mapped, first + MAX_JOURNAL_BLOCKS)
        if not 0 < first < end:
            return self._jindex
        span = end - first
        count = 0
        lb = first
        stop = self.stop
        while lb < end:
            if stop and stop():
                break
            at = phys(lb)
            if at is None:
                lb += 1
                continue
            # lecture par paquets de blocs physiquement contigus
            n = 1
            while lb + n < end and n < 1024 and phys(lb + n) == at + n * self.bs:
                n += 1
            buf = _rd(self.r, at, n * self.bs, self.issues)
            for k in range(n):
                h = buf[k * self.bs:k * self.bs + 12]
                if len(h) < 12 or _be32(h, 0) != JBD2_MAGIC or _be32(h, 4) != 1:
                    continue
                seq = _be32(h, 8)
                blk = buf[k * self.bs:(k + 1) * self.bs]
                o, data_i = 12, 0
                while o + tagsz <= self.bs - tail and count < MAX_JOURNAL_TAGS:
                    fsb = _be32(blk, o)
                    if csum3:
                        fl = _be32(blk, o + 4)
                        hi = _be32(blk, o + 8) if j64 else 0
                    else:
                        fl = int.from_bytes(blk[o + 6:o + 8], "big")
                        hi = _be32(blk, o + 8) if j64 else 0
                    fsb |= hi << 32
                    o += tagsz
                    if not fl & 0x2:
                        o += 16                               # UUID à la suite de l'étiquette
                    data_i += 1
                    dlb = first + (lb + k - first + data_i) % span
                    dat = phys(dlb)
                    if dat is not None and 0 < fsb < self.blocks:
                        self._jindex.setdefault(fsb, []).append((seq, dat, bool(fl & 0x1)))
                        count += 1
                    if fl & 0x8:
                        break
            lb += n
        for v in self._jindex.values():
            v.sort(key=lambda x: x[0])
        return self._jindex

    def _jread(self, rec):
        seq, at, escaped = rec
        b = _rd(self.r, at, self.bs, self.issues)
        if len(b) != self.bs:
            return None
        if escaped:
            b = JBD2_MAGIC.to_bytes(4, "big") + b[4:]
        return b

    def journal_copies(self, blk):
        """Copies journalisées du bloc `blk`, de la plus récente à la plus ancienne : [(séquence, octets)]."""
        out = []
        for rec in reversed(self._journal_index().get(blk, ())):
            b = self._jread(rec)
            if b is not None:
                out.append((rec[0], b))
        return out

    # ───────────────────────── blocs de données ─────────────────────────
    def _valid_blk(self, b):
        return self.first_data <= b < self.blocks and b > 0

    def _meta_block(self, blk, ok, use_journal):
        """Bloc d'arbre ou d'indirection : sur le disque, ou (s'il a été vidé) sa copie journalisée la
        plus récente qui passe `ok`. Renvoie (octets ou None, venu du journal)."""
        if not self._valid_blk(blk):
            return None, False
        b = _rd(self.r, self.off + blk * self.bs, self.bs, self.issues)
        if len(b) == self.bs and ok(b):
            return b, False
        if use_journal:
            for _seq, jb in self.journal_copies(blk):
                if ok(jb):
                    return jb, True
        return (b if len(b) == self.bs else None), False

    @staticmethod
    def _ext_header(b, o=0):
        if len(b) < o + 12 or _u16(b, o) != EXT_MAGIC:
            return None
        ent, mx, depth = _u16(b, o + 2), _u16(b, o + 4), _u16(b, o + 6)
        if ent > mx or depth > 5:
            return None
        return ent, mx, depth

    def _extent_map(self, iblock, ino, use_journal, notes):
        out, bad = [], False
        hdr = self._ext_header(iblock)
        if hdr is None:
            raise ValueError("en-tête d'extents invalide")
        stack = [(iblock, 0, hdr)]
        seen = set()
        while stack:
            buf, o, (ent, mx, depth) = stack.pop()
            if depth == 0:
                for i in range(ent):
                    p = o + 12 + 12 * i
                    lblk, ln = _u32(buf, p), _u16(buf, p + 4)
                    start = (_u16(buf, p + 6) << 32) | _u32(buf, p + 8)
                    unw = ln > 32768
                    if unw:
                        ln -= 32768
                    if ln:
                        out.append((lblk, start, ln, unw))
                if len(out) > MAX_EXTENTS:
                    notes.add("trop de fragments : liste tronquée")
                    break
                continue
            kids = []
            for i in range(ent):
                p = o + 12 + 12 * i
                kids.append((_u16(buf, p + 8) << 32) | _u32(buf, p + 4))
            for leaf in reversed(kids):
                if leaf in seen or len(seen) >= MAX_TREE_BLOCKS:
                    self.issues.add("extents", "arbre d'extents en boucle ou démesuré",
                                    "arbres d'extents en boucle ou démesurés", "inode %d" % ino, "parcours arrêté")
                    bad = True
                    stack = []
                    break
                seen.add(leaf)
                want = depth - 1

                def ok(b, want=want):
                    h = self._ext_header(b)
                    return h is not None and h[2] == want and h[0] > 0 and 12 + 12 * h[1] <= self.bs
                b, from_j = self._meta_block(leaf, ok, use_journal)
                if b is None or not ok(b):
                    self.issues.add("extents", "bloc d'extents illisible ou vidé", "blocs d'extents illisibles ou vidés",
                                    "inode %d" % ino, "fragments manquants")
                    bad = True
                    continue
                if from_j:
                    notes.add("bloc d'extents relu dans le journal")
                stack.append((b, 0, self._ext_header(b)))
        out.sort()
        return out, bad

    def _indirect_map(self, iblock, ino, nblocks, use_journal, notes):
        """Pointeurs directs et indirects (ext2/3) → extents (logique, physique, nombre, False)."""
        per = self.bs // 4
        out, bad = [], False
        visited = [0]

        def add(lb, pb):
            if out and out[-1][0] + out[-1][2] == lb and out[-1][1] + out[-1][2] == pb:
                out[-1] = (out[-1][0], out[-1][1], out[-1][2] + 1, False)
            else:
                out.append((lb, pb, 1, False))

        def nonzero(b):
            return any(b)

        def walk(blk, level, lb):
            """Parcourt un bloc d'indirection de niveau `level` couvrant les blocs logiques à partir de lb."""
            nonlocal bad
            span = per ** (level - 1)
            if lb >= nblocks:
                return
            visited[0] += 1
            if visited[0] > MAX_TREE_BLOCKS:
                bad = True
                return
            if not self._valid_blk(blk):
                self.issues.add("indirect", "pointeur indirect hors du volume", "pointeurs indirects hors du volume",
                                "inode %d" % ino, "blocs manquants")
                bad = True
                return
            b, from_j = self._meta_block(blk, nonzero, use_journal)
            if b is None:
                bad = True
                return
            if from_j:
                notes.add("bloc d'indirection relu dans le journal")
            for i in range(per):
                cur = lb + i * span
                if cur >= nblocks or len(out) > MAX_EXTENTS:
                    break
                p = _u32(b, 4 * i)
                if not p:
                    continue
                if level == 1:
                    add(cur, p)
                else:
                    walk(p, level - 1, cur)

        for i in range(12):
            p = _u32(iblock, 4 * i)
            if p and i < nblocks:
                add(i, p)
        base = 12
        for lvl in (1, 2, 3):
            p = _u32(iblock, 4 * (11 + lvl))
            if p:
                walk(p, lvl, base)
            base += per ** lvl
        return out, bad

    def block_map(self, info, use_journal, notes=None):
        """Extents d'un inode : ([(début logique, bloc physique, nombre, non écrit)], structure abîmée ?)."""
        notes = notes if notes is not None else set()
        if info["flags"] & FL_INLINE:
            return [], False
        if info["flags"] & FL_EXTENTS:
            return self._extent_map(info["iblock"], info["ino"], use_journal, notes)
        nb = -(-info["size"] // self.bs) if info["size"] else 0
        if not nb:                                       # taille perdue (ext2 supprimé) : on suit les pointeurs
            nb = 12 + (self.bs // 4) ** 2
        nb = min(nb, self.blocks)
        return self._indirect_map(info["iblock"], info["ino"], nb, use_journal, notes)

    def usable(self, info):
        """Vrai si l'inode décrit encore où sont ses données."""
        if info["flags"] & FL_INLINE:
            return True
        ib = info["iblock"]
        if info["flags"] & FL_EXTENTS:
            h = self._ext_header(ib)
            return h is not None and h[0] > 0 and h[1] <= 4
        if (info["mode"] & S_IFMT) == S_IFLNK and info["size"] < 60:
            return True
        return any(ib)

    def inline_data(self, info):
        """Données en ligne : 60 octets de i_block + valeur de l'attribut « system.data »."""
        data = info["iblock"]
        raw, o = info["raw"], info["xattr_start"]
        if o + 4 <= len(raw) and _u32(raw, o) == 0xEA020000:
            base = o + 4
            p = base
            while p + 16 <= len(raw) and _u32(raw, p):
                nl, idx, voff, vsz = raw[p], raw[p + 1], _u16(raw, p + 2), _u32(raw, p + 8)
                name = raw[p + 16:p + 16 + nl]
                if idx == 7 and name == b"data" and base + voff + vsz <= len(raw):
                    data += raw[base + voff:base + voff + vsz]
                    break
                p += (16 + nl + 3) & ~3
        return data

    # ───────────────────────── répertoires ─────────────────────────
    def _rec_len(self, v):
        if self.bs < 65536:
            return v
        if v in (0, 65535):
            return 65536
        return (v & 65532) | ((v & 3) << 16)

    def _stale(self, buf, q, end, out):
        """Entrées effacées dans l'espace libre [q, end) d'une entrée (rec_len absorbé)."""
        tries = 0
        while q + 12 <= end and tries < 4096:
            tries += 1
            ino, rl = _u32(buf, q), _u16(buf, q + 4)
            nl = buf[q + 6] if self.filetype else _u16(buf, q + 6)
            ft = buf[q + 7] if self.filetype else 0
            if 0 < ino <= self.inodes and 0 < nl <= MAX_NAME and q + 8 + nl <= end and ft <= 7 \
                    and rl >= 8 + nl and not rl & 3:
                name = buf[q + 8:q + 8 + nl]
                if _clean_name(name) is not None:
                    out.append((name, ino))
                    q += (8 + nl + 3) & ~3
                    continue
            q += 4

    def parse_dir_block(self, buf, live, stale, strict=False):
        """Entrées d'un bloc de répertoire linéaire (ou feuille htree). False si le bloc n'en est pas un."""
        n, p = len(buf), 0
        while p + 8 <= n:
            ino, rl = _u32(buf, p), self._rec_len(_u16(buf, p + 4))
            nl = buf[p + 6] if self.filetype else _u16(buf, p + 6)
            if rl < 8 or rl & 3 or p + rl > n or 8 + nl > rl or ino > self.inodes:
                if strict or p == 0:
                    return False
                self.issues.add("repertoire", "entrée de répertoire invalide", "entrées de répertoire invalides",
                                None, "fin du bloc ignorée")
                return True
            if p == 0 and ino == 0 and nl == 0 and rl == n:
                return True                                   # nœud d'index htree (ou bloc vide)
            name = buf[p + 8:p + 8 + nl]
            if ino and nl:
                live.append((name, ino))
            dx_root = p == 12 and name == b".." and rl == n - 12 and buf[24:28] == b"\0\0\0\0" and buf[29] == 8
            if not dx_root:
                self._stale(buf, p + ((8 + nl + 3) & ~3), p + rl, stale)
            p += rl
        return p == n or not strict

    def dir_listing(self, info, use_journal=False, blocks_out=None):
        """(entrées vivantes [(nom, inode)], entrées effacées retrouvées)."""
        live, stale = [], []
        if info["flags"] & FL_INLINE:
            data = self.inline_data(info)
            if len(data) >= 4:
                live.append((b"..", _u32(data, 0)))
                self._inline_entries(data[4:60], live, stale)
                if len(data) > 60:
                    self._inline_entries(data[60:], live, stale)
            return live, stale
        notes = set()
        exts, _bad = self.block_map(info, use_journal, notes)
        nb = -(-info["size"] // self.bs) if info["size"] else MAX_DIR_BLOCKS
        done = 0
        for s, p, n, unw in exts:
            if unw:
                continue
            for k in range(n):
                if s + k >= nb or done >= MAX_DIR_BLOCKS:
                    break
                done += 1
                blk = p + k
                if not self._valid_blk(blk):
                    continue
                if blocks_out is not None:
                    blocks_out.append(blk)
                b = _rd(self.r, self.off + blk * self.bs, self.bs, self.issues)
                if len(b) != self.bs:
                    continue
                if not self.parse_dir_block(b, live, stale):
                    self.issues.add("repertoire", "bloc de répertoire invalide", "blocs de répertoire invalides",
                                    "inode %d" % info["ino"], "entrées perdues")
        return live, stale

    def _inline_entries(self, buf, live, stale):
        p, n = 0, len(buf)
        while p + 8 <= n:
            ino, rl = _u32(buf, p), _u16(buf, p + 4)
            nl = buf[p + 6] if self.filetype else _u16(buf, p + 6)
            if rl < 8 or rl & 3 or p + rl > n or 8 + nl > rl:
                break
            if ino and nl:
                live.append((buf[p + 8:p + 8 + nl], ino))
            self._stale(buf, p + ((8 + nl + 3) & ~3), p + rl, stale)
            p += rl

    # ───────────────────────── parcours ─────────────────────────
    def _iter_inodes(self, stop):
        """Génère (ino, octets bruts) pour chaque emplacement non vide des tables d'inodes."""
        isz = self.isize
        zero = bytes(isz)
        for g in range(self.ngroups):
            if stop and stop():
                return
            gd = self._gd(g)
            if gd is None or gd["flags"] & BG_INODE_UNINIT:
                continue
            count = self.ipg
            if self.csum and gd["unused"] and gd["unused"] < self.ipg:
                # au-delà : jamais utilisés (table pas forcément initialisée) ; un bloc de marge
                count = min(self.ipg, self.ipg - gd["unused"] + self.bs // isz)
            base = self.off + gd["itable"] * self.bs
            done = 0
            while done < count:
                n = min(count - done, max(1, ITABLE_CHUNK // isz))
                buf = _rd(self.r, base + done * isz, n * isz, self.issues)
                for i in range(n):
                    raw = buf[i * isz:(i + 1) * isz]
                    if len(raw) < 128 or raw[0:2] == b"\0\0" or raw == zero:
                        continue
                    yield g * self.ipg + done + i + 1, raw
                done += n

    def _state(self, info):
        """« live » (en service) ou « gone » (supprimé)."""
        alloc = self._inode_allocated(info["ino"])
        if alloc is None:
            alloc = not info["dtime"]
        return "live" if alloc and info["links"] > 0 and not info["dtime"] else "gone"

    def _scan(self, include_live, stop):
        links, dotdot, dirs, files, current = {}, {}, set(), [], {}
        blk_owner = {}

        def add(child, parent, raw, prio):
            name = _clean_name(raw)
            if name is None or not 0 < child <= self.inodes or len(links) >= MAX_LINKS:
                return
            cur = links.get(child)
            if cur is None or prio < cur[0]:
                links[child] = (prio, parent, name)

        def do_dir(info, gone, use_journal):
            ino = info["ino"]
            dirs.add(ino)
            blocks = []
            try:
                live, stale = self.dir_listing(info, use_journal, blocks)
            except _PARSE_ERRORS:
                self.issues.add("repertoire", "répertoire illisible", "répertoires illisibles",
                                "inode %d" % ino, "structure invalide")
                return
            for b in blocks:
                blk_owner.setdefault(b, ino)
            for raw, child in live:
                if raw == b"..":
                    if child != ino:
                        dotdot.setdefault(ino, child)
                    continue
                add(child, ino, raw, 2 if gone else 0)
            for raw, child in stale:
                add(child, ino, raw, 2 if gone else 1)

        for ino, raw in self._iter_inodes(stop):
            if (ino < self.first_ino and ino != ROOT_INO) or ino in self.hidden:
                continue
            info = self.parse_inode(raw, ino)
            if info is None:
                continue
            kind = info["mode"] & S_IFMT
            st = self._state(info)
            current[ino] = (st, info["gen"], self.usable(info))
            if kind == S_IFDIR:
                if st == "live" or self.usable(info):
                    do_dir(info, st == "gone", False)
            elif kind in (S_IFREG, S_IFLNK):
                if st == "live":
                    if include_live:
                        files.append((ino, False, None, False))
                elif kind == S_IFREG and self.usable(info):
                    files.append((ino, True, None, False))

        # ── méthode 3 : copies d'inodes et de répertoires dans le journal ──
        jfiles = self._journal_scan(current, stop, do_dir)
        files += jfiles
        self._journal_dir_names(blk_owner, add, stop)
        return links, dotdot, dirs, files

    def _journal_scan(self, current, stop, do_dir):
        """Fichiers et dossiers supprimés retrouvés grâce aux copies journalisées des tables d'inodes."""
        idx = self._journal_index()
        if not idx:
            return []
        ipb = self.bs // self.isize
        best = {}                                         # ino -> (séquence, info)
        for blk in list(idx):
            if stop and stop():
                break
            own = self._block_owner_itable(blk)
            if own is None:
                continue
            g, k = own
            for seq, buf in self.journal_copies(blk):
                for i in range(ipb):
                    ino = g * self.ipg + k * ipb + i + 1
                    if ino < self.first_ino or ino > self.inodes or k * ipb + i >= self.ipg or ino in self.hidden:
                        continue
                    info = self.parse_inode(buf[i * self.isize:(i + 1) * self.isize], ino)
                    if info is None or info["mode"] & S_IFMT not in (S_IFREG, S_IFDIR):
                        continue
                    if not self.usable(info) or (info["mode"] & S_IFMT == S_IFREG and not info["size"]):
                        continue
                    cur = current.get(ino)
                    if cur is not None and cur[0] == "live" and cur[1] == info["gen"]:
                        continue                          # ancienne version du fichier vivant
                    if cur is not None and cur[0] == "gone" and cur[2]:
                        continue                          # déjà récupérable par l'inode lui-même
                    old = best.get(ino)
                    if old is None or seq > old[0]:
                        best[ino] = (seq, info)
        out = []
        for ino, (_seq, info) in sorted(best.items()):
            cur = current.get(ino)
            reused = cur is not None and cur[0] == "live"
            info["journal"] = True
            if info["mode"] & S_IFMT == S_IFDIR:
                if not reused:
                    do_dir(info, True, True)
            else:
                out.append((ino, True, info, reused))
        return out

    def _journal_dir_names(self, blk_owner, add, stop):
        """Noms retrouvés dans les copies journalisées des blocs de répertoire (avant effacement)."""
        idx = self._journal_index()
        tries = 0
        for blk, recs in idx.items():
            if stop and stop():
                break
            if self._block_owner_itable(blk) is not None:
                continue
            owner = blk_owner.get(blk)
            for _seq, buf in self.journal_copies(blk):
                tries += 1
                if tries > MAX_JOURNAL_DIR_TRIES:
                    return
                live, stale = [], []
                if not self.parse_dir_block(buf, live, stale, strict=True) or not (live or stale):
                    continue
                parent = owner
                for raw, child in live:
                    if raw == b"." and parent is None:
                        parent = child
                for raw, child in live + stale:
                    if raw not in (b".", b".."):
                        add(child, parent, raw, 2)

    # ───────────────────────── fichiers ─────────────────────────
    def _runs(self, info, exts, deleted, bad):
        bs, size = self.bs, info["size"]
        notes = []
        mapped_end = max((e[0] + e[2] for e in exts), default=0) * bs
        if not size and deleted:
            size = mapped_end
            notes.append("taille perdue : arrondie aux blocs")
        if size > max(self.total, mapped_end):
            self.issues.add("taille", "taille de fichier aberrante", "tailles de fichier aberrantes",
                            "inode %d" % info["ino"], "%d octets annoncés" % size)
            size = mapped_end
            notes.append("taille annoncée aberrante : limitée aux blocs")
        runs, pos, reused, unknown = [], 0, False, False

        def put(off, n):
            if n <= 0:
                return
            if runs and off is not None and runs[-1][0] is not None and runs[-1][0] + runs[-1][1] == off:
                runs[-1] = (runs[-1][0], runs[-1][1] + n)
            elif runs and off is None and runs[-1][0] is None:
                runs[-1] = (None, runs[-1][1] + n)
            else:
                runs.append((off, n))

        for s, p, n, unw in exts:
            start = s * bs
            if start >= size:
                break
            skip = max(0, pos - start)
            if skip >= n * bs:
                continue
            put(None, start + skip - pos)
            pos = max(pos, start + skip)
            ln = min(n * bs - skip, size - pos)
            inside = p >= self.first_data and p > 0 and p + n <= self.blocks
            if not unw and not inside:
                bad = True
            elif not unw and deleted:
                nblk = -(-(ln + skip) // bs)
                u, unk = self._range_state(p, nblk)
                reused = reused or u
                unknown = unknown or unk
            put(None if unw or not inside else self.off + p * bs + skip, ln)
            pos += ln
        put(None, size - pos)
        if bad:
            notes.append("structure abîmée : zones manquantes remplacées par des zéros")
            status = "partiel"
        elif not deleted:
            status = "intact"
        elif reused:
            status = "écrasé ?"
            notes.append("des blocs ont été réattribués depuis la suppression")
        else:
            status = "probable"
            if unknown:
                notes.append("occupation des blocs non vérifiée")
        return runs, size, status, notes

    def _path_of(self, ino, links, dotdot, dirs):
        parts, cur, seen, prio = [], ino, set(), 0
        while cur != ROOT_INO:
            if cur in seen or len(parts) > 64:
                return "_Orphelins/inode_%d" % ino, 3
            seen.add(cur)
            link = links.get(cur)
            if link and link[1] is not None:
                prio = max(prio, link[0])
                parts.append(link[2])
                cur = link[1]
            elif link:
                parts.append(link[2])
                return "_Orphelins/" + "/".join(reversed(parts)), 3
            elif cur in dirs and cur in dotdot and cur != ino:
                parts.append("dossier_%d" % cur)
                cur = dotdot[cur]
                prio = max(prio, 2)
            else:
                parts.append(("dossier_%d" % cur) if cur != ino else "fichier_%d" % ino)
                return "_Orphelins/" + "/".join(reversed(parts)), 3
        return "/".join(reversed(parts)), prio

    def _entry(self, ino, gone, info, reused, links, dotdot, dirs):
        from_journal = info is not None
        if info is None:
            info = self.read_inode(ino)
            if info is None:
                return None
        kind = info["mode"] & S_IFMT
        notes = set()
        data, runs = None, []
        bad = False
        if kind == S_IFLNK:
            if info["flags"] & FL_INLINE or (not info["flags"] & FL_EXTENTS and info["size"] < 60):
                data = (self.inline_data(info) if info["flags"] & FL_INLINE else info["iblock"])[:info["size"]]
                size, status, lst = len(data), "intact", []
            else:
                exts, bad = self.block_map(info, False, notes)
                runs, size, status, lst = self._runs(info, exts, False, bad)
            lst.append("lien symbolique")
        elif info["flags"] & FL_INLINE:
            data = self.inline_data(info)[:info["size"]]
            size = len(data)
            status, lst = ("probable" if gone else "intact"), ["données en ligne dans l'inode"]
        else:
            exts, bad = self.block_map(info, from_journal or gone, notes)
            if not exts and not bad:
                return None
            runs, size, status, lst = self._runs(info, exts, gone, bad)
        if info["flags"] & FL_ENCRYPT:
            lst.append("fichier chiffré (fscrypt) : contenu rendu tel quel")
        lst += sorted(notes)
        if from_journal:
            lst.append("inode retrouvé dans le journal")
        if reused:
            path, prio = "_Orphelins/inode_%d_ancien" % ino, 3
            lst.append("numéro d'inode réutilisé depuis par un autre fichier")
        else:
            path, prio = self._path_of(ino, links, dotdot, dirs)
        lst += {1: ["nom retrouvé dans l'espace libéré d'un répertoire"],
                2: ["nom retrouvé dans un répertoire supprimé ou dans le journal"],
                3: ["nom et dossier d'origine inconnus"]}.get(prio, []) if gone else []
        e = {"rec": ino, "ino": ino, "deleted": gone, "path": path, "size": size, "status": status,
             "runs": runs, "data": data, "note": " ; ".join(lst), "mtime": info["mtime"],
             "atime": info["atime"], "ctime": info["ctime"], "crtime": info["crtime"],
             "dtime": info["dtime"] if gone else None}
        if kind == S_IFLNK:
            e["symlink"] = True
        return e

    def walk(self, include_live=False, stop=None, limit=None):
        """Fichiers supprimés (et vivants si include_live) avec chemin d'origine, dates et fragments."""
        stop = stop or self.stop
        links, dotdot, dirs, files = self._scan(include_live, stop)
        out = []
        for ino, gone, info, reused in files:
            if stop and stop():
                break
            if limit and len(out) >= limit:
                break
            try:
                e = self._entry(ino, gone, info, reused, links, dotdot, dirs)
            except _PARSE_ERRORS:
                self.issues.add("inode", "inode illisible", "inodes illisibles", "inode %d" % ino, "structure invalide")
                continue
            if e is not None:
                out.append(e)
        return out

    def list_files(self, stop=None, limit=None):
        """Tous les fichiers (vivants et supprimés) avec nom, dossier et dates."""
        return self.walk(include_live=True, stop=stop, limit=limit)

    def extract(self, entry, dest):
        """Écrit un fichier de walk()/list_files() dans `dest` ; renvoie le nombre d'octets écrits."""
        from turbo import fs_undelete
        return fs_undelete.extract(self.r, entry, dest, self.issues)


def _enregistrer():
    from turbo import fs_detect, fs_vue
    ouvrir = fs_vue.ouvrir_avec(ExtVolume)
    for cle in ("ext2", "ext3", "ext4"):
        fs_detect.enregistrer(cle, ouvrir)


_enregistrer()
