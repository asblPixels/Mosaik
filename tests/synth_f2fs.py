"""Fabrication d'images F2FS synthétiques (aucun mkfs.f2fs disponible) pour les tests, en Python pur.

La disposition suit include/linux/f2fs_fs.h du noyau : superbloc ×2, checkpoint ×2 paquets, SIT, NAT à deux
copies, SSA, zone principale (segments de nœuds puis de données). Les constantes sont réécrites ici de façon
indépendante du lecteur (turbo/fs_f2fs.py) pour que les tests confrontent deux implémentations.
"""
import struct
import zlib

BS, BPS = 4096, 512
SEG0, CP, SIT, NAT, SSA, MAIN = 512, 512, 1536, 2560, 3584, 4096
ROOT, NODE_INO, META_INO = 3, 1, 2
S_REG, S_DIR = 0x81A4, 0x41ED
FT_REG, FT_DIR = 1, 2


def crc32_le(seed, data):
    c = seed
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ (0xEDB88320 if c & 1 else 0)
    return c & 0xFFFFFFFF


def _fast_crc(seed, data):
    return (~zlib.crc32(data, (~seed) & 0xFFFFFFFF)) & 0xFFFFFFFF


class F2fsImage:
    def __init__(self, main_segs=12, flex=False, node_segs=2, torn_pack=True, sb_crc=True):
        self.main_segs, self.flex, self.node_segs = main_segs, flex, node_segs
        self.segs = 7 + main_segs
        self.size = (SEG0 + self.segs * BPS) * BS
        self.img = bytearray(self.size)
        self.cp_ver = 5
        self.nat = {}            # nid -> (version, ino, addr) : copie courante
        self.nat_old = {}        # copie alternée (état avant la dernière écriture)
        self.nat_journal = {}    # nid -> (version, ino, addr) : journal du checkpoint
        self.ssa = {}            # addr -> (nid, ofs)
        self.valid = set()       # adresses valides pour la SIT
        self.next_node = MAIN
        self.next_data = MAIN + node_segs * BPS
        self.next_nid = 4
        self.torn_pack, self.sb_crc = torn_pack, sb_crc
        self.nat_bitmap_bits = {1: 1}      # bloc NAT logique 1 : seconde copie courante

    # ------------------------------------------------------------ allocation
    def nid(self, n=None):
        if n is None:
            n = self.next_nid
            self.next_nid += 1
        else:
            self.next_nid = max(self.next_nid, n + 1)
        return n

    def _put(self, addr, data):
        self.img[addr * BS:addr * BS + len(data)] = data

    def data_blocks(self, payload, owner, valid=True, start_ofs=0):
        addrs = []
        for i in range(0, max(len(payload), 1), BS):
            a = self.next_data
            self.next_data += 1
            self._put(a, payload[i:i + BS])
            self.ssa[a] = (owner, start_ofs + i // BS)
            if valid:
                self.valid.add(a)
            addrs.append(a)
        return addrs

    def _node_footer(self, blk, nid, ino, flag=0):
        struct.pack_into("<IIIQI", blk, BS - 24, nid, ino, flag, self.cp_ver, 0)

    def _store_node(self, blk, nid, valid, nat_ino):
        """Écrit un nœud dans le journal ; nat_ino : propriétaire inscrit dans la NAT (None : pas d'entrée)."""
        a = self.next_node
        self.next_node += 1
        self._put(a, bytes(blk))
        self.ssa[a] = (nid, 0)
        if valid:
            self.valid.add(a)
        if nat_ino is not None:
            self.nat[nid] = (0, nat_ino, a)
        return a

    # ------------------------------------------------------------ nœuds
    def geometry(self, inline, extra, xattr_slots):
        def_addrs = (BS - 360 - 20 - 24) // 4
        if self.flex:
            xs = xattr_slots if extra else 0
        else:
            xs = 50 if inline & 0x05 else 0
        naddr = def_addrs - extra // 4 - xs
        return naddr, xs

    def inode(self, nid, mode, size, name, pino, addrs=(), nids=(0, 0, 0, 0, 0), inline=0, advise=0, flags=0,
              inline_data=None, extra=0, xattr_slots=0, dentry_area=None, mtime=1700000000, valid=True,
              live=True, cp_ver=None):
        blk = bytearray(BS)
        if extra:
            inline |= 0x20
        naddr, xs = self.geometry(inline, extra, xattr_slots)
        struct.pack_into("<HBB", blk, 0, mode, advise, inline)
        struct.pack_into("<IIIQQQQQ", blk, 4, 0, 0, 1, size, 0, mtime, mtime, mtime)
        struct.pack_into("<I", blk, 80, flags)
        struct.pack_into("<II", blk, 84, pino, len(name.encode()))
        blk[92:92 + len(name.encode())] = name.encode()
        if extra:
            struct.pack_into("<H", blk, 360, extra)
            if self.flex:
                struct.pack_into("<H", blk, 362, xattr_slots)
        base = 360 + extra
        for i, a in enumerate(addrs):
            struct.pack_into("<I", blk, base + 4 * i, a)
        if inline_data is not None:
            assert len(inline_data) <= 4 * (naddr - 1)
            blk[base + 4:base + 4 + len(inline_data)] = inline_data
        if dentry_area is not None:
            assert len(dentry_area) <= 4 * (naddr - 1)
            blk[base + 4:base + 4 + len(dentry_area)] = dentry_area
        struct.pack_into("<5I", blk, BS - 24 - 20, *nids)
        save = self.cp_ver
        if cp_ver is not None:
            self.cp_ver = cp_ver
        self._node_footer(blk, nid, nid)
        self.cp_ver = save
        return self._store_node(blk, nid, valid, nid if live else None)

    def direct_node(self, nid, ino, addrs, valid=True, live=True):
        blk = bytearray(BS)
        for i, a in enumerate(addrs):
            struct.pack_into("<I", blk, 4 * i, a)
        self._node_footer(blk, nid, ino)
        return self._store_node(blk, nid, valid, ino if live else None)

    def indirect_node(self, nid, ino, nids, valid=True, live=True):
        blk = bytearray(BS)
        for i, a in enumerate(nids):
            struct.pack_into("<I", blk, 4 * i, a)
        self._node_footer(blk, nid, ino)
        return self._store_node(blk, nid, valid, ino if live else None)

    # ------------------------------------------------------------ répertoires
    @staticmethod
    def dentry_geometry(area_len):
        nr = area_len * 8 // (19 * 8 + 1)
        bm = (nr + 7) // 8
        return nr, bm, area_len - (19 * nr + bm)

    def dentry_area(self, entries, area_len):
        """entries : [(nom, ino, type, vivant)] ; une entrée morte garde son contenu, bits à zéro."""
        nr, bm, rsv = self.dentry_geometry(area_len)
        area = bytearray(area_len)
        d0, n0 = bm + rsv, bm + rsv + 11 * nr
        i = 0
        for name, ino, ftype, live in entries:
            raw = name.encode()
            slots = (len(raw) + 7) // 8
            struct.pack_into("<IIHB", area, d0 + 11 * i, 0xABCD0000 + i, ino, len(raw), ftype)
            area[n0 + 8 * i:n0 + 8 * i + len(raw)] = raw
            if live:
                for k in range(slots):
                    area[(i + k) >> 3] |= 1 << ((i + k) & 7)
            i += slots
        assert i <= nr
        return bytes(area)

    # ------------------------------------------------------------ checkpoint, tables
    def finish(self, fs_offset=0, label="TELEPHONE"):
        img = self.img
        total_blocks = SEG0 + self.segs * BPS
        # superbloc
        sb = bytearray(3072)
        struct.pack_into("<IHHIIIIIII", sb, 0, 0xF2F52010, 1, 16, 9, 3, 12, 9, 1, 1, 3072 - 4)
        struct.pack_into("<Q", sb, 36, self.segs * BPS)
        struct.pack_into("<15I", sb, 44, self.segs, self.segs, 2, 2, 2, 1, self.main_segs,
                         SEG0, CP, SIT, NAT, SSA, MAIN, ROOT, NODE_INO)
        struct.pack_into("<I", sb, 104, META_INO)
        sb[124:124 + 2 * len(label)] = label.encode("utf-16-le")
        struct.pack_into("<I", sb, 1664, 0)
        feature = 0x40 | 0x8 if self.flex else 0x800
        struct.pack_into("<I", sb, 2180, feature)
        if not self.flex and self.sb_crc:
            struct.pack_into("<I", sb, 3068, crc32_le(0xF2F52010, bytes(sb[:3068])))
        for copy in (0, 1):
            img[copy * BS + 1024:copy * BS + 1024 + 3072] = sb
        # NAT : deux copies par bloc logique
        nat_blocks = {}
        for nid, e in self.nat.items():
            nat_blocks.setdefault(nid // 455, {})[nid] = e
        old_blocks = {}
        for nid, e in self.nat_old.items():
            old_blocks.setdefault(nid // 455, {})[nid] = e
        nat_bitmap = bytearray(256)
        for bi in set(nat_blocks) | set(old_blocks):
            cur_second = self.nat_bitmap_bits.get(bi, 0)
            if cur_second:
                nat_bitmap[bi >> 3] |= 0x80 >> (bi & 7)
            for entries, second in ((nat_blocks.get(bi, {}), cur_second), (old_blocks.get(bi, {}), 1 - cur_second)):
                blk = bytearray(BS)
                for nid, (ver, ino, addr) in entries.items():
                    struct.pack_into("<BII", blk, (nid % 455) * 9, ver, ino, addr)
                a = NAT + (bi << 1) - (bi & (BPS - 1)) + (BPS if second else 0)
                self._put(a, bytes(blk))
        # SIT : un bloc (55 segments au plus)
        sit_blk = bytearray(BS)
        for segno in range(self.main_segs):
            vm = bytearray(64)
            cnt = 0
            for k in range(BPS):
                if MAIN + segno * BPS + k in self.valid:
                    vm[k >> 3] |= 0x80 >> (k & 7)
                    cnt += 1
            struct.pack_into("<H", sit_blk, segno * 74, cnt)
            sit_blk[segno * 74 + 2:segno * 74 + 66] = vm
        self._put(SIT, bytes(sit_blk))
        # SSA : un bloc par segment de la zone principale
        for segno in range(self.main_segs):
            blk = bytearray(BS)
            for k in range(BPS):
                a = MAIN + segno * BPS + k
                if a in self.ssa:
                    nid, ofs = self.ssa[a]
                    struct.pack_into("<IBH", blk, k * 7, nid, 0, ofs)
            blk[BS - 5] = 1 if segno < self.node_segs else 0
            self._put(SSA + segno, bytes(blk))
        # checkpoint : paquet 0 = version 5 valide ; paquet 1 = version 6 « déchiré » (pied différent)
        for pack, ver in ((0, self.cp_ver), (1, self.cp_ver + 1)):
            h = bytearray(BS)
            struct.pack_into("<QQQ", h, 0, ver, 1000, 100)
            struct.pack_into("<I", h, 132, 0x4 | 0x1)                     # compact + umount
            struct.pack_into("<IIIIIII", h, 136, 6, 1, 0, 0, 0, 64, 256)  # total, start_sum, …, bitmaps
            struct.pack_into("<I", h, 164, 4092)
            h[192:192 + 64] = bytes(64)                                    # SIT bitmap : copie 1 partout
            h[256:256 + 256] = bytes(nat_bitmap)
            sumb = bytearray(BS)
            j = list(self.nat_journal.items())
            struct.pack_into("<H", sumb, 0, len(j))
            for i, (nid, (ver_, ino, addr)) in enumerate(j):
                struct.pack_into("<IBII", sumb, 2 + 13 * i, nid, ver_, ino, addr)
            struct.pack_into("<H", sumb, 507, 0)
            struct.pack_into("<I", h, 4092, crc32_le(0xF2F52010, bytes(h[:4092])))
            base = CP + pack * BPS
            self._put(base, bytes(h))
            self._put(base + 1, bytes(sumb))
            foot = bytearray(BS)
            struct.pack_into("<Q", foot, 0, ver if not (pack == 1 and self.torn_pack) else ver - 1)
            self._put(base + 5, bytes(foot))
        out = bytes(self.img)
        return (b"\0" * fs_offset) + out if fs_offset else out


def phone_image(flex=False):
    """Image complète d'un « téléphone » : fichiers vivants, supprimés, orphelins. Renvoie (image, attendu)."""
    f = F2fsImage(main_segs=12, flex=flex)
    exp = {"live": {}, "deleted": {}}
    xs = 20 if flex else 0

    def pat(n, seed):
        return bytes((i * 7 + seed) % 251 for i in range(n))

    # --- fichiers vivants
    f.nid(4)
    t = pat(300, 1)
    f.inode(4, S_REG, len(t), "inline.txt", ROOT, inline=0x02 | 0x08, inline_data=t, xattr_slots=xs)
    exp["live"]["inline.txt"] = t
    f.nid(5)                                            # dir1 : bloc de dentries ordinaire
    f.nid(6)
    t6 = pat(100, 2)
    f.inode(6, S_REG, len(t6), "extra.bin", ROOT, inline=0x02 | 0x08 | 0x01, inline_data=t6, extra=36, xattr_slots=xs or 50)
    exp["live"]["extra.bin"] = t6
    f.nid(7)
    f.inode(7, S_REG, 4096, "enc.bin", ROOT, advise=0x04, addrs=f.data_blocks(pat(4096, 3), 7))
    f.nid(8)
    f.nid(9)
    n_big = 1500
    big = pat(n_big * 4096 - 17, 4)
    a_big = f.data_blocks(big, 9)
    f.nid(10)
    f.direct_node(10, 9, a_big[923:])
    naddr0 = f.geometry(0, 0, 0)[0]
    f.inode(9, S_REG, len(big), "big.bin", 5, addrs=a_big[:naddr0], nids=(10, 0, 0, 0, 0))
    exp["live"]["dir1/big.bin"] = big
    # fichier creux : un bloc au début, un autre dans un nœud indirect
    f.nid(11)
    f.nid(12)
    a0 = f.data_blocks(pat(4096, 5), 8)
    a1 = f.data_blocks(pat(4096, 6), 12)
    f.direct_node(12, 8, [0, 0, 0, a1[0]])
    f.indirect_node(11, 8, [12])
    idx = naddr0 + 2 * 1018 + 3
    sparse_size = (idx + 1) * 4096 - 100
    sp = bytearray(sparse_size)
    sp[0:4096] = pat(4096, 5)
    sp[idx * 4096:sparse_size] = pat(4096, 6)[:sparse_size - idx * 4096]
    f.inode(8, S_REG, sparse_size, "sparse.bin", ROOT, addrs=a0, nids=(0, 0, 11, 0, 0))
    exp["live"]["sparse.bin"] = bytes(sp)
    # compressé : ignoré
    f.nid(13)
    f.inode(13, S_REG, 4096, "comp.bin", ROOT, flags=0x4, addrs=f.data_blocks(pat(4096, 7), 13))
    # fichier uniquement dans le journal NAT (nid 460 : second bloc NAT, seconde copie)
    f.nid(460)
    tj = pat(64, 8)
    f.inode(460, S_REG, len(tj), "journal.txt", 5, inline=0x02 | 0x08, inline_data=tj, xattr_slots=xs, live=False)
    f.nat_journal[460] = (1, 460, f.next_node - 1)
    exp["live"]["dir1/journal.txt"] = tj
    f.nid(461)                                            # même bloc NAT, entrée dans la table (seconde copie)
    t461 = pat(80, 15)
    f.inode(461, S_REG, len(t461), "table461.txt", 5, inline=0x02 | 0x08, inline_data=t461, xattr_slots=xs)
    exp["live"]["dir1/table461.txt"] = t461
    # --- supprimés
    f.nid(20)
    tg = pat(500, 9)
    f.inode(20, S_REG, len(tg), "gone_inline.txt", ROOT, inline=0x02 | 0x08, inline_data=tg, valid=False, live=False,
            xattr_slots=xs)
    exp["deleted"]["gone_inline.txt"] = tg
    f.nid(21)
    jpg = pat(3 * 4096 - 700, 10)
    ad = f.data_blocks(jpg, 21, valid=False)
    ia = f.inode(21, S_REG, len(jpg), "supprime.jpg", 5, addrs=ad, valid=False, live=False)
    f.nat_old[21] = (0, 21, ia)
    f.nat[21] = (0, 0, 0)
    exp["deleted"]["dir1/supprime.jpg"] = jpg
    f.nid(22)
    ec = pat(3 * 4096, 11)
    ae = f.data_blocks(ec, 22, valid=False)
    f.inode(22, S_REG, len(ec), "ecrase.dat", 5, addrs=ae, valid=False, live=False)
    # un des blocs est réattribué à un autre fichier depuis
    f.valid.add(ae[1])
    f.ssa[ae[1]] = (30, 0)
    exp["deleted"]["dir1/ecrase.dat"] = ec
    f.nid(23)
    orph = pat(2 * 4096 + 5, 12)
    f.inode(23, S_REG, len(orph), "orphelin.dat", 5, addrs=f.data_blocks(orph, 23, valid=False), valid=False, live=False)
    exp["deleted"]["dir1/orphelin.dat"] = orph
    f.nid(26)
    perdu = pat(5000, 13)
    f.inode(26, S_REG, len(perdu), "perdu.bin", 99, addrs=f.data_blocks(perdu, 26, valid=False), valid=False, live=False)
    exp["deleted"]["_inodes_orphelins/dossier_99/perdu.bin"] = perdu
    # dossier supprimé et son contenu
    f.nid(24)
    f.nid(25)
    ch = pat(4096 + 10, 14)
    f.inode(25, S_REG, len(ch), "child.txt", 24, addrs=f.data_blocks(ch, 25, valid=False), valid=False, live=False)
    area = f.dentry_area([("child.txt", 25, FT_REG, True)], 4096)
    db = f.data_blocks(area, 24, valid=False)
    f.inode(24, S_DIR, 4096, "oldir", ROOT, addrs=db, valid=False, live=False)
    exp["deleted"]["oldir/child.txt"] = ch
    # --- répertoires vivants (écrits à la fin : ils référencent les inos ci-dessus)
    dir1_area = f.dentry_area([("big.bin", 9, FT_REG, True), ("journal.txt", 460, FT_REG, True), ("table461.txt", 461, FT_REG, True),
                               ("supprime.jpg", 21, FT_REG, False), ("ecrase.dat", 22, FT_REG, False)], 4096)
    f.inode(5, S_DIR, 4096, "dir1", ROOT, addrs=f.data_blocks(dir1_area, 5))
    naddr, _xs = f.geometry(0x04, 0, 0)
    root_area = f.dentry_area([("inline.txt", 4, FT_REG, True), ("dir1", 5, FT_DIR, True),
                               ("extra.bin", 6, FT_REG, True), ("enc.bin", 7, FT_REG, True),
                               ("sparse.bin", 8, FT_REG, True), ("comp.bin", 13, FT_REG, True),
                               ("gone_inline.txt", 20, FT_REG, False), ("oldir", 24, FT_DIR, False)],
                              4 * (naddr - 1))
    f.inode(ROOT, S_DIR, 4096, "", ROOT, inline=0x04, dentry_area=root_area, xattr_slots=xs)
    return f, exp
