"""Lecteur XFS en lecture seule (Python pur) : liste, extraction et récupération des fichiers supprimés.

Pris en charge :
  - superbloc « XFSB » (versions 4 et 5, tailles de bloc et d'inode quelconques), groupes d'allocation ;
  - inodes v1/v2 (XFS v4) et v3 (XFS v5), dates d'accès, de modification, de changement et de création
    (y compris le format « bigtime ») ;
  - données : extents en ligne dans l'inode et arbres b-tree (bmbt), extents non écrits et trous
    (rendus en zéros) ;
  - répertoires : courts (dans l'inode), à un bloc, à feuilles et à nœuds (parcours des blocs de
    données), répertoires eux-mêmes en b-tree ; les types de fichier (FTYPE) sont gérés ;
  - inodes libres : les clusters d'inodes sont lus via l'arbre d'inodes (inobt) de chaque groupe, avec
    repli par sondage si l'arbre est abîmé. Un inode libre dont le mode et les extents ont été
    conservés est un fichier supprimé récupérable ; son nom vient d'une entrée de répertoire (vivante,
    ou restée dans l'espace libéré d'un bloc de répertoire, ou dans un répertoire supprimé), sinon
    il est rangé dans « _Orphelins ». Les blocs sont comparés à l'arbre d'espace libre (bnobt) pour
    savoir s'ils ont été réattribués depuis la suppression.

Limite honnête : un noyau Linux vide en général les extents d'un inode quand il le libère ; la
récupération par inode ne réussit donc que si les extents sont encore là (volume non monté
proprement, journal non rejoué, inode libéré par un outil de réparation, copie ancienne). La recherche
par signature reste le recours dans tous les cas.

Interface identique aux autres volumes de fs_undelete : `kind`, `walk(include_live, stop, limit)`.
Chaque entrée : {path, size, deleted, status, runs=[(octet, longueur)], data, mtime, note} plus
atime, ctime, crtime et ino. status : « intact » (fichier vivant), « probable » (blocs encore libres),
« écrasé ? » (blocs réattribués), « partiel » (extents invalides).
"""
import bisect
import struct

from turbo.dense_logger import Issues
from turbo.fs_undelete import MODULE, _PARSE_ERRORS, _rd, _size_of

MAGIC = b"XFSB"
S_IFMT, S_IFREG, S_IFDIR = 0o170000, 0o100000, 0o040000
FMT_LOCAL, FMT_EXTENTS, FMT_BTREE = 2, 3, 4
DIR_LEAF_OFFSET = 1 << 35             # au-delà : feuilles et index libres du répertoire, pas des données
MAX_EXTENTS = 1 << 20                 # extents lus pour un seul fichier
MAX_BLOCKS_VISITED = 1 << 20          # blocs d'un arbre parcourus (garde-fou contre les boucles)
MAX_DIR_BLOCKS = 1 << 20
MAX_LINKS = 4_000_000
MAX_PROBES_PER_AG = 1 << 18           # sondage de secours : chunks d'inodes essayés par groupe
MAX_NAME = 255

_DIR_MAGICS_BLOCK = (b"XD2B", b"XDB3")
_DIR_MAGICS_DATA = (b"XD2D", b"XDD3")
_BMAP_MAGICS = (b"BMAP", b"BMA3")
_INOBT_MAGICS = (b"IABT", b"IAB3")
_BNOBT_MAGICS = (b"ABTB", b"AB3B")


def _u(b, off, n):
    return int.from_bytes(b[off:off + n], "big")


def _clean_name(raw):
    """Nom de répertoire utilisable (octets) ou None."""
    if not raw or len(raw) > MAX_NAME or b"/" in raw or b"\x00" in raw or raw in (b".", b".."):
        return None
    if any(c < 0x20 or c == 0x7F for c in raw):
        return None
    return raw.decode("utf-8", "replace")


