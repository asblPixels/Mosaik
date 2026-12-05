"""Fabrication d'images XFS synthétiques (Python pur) pour les tests du lecteur turbo/fs_xfs.py.

mkfs.xfs n'est pas toujours disponible : ce constructeur écrit à la main un XFS minimal mais conforme
à ce que lit le moteur : superbloc, AGF/AGI, arbres d'espace libre et d'inodes, clusters d'inodes,
répertoires courts / à un bloc / à feuilles (et en b-tree), extents en ligne ou en b-tree, extents
non écrits, trous, fichiers supprimés dont l'inode et les extents sont conservés. XFS v4 et v5
(sans somme de contrôle : le lecteur ne les vérifie pas).
"""
import struct

NULL32 = 0xFFFFFFFF
NULL64 = 0xFFFFFFFFFFFFFFFF
DIR_LEAF_LB = (1 << 35)          # décalage (en octets) des feuilles d'un répertoire


def be(n, v):
    return int(v).to_bytes(n, "big")


class Node:
    def __init__(self, img, kind, path, ino, ag, mode):
        self.img, self.kind, self.path, self.ino, self.ag, self.mode = img, kind, path, ino, ag, mode
        self.children = []              # répertoires : {"name", "node", "gone"}
        self.deleted = False
        self.expected = b""
        self.opts = {}