def looks_like_xfs(b):
    """Vrai si l'en-tête (premiers octets d'un volume) ressemble à un superbloc XFS."""
    return len(b) >= 512 and b[0:4] == MAGIC


class XfsVolume:
    kind = "XFS"

    def __init__(self, reader, offset=0, issues=None):
        self.r, self.off = reader, offset
        self.issues = issues if issues is not None else Issues(MODULE)
        b = _rd(reader, offset, 512, self.issues)
        if len(b) < 264 or b[0:4] != MAGIC:
            raise ValueError("superbloc XFS invalide")
        self.bs = _u(b, 4, 4)
        self.dblocks = _u(b, 8, 8)
        self.rootino = _u(b, 56, 8)
        self.agblocks = _u(b, 84, 4)
        self.agcount = _u(b, 88, 4)
        vnum = _u(b, 100, 2)
        self.version = vnum & 0xF
        self.sectsize = _u(b, 102, 2)
        self.isize = _u(b, 104, 2)
        inopblock = _u(b, 106, 2)
        self.label = b[108:120].split(b"\0")[0].decode("utf-8", "replace")
        blocklog, sectlog, inodelog, inopblog, agblklog = b[120], b[121], b[122], b[123], b[124]
        self.dirblklog = b[192]
        if self.version not in (4, 5):
            raise ValueError("version XFS non prise en charge (%d)" % self.version)
        if self.bs < 512 or self.bs > 65536 or self.bs & (self.bs - 1) or (1 << blocklog) != self.bs:
            raise ValueError("taille de bloc XFS invalide")
        if self.sectsize < 512 or self.sectsize > self.bs or self.sectsize & (self.sectsize - 1) \
                or (1 << sectlog) != self.sectsize:
            raise ValueError("taille de secteur XFS invalide")
        if self.isize < 128 or self.isize > min(2048, self.bs) or self.isize & (self.isize - 1) \
                or (1 << inodelog) != self.isize or inopblock != self.bs // self.isize \
                or (1 << inopblog) != inopblock:
            raise ValueError("taille d'inode XFS invalide")
        if not self.agblocks or not 0 < self.agcount <= 1 << 20 or self.agblocks > 1 << 32:
            raise ValueError("groupes d'allocation XFS invalides")
        if agblklog != (self.agblocks - 1).bit_length() or not (
                self.agblocks * (self.agcount - 1) < self.dblocks <= self.agblocks * self.agcount):
            raise ValueError("géométrie XFS incohérente")
        if (self.bs << self.dirblklog) > 65536:
            raise ValueError("taille de bloc de répertoire XFS invalide")
        self.agblklog, self.inopblog, self.inopb = agblklog, inopblog, inopblock
        self.inoshift = agblklog + inopblog
        self.dirblksize = self.bs << self.dirblklog
        features2 = _u(b, 200, 4) | _u(b, 204, 4)
        self.bigtime = self.sparse = False
        if self.version == 5:
            incompat = _u(b, 216, 4)
            self.ftype = bool(incompat & 0x1)
            self.sparse = bool(incompat & 0x2)
            self.bigtime = bool(incompat & 0x8)
            if incompat & 0x10:
                self.issues.add("repair", "volume marqué « à réparer »", "volumes marqués « à réparer »",
                                None, "xfs_repair n'a pas terminé : certaines structures peuvent être fausses")
        else:
            self.ftype = bool(features2 & 0x200)
        self.total = self.dblocks * self.bs
        size = _size_of(reader)
        if size and offset + self.total > size:
            self.issues.add("tronque", "volume XFS tronqué", "volumes XFS tronqués", None,
                            "%d octets annoncés, %d disponibles" % (self.total, max(0, size - offset)))
        self._free = {}

    # ───────────────────────── adresses ─────────────────────────
    def _ag_abs(self, agno):
        return self.off + agno * self.agblocks * self.bs

    def _fsb_abs(self, fsb, count=1):
        """Octet absolu d'un numéro de bloc (agno, agbno), ou None s'il sort du volume."""
        agno, agbno = fsb >> self.agblklog, fsb & ((1 << self.agblklog) - 1)
        if agno >= self.agcount or agbno >= self.agblocks or agbno + count > self.agblocks \
                or agno * self.agblocks + agbno + count > self.dblocks:
            return None
        return self.off + (agno * self.agblocks + agbno) * self.bs

    def _ino_abs(self, ino):
        agno, agino = ino >> self.inoshift, ino & ((1 << self.inoshift) - 1)
        agbno = agino >> self.inopblog
        if agno >= self.agcount or agbno >= self.agblocks or agno * self.agblocks + agbno >= self.dblocks:
            return None
        return self.off + (agno * self.agblocks + agbno) * self.bs + (agino & (self.inopb - 1)) * self.isize

    def _ino_valid(self, ino):
        return 0 < ino and self._ino_abs(ino) is not None

    # ───────────────────────── inodes ─────────────────────────
    def _ts(self, raw, bigtime):
        """Date d'un inode (8 octets) en secondes Unix (float), ou None."""
        try:
            if bigtime:
                v = int.from_bytes(raw, "big")
                sec = v // 1000000000 - (1 << 31)
                nsec = v % 1000000000
            else:
                sec = struct.unpack(">i", raw[:4])[0]
                nsec = int.from_bytes(raw[4:8], "big")
            if not 0 <= sec < 1 << 33:
                return None
            return sec + (nsec / 1e9 if nsec < 1000000000 else 0)
        except (struct.error, OverflowError):
            return None

    def parse_inode(self, b, ino):
        """Décode le noyau d'un inode (octets bruts), ou None si ce n'est pas un inode valable."""
        if len(b) < self.isize or b[0:2] != b"IN":
            return None
        mode, ver, fmt = _u(b, 2, 2), b[4], b[5]
        if ver not in (1, 2, 3):
            return None
        core = 176 if ver == 3 else 100
        if ver == 3 and (self.isize < 176 or _u(b, 152, 8) != ino):
            return None                      # copie périmée ou inode d'un autre numéro
        forkoff = b[82]
        fsz = forkoff * 8 if forkoff else self.isize - core
        if core + fsz > self.isize or fsz <= 0:
            return None
        flags2 = _u(b, 120, 8) if ver == 3 else 0
        big = bool(self.bigtime and flags2 & 0x8)
        return {
            "ino": ino, "mode": mode, "ver": ver, "fmt": fmt,
            "nlink": _u(b, 16, 4) if ver >= 2 else _u(b, 6, 2),
            "size": _u(b, 56, 8), "nblocks": _u(b, 64, 8), "nextents": _u(b, 76, 4),
            "atime": self._ts(b[32:40], big), "mtime": self._ts(b[40:48], big), "ctime": self._ts(b[48:56], big),
            "crtime": self._ts(b[144:152], big) if ver == 3 else None,
            "fork": b[core:core + fsz],
        }

    def read_inode(self, ino):
        loc = self._ino_abs(ino)
        if loc is None:
            return None
        return self.parse_inode(_rd(self.r, loc, self.isize, self.issues), ino)

    # ───────────────────────── extents ─────────────────────────
    @staticmethod
    def _decode_extent(rec):
        v = int.from_bytes(rec, "big")
        return ((v >> 73) & ((1 << 54) - 1), (v >> 21) & ((1 << 52) - 1), v & ((1 << 21) - 1), bool(v >> 127))

    def _bmbt_walk(self, info, ino):
        fork = info["fork"]
        level, nrecs = _u(fork, 0, 2), _u(fork, 2, 2)
        if not 0 < level <= 9:
            raise ValueError("niveau b-tree invalide")
        maxrecs = (len(fork) - 4) // 16
        nrecs = min(nrecs, maxrecs)
        ptrs = [_u(fork, 4 + maxrecs * 8 + 8 * i, 8) for i in range(nrecs)]
        out, seen = [], set()
        stack = [(p, level - 1) for p in reversed(ptrs)]
        while stack:
            fsb, lvl = stack.pop()
            if fsb in seen or len(seen) >= MAX_BLOCKS_VISITED:
                self.issues.add("btree", "arbre b-tree en boucle ou démesuré", "arbres b-tree en boucle ou démesurés",
                                "inode %d" % ino, "parcours arrêté")
                break
            seen.add(fsb)
            at = self._fsb_abs(fsb)
            blk = _rd(self.r, at, self.bs, self.issues) if at is not None else b""
            if len(blk) < self.bs or blk[0:4] not in _BMAP_MAGICS or _u(blk, 4, 2) != lvl:
                self.issues.add("btree", "bloc b-tree illisible ou invalide", "blocs b-tree illisibles ou invalides",
                                "inode %d" % ino, "extents manquants")
                continue
            hdr = 72 if blk[0:4] == b"BMA3" else 24
            n = _u(blk, 6, 2)
            if lvl == 0:
                n = min(n, (self.bs - hdr) // 16)
                out += [blk[hdr + 16 * i:hdr + 16 * i + 16] for i in range(n)]
                if len(out) > MAX_EXTENTS:
                    break
            else:
                mx = (self.bs - hdr) // 16
                n = min(n, mx)
                stack += [(_u(blk, hdr + mx * 8 + 8 * i, 8), lvl - 1) for i in reversed(range(n))]
        return out

    def extents(self, info):
        """Extents d'un inode : liste triée de (début logique en blocs, bloc de départ, nombre, non écrit)."""
        fmt = info["fmt"]
        if fmt == FMT_EXTENTS:
            fork = info["fork"]
            n = min(info["nextents"], len(fork) // 16, MAX_EXTENTS)
            if info["nextents"] * 16 > len(fork):
                self.issues.add("extents", "liste d'extents tronquée", "listes d'extents tronquées",
                                "inode %d" % info["ino"], "%d extents annoncés" % info["nextents"])
            recs = [fork[16 * i:16 * i + 16] for i in range(n)]
        elif fmt == FMT_BTREE:
            recs = self._bmbt_walk(info, info["ino"])
        else:
            return []
        exts = [self._decode_extent(r) for r in recs]
        exts = [e for e in exts if e[2] > 0]
        exts.sort()
        return exts

    # ───────────────────────── répertoires ─────────────────────────
    def _sf_entries(self, info):
        data = info["fork"][:min(info["size"], len(info["fork"]))]
        out = []
        try:
            count, i8 = data[0], data[1]
            isz = 8 if i8 else 4
            parent = _u(data, 2, isz)
            pos = 2 + isz
            for _ in range(count):
                nl = data[pos]
                pos += 3                                  # longueur + décalage (2 octets)
                name = data[pos:pos + nl]
                pos += nl + (1 if self.ftype else 0)
                if pos + isz > len(data) or len(name) != nl:
                    raise IndexError
                out.append((name, _u(data, pos, isz)))
                pos += isz
        except IndexError:
            self.issues.add("repertoire", "répertoire court tronqué", "répertoires courts tronqués",
                            "inode %d" % info["ino"], "entrées incomplètes")
            parent = _u(data, 2, 4) if len(data) >= 6 else None
        return parent, out

    def _stale_names(self, buf, pos, ln, out):
        """Noms restés dans une zone libérée d'un bloc de répertoire (seuls les 4 premiers octets sont perdus)."""
        end, q, first, ft = pos + ln, pos, True, 1 if self.ftype else 0
        while q + 16 <= end:
            ino = _u(buf, q + 4, 4) if first else _u(buf, q, 8)
            nl = buf[q + 8]
            esz = (8 + 1 + nl + ft + 2 + 7) & ~7
            name = _clean_name(buf[q + 9:q + 9 + nl])
            if not nl or q + esz > end or name is None or not 0 < ino < 1 << 56:
                break
            out.append((buf[q + 9:q + 9 + nl], ino))
            q += esz
            first = False

    def _dir_block(self, buf, live, stale):
        """Entrées d'un bloc de données de répertoire. Renvoie False si le bloc n'en est pas un."""
        magic = buf[0:4]
        is_block = magic in _DIR_MAGICS_BLOCK
        if not is_block and magic not in _DIR_MAGICS_DATA:
            return False
        pos = 64 if magic in (b"XDB3", b"XDD3") else 16
        end = len(buf)
        if is_block:
            cnt = _u(buf, end - 8, 4)
            end = end - 8 - cnt * 8 if 8 + cnt * 8 <= end - pos else end - 8
        ft = 1 if self.ftype else 0
        while pos + 8 <= end:
            if buf[pos:pos + 2] == b"\xff\xff":
                ln = _u(buf, pos + 2, 2)
                if ln < 8 or ln % 8 or pos + ln > end:
                    break
                self._stale_names(buf, pos, ln, stale)
                pos += ln
                continue
            nl = buf[pos + 8]
            esz = (8 + 1 + nl + ft + 2 + 7) & ~7
            if not nl or pos + esz > end:
                break
            live.append((buf[pos + 9:pos + 9 + nl], _u(buf, pos, 8)))
            pos += esz
        return True

    def _logical_reader(self, exts):
        """Lecture d'un bloc logique d'un fichier : octets ou None (trou, extent non écrit, hors volume)."""
        starts = [e[0] for e in exts]

        def read(lb):
            i = bisect.bisect_right(starts, lb) - 1
            if i < 0:
                return None
            s, fsb, n, unw = exts[i]
            if lb >= s + n or unw:
                return None
            at = self._fsb_abs(fsb + lb - s)
            return _rd(self.r, at, self.bs, self.issues) if at is not None else None
        return read

    def dir_listing(self, info):
        """(inode parent ou None, entrées vivantes [(nom en octets, inode)], entrées retrouvées dans l'espace libéré)."""
        live, stale = [], []
        if info["fmt"] == FMT_LOCAL:
            parent, live = self._sf_entries(info)
            return parent, live, stale
        exts = [e for e in self.extents(info) if e[0] * self.bs < DIR_LEAF_OFFSET and not e[3]]
        per = 1 << self.dirblklog
        reader = self._logical_reader(exts)
        done = 0
        for s, _fsb, n, _unw in exts:
            lb = -(-s // per) * per
            while lb < s + n:
                done += 1
                if done > MAX_DIR_BLOCKS:
                    return None, live, stale
                parts = [reader(lb + k) for k in range(per)]
                if all(p is not None and len(p) == self.bs for p in parts):
                    if not self._dir_block(b"".join(parts), live, stale):
                        self.issues.add("repertoire", "bloc de répertoire invalide", "blocs de répertoire invalides",
                                        "inode %d" % info["ino"], "signature inconnue")
                else:
                    self.issues.add("repertoire", "bloc de répertoire illisible", "blocs de répertoire illisibles",
                                    "inode %d" % info["ino"], "entrées perdues")
                lb += per
        return None, live, stale

    # ───────────────────────── arbres courts (inobt, bnobt) ─────────────────────────
    def _sbtree(self, agno, root, level, magics, keysz, recsz):
        """Enregistrements feuilles d'un arbre de groupe (liste d'octets) ; ValueError si l'arbre est inutilisable."""
        if not 0 < root < self.agblocks or not 0 < level <= 12:
            raise ValueError("racine invalide")
        out, seen = [], set()
        stack = [(root, level - 1)]
        while stack:
            agbno, lvl = stack.pop()
            if agbno in seen or len(seen) >= MAX_BLOCKS_VISITED or agbno >= self.agblocks:
                raise ValueError("arbre en boucle")
            seen.add(agbno)
            blk = _rd(self.r, self._ag_abs(agno) + agbno * self.bs, self.bs, self.issues)
            if len(blk) < self.bs or blk[0:4] not in magics or _u(blk, 4, 2) != lvl:
                raise ValueError("bloc d'arbre invalide")
            hdr = 56 if blk[0:4] in (b"IAB3", b"AB3B") else 16
            n = _u(blk, 6, 2)
            if lvl == 0:
                n = min(n, (self.bs - hdr) // recsz)
                out += [blk[hdr + recsz * i:hdr + recsz * (i + 1)] for i in range(n)]
            else:
                mx = (self.bs - hdr) // (keysz + 4)
                n = min(n, mx)
                stack += [(_u(blk, hdr + mx * keysz + 4 * i, 4), lvl - 1) for i in reversed(range(n))]
        return out

    def _inobt_chunks(self, agno):
        """[(numéro d'inode dans le groupe, masque des libres, masque des trous)] ou None si l'arbre est inutilisable."""
        agi = _rd(self.r, self._ag_abs(agno) + 2 * self.sectsize, 64, self.issues)
        try:
            if agi[0:4] != b"XAGI":
                raise ValueError("AGI invalide")
            recs = self._sbtree(agno, _u(agi, 20, 4), _u(agi, 24, 4), _INOBT_MAGICS, 4, 16)
        except ValueError as e:
            self.issues.add("inobt", "arbre d'inodes illisible", "arbres d'inodes illisibles",
                            "groupe %d" % agno, "%s : sondage des clusters d'inodes" % e)
            return None
        out = []
        for r in recs:
            agino = _u(r, 0, 4)
            hole = _u(r, 4, 2) if self.sparse else 0
            out.append((agino, _u(r, 8, 8), hole))
        return out

    def _probe_chunks(self, agno):
        """Repli : cherche les clusters d'inodes sans l'arbre (premier inode de chaque cluster possible)."""
        step = max(1, 64 * self.isize // self.bs)
        base = self._ag_abs(agno)
        nblocks = min(self.agblocks, self.dblocks - agno * self.agblocks)
        out, probes = [], 0
        for agbno in range(0, nblocks, step):
            probes += 1
            if probes > MAX_PROBES_PER_AG:
                self.issues.add("sondage", "groupe sondé en partie seulement", "groupes sondés en partie seulement",
                                "groupe %d" % agno, "limite de %d clusters atteinte" % MAX_PROBES_PER_AG)
                break
            head = _rd(self.r, base + agbno * self.bs, 4, None)
            if head[0:2] == b"IN" and _u(head, 2, 2) >> 12 in (0x8, 0x4, 0xA, 0x2, 0x6, 0xC, 0x1):
                out.append((agbno << self.inopblog, None, 0))
        return out

    def _scan(self, include_live, stop):
        """Parcourt tous les inodes. Renvoie (liens, parents « .. », candidats fichiers, répertoires)."""
        links, dotdot, files, dirs = {}, {}, [], set()

        def add(child, parent, raw, prio):
            name = _clean_name(raw)
            if name is None or not self._ino_valid(child) or len(links) >= MAX_LINKS:
                return
            cur = links.get(child)
            if cur is None or prio < cur[0]:
                links[child] = (prio, parent, name)

        for agno in range(self.agcount):
            if stop and stop():
                break
            chunks = self._inobt_chunks(agno)
            if chunks is None:
                chunks = self._probe_chunks(agno)
            for agino, free, hole in chunks:
                if stop and stop():
                    break
                if agino >> self.inopblog >= self.agblocks:
                    continue
                first = self._ino_abs((agno << self.inoshift) | agino)
                if first is None:
                    continue
                full = 64 * self.isize
                buf = _rd(self.r, first, full, self.issues)
                for i in range(64):
                    if hole >> (i // 4) & 1:
                        continue
                    o = i * self.isize
                    raw = buf[o:o + self.isize]
                    if len(raw) < self.isize:
                        raw = _rd(self.r, first + o, self.isize, self.issues)
                    if raw[0:2] != b"IN" or raw[2:4] == b"\0\0":
                        continue                          # libre et vidé, ou illisible
                    ino = (agno << self.inoshift) | (agino + i)
                    info = self.parse_inode(raw, ino)
                    if info is None:
                        continue
                    isfree = bool(free >> i & 1) if free is not None else info["nlink"] == 0
                    gone = isfree or info["nlink"] == 0
                    kind = info["mode"] & S_IFMT
                    if kind == S_IFDIR and info["fmt"] in (FMT_LOCAL, FMT_EXTENTS, FMT_BTREE):
                        dirs.add(ino)
                        try:
                            parent, live, stale = self.dir_listing(info)
                        except _PARSE_ERRORS:
                            self.issues.add("repertoire", "répertoire illisible", "répertoires illisibles",
                                            "inode %d" % ino, "structure invalide")
                            continue
                        if parent is not None and self._ino_valid(parent):
                            dotdot[ino] = parent
                        for raw_name, child in live:
                            if raw_name == b"..":
                                dotdot.setdefault(ino, child)
                            add(child, ino, raw_name, 2 if gone else 0)
                        for raw_name, child in stale:
                            add(child, ino, raw_name, 2 if gone else 1)
                    elif kind == S_IFREG and info["fmt"] in (FMT_EXTENTS, FMT_BTREE) \
                            and info["nextents"] > 0 and info["size"] > 0:
                        if gone or include_live:
                            files.append((ino, gone))
        return links, dotdot, files, dirs

    # ───────────────────────── espace libre (bnobt) ─────────────────────────
    def _free_map(self, agno):
        """Extents libres d'un groupe : ([débuts], [fins]) triés et fusionnés, ou None si l'arbre est illisible."""
        if agno in self._free:
            return self._free[agno]
        res = None
        agf = _rd(self.r, self._ag_abs(agno) + self.sectsize, 64, self.issues)
        try:
            if agf[0:4] != b"XAGF":
                raise ValueError("AGF invalide")
            recs = self._sbtree(agno, _u(agf, 16, 4), _u(agf, 28, 4), _BNOBT_MAGICS, 8, 8)
            ext = sorted((_u(r, 0, 4), _u(r, 0, 4) + _u(r, 4, 4)) for r in recs if _u(r, 4, 4))
            starts, ends = [], []
            for s, e in ext:
                if ends and s <= ends[-1]:
                    ends[-1] = max(ends[-1], e)
                else:
                    starts.append(s)
                    ends.append(e)
            res = (starts, ends)
        except ValueError:
            self.issues.add("bnobt", "arbre d'espace libre illisible", "arbres d'espace libre illisibles",
                            "groupe %d" % agno, "réattribution des blocs non vérifiable")
        self._free[agno] = res
        return res

    def _all_free(self, fsb, count):
        """Vrai/faux si les blocs sont tous libres ; None si on ne peut pas le savoir."""
        agno, agbno = fsb >> self.agblklog, fsb & ((1 << self.agblklog) - 1)
        if agno >= self.agcount:
            return None
        fm = self._free_map(agno)
        if fm is None:
            return None
        i = bisect.bisect_right(fm[0], agbno) - 1
        return i >= 0 and fm[1][i] >= agbno + count

    # ───────────────────────── fichiers ─────────────────────────
    def _runs(self, info, exts, deleted):
        """Fragments en octets d'un fichier. Renvoie (runs, taille, statut, note)."""
        bs, size = self.bs, info["size"]
        notes, bad, reused, unknown = [], False, False, False
        mapped_end = max((e[0] + e[2] for e in exts), default=0) * bs
        if size > max(self.total, mapped_end):
            self.issues.add("taille", "taille de fichier aberrante", "tailles de fichier aberrantes",
                            "inode %d" % info["ino"], "%d octets annoncés pour un volume de %d" % (size, self.total))
            size = mapped_end
            notes.append("taille annoncée aberrante : limitée aux extents")
        runs, pos = [], 0

        def put(off, n):
            if n <= 0:
                return
            if runs and off is not None and runs[-1][0] is not None and runs[-1][0] + runs[-1][1] == off:
                runs[-1] = (runs[-1][0], runs[-1][1] + n)
            elif runs and off is None and runs[-1][0] is None:
                runs[-1] = (None, runs[-1][1] + n)
            else:
                runs.append((off, n))

        for s, fsb, n, unw in exts:
            start = s * bs
            if start >= size:
                break
            skip = max(0, pos - start)                    # chevauchement (structure abîmée)
            if skip >= n * bs:
                continue
            put(None, start + skip - pos)
            pos = max(pos, start + skip)
            ln = min(n * bs - skip, size - pos)
            at = None if unw else self._fsb_abs(fsb, n)
            if not unw and at is None:
                bad = True
            elif not unw and deleted:
                free = self._all_free(fsb, n)
                reused = reused or free is False
                unknown = unknown or free is None
            put(None if unw or at is None else at + skip, ln)
            pos += ln
        put(None, size - pos)
        if bad:
            notes.append("extents hors du volume remplacés par des zéros")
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

    def _path_of(self, ino, links, dotdot, dirs, root):
        """(chemin, priorité du nom) : chemin complet, ou sous « _Orphelins » si la chaîne est rompue."""
        parts, cur, seen, prio = [], ino, set(), 0
        while cur != root:
            if cur in seen or len(parts) > 64:
                return "_Orphelins/inode_%d" % ino, 3
            seen.add(cur)
            link = links.get(cur)
            if link:
                prio = max(prio, link[0])
                parts.append(link[2])
                cur = link[1]
            elif cur in dirs and cur in dotdot and cur != ino:
                parts.append("dossier_%d" % cur)
                cur = dotdot[cur]
                prio = max(prio, 2)
            else:
                parts.append(("dossier_%d" % cur) if cur != ino else "fichier_%d" % ino)
                return "_Orphelins/" + "/".join(reversed(parts)), 3
        return "/".join(reversed(parts)), prio

    def walk(self, include_live=False, stop=None, limit=None):
        """Fichiers supprimés (et vivants si include_live) avec chemin d'origine, dates et fragments."""
        links, dotdot, files, dirs = self._scan(include_live, stop)
        out = []
        for ino, gone in files:
            if stop and stop():
                break
            if limit and len(out) >= limit:
                break
            info = self.read_inode(ino)
            if info is None or info["mode"] & S_IFMT != S_IFREG:
                continue
            try:
                exts = self.extents(info)
                if not exts:
                    continue
                runs, size, status, notes = self._runs(info, exts, gone)
            except _PARSE_ERRORS:
                self.issues.add("inode", "inode illisible", "inodes illisibles", "inode %d" % ino, "structure invalide")
                continue
            path, prio = self._path_of(ino, links, dotdot, dirs, self.rootino)
            notes += {1: ["nom retrouvé dans l'espace libéré d'un répertoire"],
                      2: ["nom retrouvé dans un répertoire supprimé"],
                      3: ["nom et dossier d'origine inconnus"]}.get(prio, [])
            out.append({"rec": ino, "ino": ino, "deleted": gone, "path": path, "size": size, "status": status,
                        "runs": runs, "data": None, "note": " ; ".join(notes), "mtime": info["mtime"],
                        "atime": info["atime"], "ctime": info["ctime"], "crtime": info["crtime"]})
        return out

    def list_files(self, stop=None, limit=None):
        """Tous les fichiers (vivants et supprimés) avec nom, dossier et dates."""
        return self.walk(include_live=True, stop=stop, limit=limit)

    def extract(self, entry, dest):
        """Écrit un fichier de walk()/list_files() dans `dest` ; renvoie le nombre d'octets écrits."""
        from turbo import fs_undelete
        return fs_undelete.extract(self.r, entry, dest, self.issues)