class XfsImage:
    def __init__(self, v5=True, ftype=True, bs=4096, isize=None, agblocks=256, agcount=2, dirblklog=0,
                 bigtime=False, sparse=False, tree_split=0):
        self.v5, self.ftype, self.bs = v5, ftype, bs
        self.isize = isize or (512 if v5 else 256)
        self.agblocks, self.agcount, self.dirblklog = agblocks, agcount, dirblklog
        self.bigtime = bigtime and v5
        self.sparse = sparse and v5
        self.tree_split = tree_split           # >0 : arbres de groupe sur 2 niveaux (feuilles de n enregistrements)
        self.agblklog = (agblocks - 1).bit_length()
        self.inopb = bs // self.isize
        self.inopblog = self.inopb.bit_length() - 1
        self.chunk_blocks = max(1, 64 * self.isize // bs)
        self.used = [set(range(4)) for _ in range(agcount)]          # blocs réservés : en-têtes et racines d'arbres
        self.chunks = [[] for _ in range(agcount)]                   # [(agbno, {slot: Node})]
        self.disk = {}                                                # bloc absolu -> octets
        self.nodes = {}
        self.freed_blocks = set()                                     # (ag, agbno) rendus libres (fichiers supprimés)
        self.root = self._new_node("dir", "", 0, S_IFDIR | 0o755)

    # ───────────── allocation ─────────────
    def _alloc(self, ag, n, align=1):
        used = self.used[ag]
        b = 4
        while True:
            b = -(-b // align) * align
            if b + n > self.agblocks:
                raise RuntimeError("groupe %d plein" % ag)
            if not any(x in used for x in range(b, b + n)):
                used.update(range(b, b + n))
                return b
            b += 1

    def _write(self, ag, agbno, data):
        for i in range(0, len(data), self.bs):
            self.disk[(ag, agbno + i // self.bs)] = bytes(data[i:i + self.bs]).ljust(self.bs, b"\0")

    def _new_node(self, kind, path, ag, mode):
        for ci, (cb, slots) in enumerate(self.chunks[ag]):
            if len(slots) < 64:
                break
        else:
            cb = self._alloc(ag, self.chunk_blocks, self.chunk_blocks)
            slots = {}
            self.chunks[ag].append((cb, slots))
        slot = len(slots)
        ino = (ag << (self.agblklog + self.inopblog)) | ((cb << self.inopblog) + slot)
        n = Node(self, kind, path, ino, ag, mode)
        slots[slot] = n
        self.nodes[path] = n
        return n

    def _fsb(self, ag, agbno):
        return (ag << self.agblklog) | agbno

    # ───────────── API ─────────────
    def _parent(self, path):
        parent, _, name = path.rpartition("/")
        return self.nodes[parent], name

    def mkdir(self, path, fmt="auto", ag=0, deleted=False, btree=False):
        par, name = self._parent(path)
        n = self._new_node("dir", path, ag, S_IFDIR | 0o755)
        n.opts = {"fmt": fmt, "btree": btree}
        n.deleted = deleted
        par.children.append({"name": name, "node": n, "gone": deleted})
        return n

    def add_file(self, path, data, ag=0, deleted=False, fragments=1, holes=0, tail=0, btree=False,
                 levels=1, reuse=False, wipe=False, name_kept=False, mtime=None):
        """Ajoute un fichier. deleted : inode libéré (nom retiré du répertoire) mais extents conservés ;
        wipe : comme un noyau Linux (mode et extents vidés : irrécupérable) ; reuse : blocs réattribués ;
        name_kept : l'entrée de répertoire reste (cas d'un fichier d'un répertoire lui-même supprimé)."""
        par, name = self._parent(path)
        n = self._new_node("file", path, ag, S_IFREG | 0o644)
        n.deleted = deleted
        bs = self.bs
        nb = -(-len(data) // bs) if data else 0
        per = [nb // fragments + (1 if i < nb % fragments else 0) for i in range(fragments)]
        per = [p for p in per if p]
        exts, expected, lb, off = [], bytearray(), 0, 0
        for i, cnt in enumerate(per):
            if i == len(per) - 1 and holes:
                lb += holes
                expected += bytes(holes * bs)
            blk = self._alloc(ag, cnt)
            chunk = data[off:off + cnt * bs]
            self._write(ag, blk, chunk)
            off += cnt * bs
            expected += chunk
            exts.append((lb, self._fsb(ag, blk), cnt, False))
            lb += cnt
            if fragments > 1:
                self._alloc(ag, 1)                   # bloc voisin occupé : force la fragmentation
        if tail:
            blk = self._alloc(ag, tail)
            exts.append((lb, self._fsb(ag, blk), tail, True))
            expected += bytes(-len(expected) % bs) + bytes(tail * bs)
            lb += tail
        n.expected = bytes(expected)
        n.size = len(expected)
        n.exts = exts
        n.opts = {"btree": btree, "levels": levels, "wipe": wipe, "mtime": mtime}
        if deleted and not reuse:
            for e in exts:
                self.freed_blocks.update((ag, b) for b in range((e[1] & ((1 << self.agblklog) - 1)),
                                                                  (e[1] & ((1 << self.agblklog) - 1)) + e[2]))
        par.children.append({"name": name, "node": n, "gone": deleted and not name_kept})
        return n

    # ───────────── sérialisation ─────────────
    def _times(self, n):
        sec = n.opts.get("mtime") or (1700000000 + (n.ino & 0xFFFF))
        out = b""
        for s in (sec - 100, sec, sec + 50):                      # atime, mtime, ctime
            out += (be(8, (s + (1 << 31)) * 1000000000 + 123) if self.bigtime
                    else struct.pack(">iI", s, 123))
        return out, sec

    def _inode_bytes(self, n, fmt, fork, size, nblocks, nextents, nlink, forkoff=0):
        b = bytearray(self.isize)
        core = 176 if self.v5 else 100
        b[0:2] = b"IN"
        struct.pack_into(">HBB", b, 2, n.mode, 3 if self.v5 else 2, fmt)
        struct.pack_into(">I", b, 16, nlink)
        t, _sec = self._times(n)
        b[32:56] = t
        struct.pack_into(">QQ", b, 56, size, nblocks)
        struct.pack_into(">I", b, 76, nextents)
        b[82] = forkoff
        struct.pack_into(">I", b, 96, NULL32)
        if self.v5:
            struct.pack_into(">Q", b, 120, 0x8 if self.bigtime else 0)
            b[144:152] = (be(8, (1690000000 + (1 << 31)) * 1000000000) if self.bigtime
                          else struct.pack(">iI", 1690000000, 5))
            struct.pack_into(">Q", b, 152, n.ino)
        if len(fork) > self.isize - core:
            raise RuntimeError("fork trop grande")
        b[core:core + len(fork)] = fork
        return bytes(b)

    def _free_inode_bytes(self, ino):
        b = bytearray(self.isize)
        b[0:2] = b"IN"
        b[4] = 3 if self.v5 else 2
        b[5] = 2
        struct.pack_into(">I", b, 96, NULL32)
        if self.v5:
            struct.pack_into(">Q", b, 152, ino)
        return bytes(b)

    @staticmethod
    def _ext(e):
        lb, fsb, cnt, unw = e
        return be(16, (int(unw) << 127) | (lb << 73) | (fsb << 21) | cnt)

    def _bmbt(self, n, exts, levels):
        """Fork racine d'un b-tree d'extents ; écrit les blocs. Renvoie (fork, nombre de blocs de l'arbre)."""
        ag = n.ag
        fsz = self.isize - (176 if self.v5 else 100)
        hdr = 72 if self.v5 else 24
        magic = b"BMA3" if self.v5 else b"BMAP"

        def block(level, items, kind):
            b = bytearray(self.bs)
            b[0:4] = magic
            struct.pack_into(">HH", b, 4, level, len(items))
            struct.pack_into(">QQ", b, 8, NULL64, NULL64)
            if kind == "leaf":
                for i, e in enumerate(items):
                    b[hdr + 16 * i:hdr + 16 * i + 16] = self._ext(e)
            else:
                mx = (self.bs - hdr) // 16
                for i, (key, ptr) in enumerate(items):
                    struct.pack_into(">Q", b, hdr + 8 * i, key)
                    struct.pack_into(">Q", b, hdr + mx * 8 + 8 * i, ptr)
            return bytes(b)

        step = max(1, len(exts) // 2) if len(exts) > 1 else 1
        leaves = []
        for i in range(0, len(exts), step):
            grp = exts[i:i + step]
            ab = self._alloc(ag, 1)
            self._write(ag, ab, block(0, grp, "leaf"))
            leaves.append((grp[0][0], self._fsb(ag, ab)))
        top, lvl = leaves, 1
        if levels == 2:
            ab = self._alloc(ag, 1)
            self._write(ag, ab, block(1, leaves, "node"))
            top, lvl = [(leaves[0][0], self._fsb(ag, ab))], 2
        mx = (fsz - 4) // 16
        fork = bytearray(fsz)
        struct.pack_into(">HH", fork, 0, lvl, len(top))
        for i, (key, ptr) in enumerate(top):
            struct.pack_into(">Q", fork, 4 + 8 * i, key)
            struct.pack_into(">Q", fork, 4 + mx * 8 + 8 * i, ptr)
        return bytes(fork), len(leaves) + (1 if levels == 2 else 0)

    def _entry(self, off, ino, name, ft):
        nb = name.encode()
        esz = (8 + 1 + len(nb) + (1 if self.ftype else 0) + 2 + 7) & ~7
        e = bytearray(esz)
        struct.pack_into(">QB", e, 0, ino, len(nb))
        e[9:9 + len(nb)] = nb
        if self.ftype:
            e[9 + len(nb)] = ft
        struct.pack_into(">H", e, esz - 2, off)
        return e

    def _ftype(self, n):
        return 1 if n.kind == "file" else 2

    def _dir_data(self, n, parent):
        """Entrées du répertoire sous forme de blocs de données (liste de bytes de la taille d'un bloc de répertoire)."""
        dbs = self.bs << self.dirblklog
        v5 = self.v5
        hdr = 64 if v5 else 16
        entries = [(".", n.ino, 2), ("..", parent.ino if parent else n.ino, 2)]
        for c in n.children:
            entries.append((c["name"], c["node"].ino, self._ftype(c["node"]), c["gone"]))
        blocks = []
        fmt = n.opts.get("fmt", "auto")
        block_form = fmt in ("auto", "block")

        def fresh():
            return bytearray(dbs), hdr

        buf, pos = fresh()
        leaf_reserve = (len(entries) * 8 + 8) if block_form else 0
        placed, region = [], None                     # region : [début, longueur] de la dernière zone libérée
        for e in entries:
            name, ino, ft = e[0], e[1], e[2]
            gone = e[3] if len(e) > 3 else False
            ent = self._entry(pos, ino, name, ft)
            if pos + len(ent) > dbs - leaf_reserve:
                if block_form:
                    raise RuntimeError("répertoire trop grand pour un bloc")
                self._close_data(buf, pos, dbs)
                blocks.append(buf)
                buf, pos, region = fresh()[0], hdr, None
                ent = self._entry(pos, ino, name, ft)
            buf[pos:pos + len(ent)] = ent
            if gone and region and region[0] + region[1] == pos:      # fusion avec la zone libre voisine
                region[1] += len(ent)
                struct.pack_into(">H", buf, region[0] + 2, region[1])
                struct.pack_into(">H", buf, pos + len(ent) - 2, region[0])
            elif gone:                                                # 4 premiers octets perdus, nom conservé
                buf[pos:pos + 2] = b"\xff\xff"
                struct.pack_into(">H", buf, pos + 2, len(ent))
                region = [pos, len(ent)]
            else:
                region = None
            placed.append((name, pos))
            pos += len(ent)
        if block_form:
            nleaf = len(entries)
            end = dbs - 8 - nleaf * 8
            if end - pos >= 8:
                buf[pos:pos + 2] = b"\xff\xff"
                struct.pack_into(">HH", buf, pos + 2, end - pos, 0)
                struct.pack_into(">H", buf, end - 2, pos)
            for i in range(nleaf):
                struct.pack_into(">II", buf, end + 8 * i, 0x1000 + i, placed[i][1] // 8)
            struct.pack_into(">II", buf, dbs - 8, nleaf, 0)
            buf[0:4] = b"XDB3" if v5 else b"XD2B"
            blocks.append(buf)
        else:
            self._close_data(buf, pos, dbs)
            blocks.append(buf)
        return blocks

    def _close_data(self, buf, pos, dbs):
        buf[0:4] = b"XDD3" if self.v5 else b"XD2D"
        if dbs - pos >= 8:
            buf[pos:pos + 2] = b"\xff\xff"
            struct.pack_into(">H", buf, pos + 2, dbs - pos)
            struct.pack_into(">H", buf, dbs - 2, pos)

    def _sf_dir(self, n, parent):
        kids = [c for c in n.children if not c["gone"]]
        out = bytearray([len(kids), 0]) + be(4, parent.ino if parent else n.ino)
        off = 0x30
        for c in kids:
            nb = c["name"].encode()
            out += bytes([len(nb)]) + struct.pack(">H", off) + nb
            if self.ftype:
                out += bytes([self._ftype(c["node"])])
            out += be(4, c["node"].ino)
            off += 8
        return bytes(out)

    def _file_inode(self, n):
        if n.opts.get("wipe"):
            return self._free_inode_bytes(n.ino)
        nl = 0 if n.deleted else 1
        nblocks = sum(e[2] for e in n.exts)
        if n.opts["btree"]:
            fork, extra = self._bmbt(n, n.exts, n.opts["levels"])
            return self._inode_bytes(n, 4, fork, n.size, nblocks + extra, len(n.exts), nl)
        fork = b"".join(self._ext(e) for e in n.exts)
        return self._inode_bytes(n, 3, fork, n.size, nblocks, len(n.exts), nl)

    def _dir_inode(self, n, parent):
        nl = 0 if n.deleted else 2
        fsz = self.isize - (176 if self.v5 else 100)
        fmt = n.opts.get("fmt", "auto")
        gone = any(c["gone"] for c in n.children)
        if fmt == "sf" or (fmt == "auto" and not gone):
            sf = self._sf_dir(n, parent)
            if len(sf) <= fsz:
                return self._inode_bytes(n, 2, sf, len(sf), 0, 0, nl)
            if fmt == "sf":
                raise RuntimeError("répertoire court trop grand")
        blocks = self._dir_data(n, parent)
        per = 1 << self.dirblklog
        exts, lb = [], 0
        for blk in blocks:
            ab = self._alloc(n.ag, per)
            self._write(n.ag, ab, bytes(blk))
            exts.append((lb, self._fsb(n.ag, ab), per, False))
            lb += per
        if fmt == "leaf":                                          # bloc de feuilles hors de la zone de données
            ab = self._alloc(n.ag, 1)
            self._write(n.ag, ab, b"\0" * 8 + b"\xd2\xf1")
            exts.append((DIR_LEAF_LB // self.bs, self._fsb(n.ag, ab), 1, False))
        size = len(blocks) * self.bs * per
        nblocks = sum(e[2] for e in exts)
        if n.opts.get("btree"):
            fork, extra = self._bmbt(n, exts, 1)
            return self._inode_bytes(n, 4, fork, size, nblocks + extra, len(exts), nl)
        return self._inode_bytes(n, 3, b"".join(self._ext(e) for e in exts), size, nblocks, len(exts), nl)

    def _short_btree(self, ag, recs, keysz, magic4, magic5, recsz, pool):
        """Racine d'un arbre de groupe (octets). Les feuilles éventuelles viennent de `pool` (blocs réservés)."""
        hdr = 56 if self.v5 else 16
        magic = magic5 if self.v5 else magic4

        def mk(level, items):
            b = bytearray(self.bs)
            b[0:4] = magic
            struct.pack_into(">HHII", b, 4, level, len(items), NULL32, NULL32)
            return b

        if not self.tree_split or len(recs) <= self.tree_split:
            b = mk(0, recs)
            for i, r in enumerate(recs):
                b[hdr + recsz * i:hdr + recsz * (i + 1)] = r
            return b
        leaves = []
        for i in range(0, len(recs), self.tree_split):
            grp = recs[i:i + self.tree_split]
            b = mk(0, grp)
            for j, r in enumerate(grp):
                b[hdr + recsz * j:hdr + recsz * (j + 1)] = r
            ab = pool.pop(0)
            self._write(ag, ab, bytes(b))
            leaves.append((grp[0][:keysz], ab))
        root = mk(1, leaves)
        mx = (self.bs - hdr) // (keysz + 4)
        for i, (key, ptr) in enumerate(leaves):
            root[hdr + keysz * i:hdr + keysz * (i + 1)] = key
            struct.pack_into(">I", root, hdr + mx * keysz + 4 * i, ptr)
        return root

    def build(self):
        bs, v5 = self.bs, self.v5
        # 1. contenus des inodes (alloue les blocs des répertoires et des arbres)
        inodes = {}
        parents = {}
        for n in list(self.nodes.values()):
            if n.kind == "dir":
                for c in n.children:
                    parents[c["node"].path] = n
        for n in list(self.nodes.values()):
            if n.kind == "dir":
                inodes[n.ino] = self._dir_inode(n, parents.get(n.path))
            else:
                inodes[n.ino] = self._file_inode(n)
        # 2. clusters d'inodes
        total_blocks = self.agblocks * self.agcount
        for ag in range(self.agcount):
            for cb, slots in self.chunks[ag]:
                buf = bytearray()
                for s in range(64):
                    n = slots.get(s)
                    if n is None:
                        buf += self._free_inode_bytes((ag << (self.agblklog + self.inopblog)) | ((cb << self.inopblog) + s))
                    else:
                        buf += inodes[n.ino]
                self._write(ag, cb, bytes(buf))
        # 3. en-têtes de groupes
        image = bytearray(total_blocks * bs)
        icount = ifree = 0
        for ag in range(self.agcount):
            recs = []
            for cb, slots in self.chunks[ag]:
                free = 0
                for s in range(64):
                    n = slots.get(s)
                    if n is None or n.deleted:
                        free |= 1 << s
                nfree = bin(free).count("1")
                icount += 64
                ifree += nfree
                agino = cb << self.inopblog
                if self.sparse:
                    recs.append(struct.pack(">IHBBQ", agino, 0, 64, nfree, free))
                else:
                    recs.append(struct.pack(">IIQ", agino, nfree, free))
            pool = [self._alloc(ag, 1) for _ in range(8)] if self.tree_split else []
            ino_root = self._short_btree(ag, recs, 4, b"IABT", b"IAB3", 16, pool)
            levels = 2 if (self.tree_split and len(recs) > self.tree_split) else 1
            freeext, s0 = [], None
            used = {b for b in self.used[ag] if (ag, b) not in self.freed_blocks}
            for b in range(self.agblocks + 1):
                if b < self.agblocks and b not in used:
                    s0 = b if s0 is None else s0
                elif s0 is not None:
                    freeext.append(struct.pack(">II", s0, b - s0))
                    s0 = None
            bno_root = self._short_btree(ag, freeext, 8, b"ABTB", b"AB3B", 8, pool)
            bno_levels = 2 if (self.tree_split and len(freeext) > self.tree_split) else 1
            self._write(ag, 3, bytes(ino_root))
            self._write(ag, 1, bytes(bno_root))
            cnt = bytearray(bs)
            cnt[0:4] = b"AB3C" if v5 else b"ABTC"
            self._write(ag, 2, bytes(cnt))
            sect = 512
            agf = bytearray(sect)
            agf[0:4] = b"XAGF"
            struct.pack_into(">IIIIIIII", agf, 4, 1, ag, self.agblocks, 1, 2, 0, bno_levels, 1)
            agi = bytearray(sect)
            agi[0:4] = b"XAGI"
            struct.pack_into(">IIIIIII", agi, 4, 1, ag, self.agblocks, len(self.chunks[ag]) * 64, 3, levels, 0)
            struct.pack_into(">II", agi, 32, 0, NULL32)
            for i in range(64):
                struct.pack_into(">I", agi, 40 + 4 * i, NULL32)
            sb = self._superblock(icount, ifree)
            head = bytearray(bs)
            head[0:len(sb)] = sb
            head[sect:2 * sect] = agf
            head[2 * sect:3 * sect] = agi
            self._write(ag, 0, bytes(head))
        for (ag, agbno), data in self.disk.items():
            o = (ag * self.agblocks + agbno) * bs
            image[o:o + bs] = data
        return bytes(image)

    def _superblock(self, icount, ifree):
        sb = bytearray(264)
        sb[0:4] = b"XFSB"
        dblocks = self.agblocks * self.agcount
        struct.pack_into(">IQQQ", sb, 4, self.bs, dblocks, 0, 0)
        sb[32:48] = bytes(range(16))
        struct.pack_into(">QQQQ", sb, 48, 0, self.root.ino, 0, 0)
        struct.pack_into(">III", sb, 80, 1, self.agblocks, self.agcount)
        struct.pack_into(">I", sb, 92, 0)
        struct.pack_into(">I", sb, 96, 0)
        vnum = 5 | 0xB4A0 if self.v5 else 4 | 0x8000 | 0x2000
        struct.pack_into(">HHHH", sb, 100, vnum, 512, self.isize, self.inopb)
        sb[108:112] = b"test"
        sb[120:128] = bytes([self.bs.bit_length() - 1, 9, self.isize.bit_length() - 1, self.inopblog,
                             self.agblklog, 0, 0, 25])
        struct.pack_into(">QQQQ", sb, 128, icount, ifree, 0, 0)
        sb[192] = self.dirblklog
        if self.v5:
            incompat = (1 if self.ftype else 0) | (2 if self.sparse else 0) | (8 if self.bigtime else 0)
            struct.pack_into(">IIII", sb, 208, 0, 0, incompat, 0)
        elif self.ftype:
            struct.pack_into(">II", sb, 200, 0x200, 0x200)
        return bytes(sb)


S_IFREG, S_IFDIR = 0o100000, 0o040000
