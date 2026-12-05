"""Fabrication d'une image Btrfs synthétique (Python pur) pour les tests de turbo/fs_btrfs.py.

mkfs.btrfs n'est pas requis : l'image est écrite à la main, avec de vraies sommes CRC32C.
Contenu (arbre de fichiers 5) : docs/hello.txt (en ligne), big.bin (extent régulier), zlib.txt (zlib),
lzo.txt (lzo), zlibinline.txt (en ligne compressé), sparse.bin (trou), zstd.bin (zstd), et le sous-volume
« snap » (arbre 256) contenant inside.txt. Une ancienne racine (backup_roots) contient en plus des fichiers
supprimés : deleted.txt, gone_inline.txt, reused.bin, oldname.bin.
"""
import struct
import zlib

from turbo.fs_btrfs import crc32c

NODE = 4096
P0 = 0x100000                  # début des blocs sur le support
L0 = 0x1000000                 # adresse logique du chunk
CHUNK_LEN = 0x400000
FSID = bytes(range(1, 17))
MAXK = (1 << 64) - 1

BIG = bytes((i * 7 + 3) & 0xFF for i in range(10000))
SPARSE_A = b"A" * 4096
SPARSE_B = b"B" * 3616
ZTEXT = (b"Texte compresse en zlib, repete. " * 40)
LTEXT = b"Texte lzo litteral seulement : pas de correspondance."
DELETED = bytes((i * 13 + 5) & 0xFF for i in range(6000))
ZIN = b"inline compresse" * 6
REUSED = bytes((i * 3 + 1) & 0xFF for i in range(5000))


def key(o, t, off):
    return struct.pack("<QBQ", o, t, off)


def inode(size, mode, mtime=1700000000, nlink=1):
    b = bytearray(160)
    struct.pack_into("<Q", b, 16, size)
    struct.pack_into("<II", b, 40, nlink, 0)
    struct.pack_into("<I", b, 52, mode)
    for off, t in ((112, mtime - 5), (124, mtime + 5), (136, mtime), (148, mtime - 100)):
        struct.pack_into("<qI", b, off, t, 123)
    return bytes(b)


def dir_index(child, ctype, name, ftype):
    nb = name.encode()
    return struct.pack("<QBQ", child, ctype, MAXK if ctype == 132 else 0) + struct.pack("<QHHB", 1, 0, len(nb), ftype) + nb


def ext_inline(data, ram=None, comp=0):
    return struct.pack("<QQBBHB", 1, ram if ram is not None else len(data), comp, 0, 0, 0) + data


def ext_reg(disk, dnum, eoff, nb, ram, comp=0, typ=1):
    return struct.pack("<QQBBHB", 1, ram, comp, 0, 0, typ) + struct.pack("<QQQQ", disk, dnum, eoff, nb)


def root_item(bytenr, gen, level=0, dirid=256):
    b = bytearray(439)
    struct.pack_into("<QQQ", b, 160, gen, dirid, bytenr)
    b[238] = level
    return bytes(b)


def lzo_literals(data):
    """Flux LZO1X réduit à une série de littéraux + marqueur de fin, dans le format de segments de Btrfs."""
    assert 4 <= len(data) <= 238
    stream = bytes([17 + len(data)]) + data + b"\x11\x00\x00"
    seg = struct.pack("<I", len(stream)) + stream
    return struct.pack("<I", 4 + len(seg)) + seg


class Image:
    def __init__(self, size=0x600000):
        self.buf = bytearray(size)
        self.next = P0
        self.gen = 10

    def phys(self, logical):
        return P0 + (logical - L0)

    def alloc(self, n=NODE):
        p = self.next
        self.next += (n + NODE - 1) // NODE * NODE
        return L0 + (p - P0)

    def put(self, logical, data):
        p = self.phys(logical)
        self.buf[p:p + len(data)] = data

    def data(self, payload):
        lg = self.alloc(len(payload))
        self.put(lg, payload)
        return lg

    def block(self, items, level=0, gen=None, logical=None, owner=5, good_csum=True):
        """items : [(clé 17 octets, données)] pour une feuille ; [(clé, adresse enfant)] pour un nœud."""
        lg = logical if logical is not None else self.alloc()
        b = bytearray(NODE)
        b[0x20:0x30] = FSID
        struct.pack_into("<Q", b, 0x30, lg)
        struct.pack_into("<Q", b, 0x50, gen or self.gen)
        struct.pack_into("<Q", b, 0x58, owner)
        struct.pack_into("<IB", b, 0x60, len(items), level)
        if level == 0:
            end = NODE - 101
            for i, (k, d) in enumerate(items):
                end -= len(d)
                b[101 + end:101 + end + len(d)] = d
                b[101 + 25 * i:101 + 25 * i + 17] = k
                struct.pack_into("<II", b, 101 + 25 * i + 17, end, len(d))
        else:
            for i, (k, ptr) in enumerate(items):
                b[101 + 33 * i:101 + 33 * i + 17] = k
                struct.pack_into("<QQ", b, 101 + 33 * i + 17, ptr, gen or self.gen)
        struct.pack_into("<I", b, 0, crc32c(bytes(b[32:])) if good_csum else 0xDEADBEEF)
        self.put(lg, bytes(b))
        return lg


def build(with_zstd=True, kill_old_fs=False, kill_old_root=False, bad_old_csum=False):
    """Renvoie (octets de l'image, dict d'informations utiles aux tests)."""
    im = Image()
    info = {}
    # --- données
    d_big = im.data(BIG)
    d_sp_a, d_sp_b = im.data(SPARSE_A), im.data(SPARSE_B)
    zc = zlib.compress(ZTEXT)
    d_z = im.data(zc)
    lz = lzo_literals(LTEXT)
    d_l = im.data(lz)
    d_del = im.data(DELETED)
    d_reu = im.data(REUSED)
    d_zstd = im.data(b"\x28\xb5\x2f\xfd" + bytes(20))
    zin = zlib.compress(ZIN)

    # --- fs tree 5 (actuel), racine de niveau 1 sur deux feuilles
    S = 0o100000 | 0o644
    D = 0o040000 | 0o755
    items = [
        (key(256, 1, 0), inode(0, D)),
        (key(256, 96, 2), dir_index(257, 1, "docs", 2)),
        (key(256, 96, 3), dir_index(259, 1, "big.bin", 1)),
        (key(256, 96, 4), dir_index(260, 1, "zlib.txt", 1)),
        (key(256, 96, 5), dir_index(262, 1, "lzo.txt", 1)),
        (key(256, 96, 6), dir_index(263, 1, "sparse.bin", 1)),
        (key(256, 96, 7), dir_index(256, 132, "snap", 2)),
        (key(256, 96, 8), dir_index(264, 1, "zlibinline.txt", 1)),
        (key(257, 1, 0), inode(0, D)),
        (key(257, 96, 2), dir_index(258, 1, "hello.txt", 1)),
        (key(258, 1, 0), inode(13, S, 1690000000)),
        (key(258, 108, 0), ext_inline(b"Bonjour Btrfs")),
        (key(259, 1, 0), inode(len(BIG), S, 1600000000)),
        (key(259, 108, 0), ext_reg(d_big, 12288, 0, len(BIG), len(BIG))),
        (key(260, 1, 0), inode(len(ZTEXT), S)),
        (key(260, 108, 0), ext_reg(d_z, len(zc), 0, len(ZTEXT), len(ZTEXT), comp=1)),
        (key(262, 1, 0), inode(len(LTEXT), S)),
        (key(262, 108, 0), ext_reg(d_l, len(lz), 0, len(LTEXT), len(LTEXT), comp=2)),
        (key(263, 1, 0), inode(20000, S)),
        (key(263, 108, 0), ext_reg(d_sp_a, 4096, 0, 4096, 4096)),
        (key(263, 108, 16384), ext_reg(d_sp_b, 4096, 0, 3616, 3616)),
        (key(264, 1, 0), inode(len(ZIN), S)),
        (key(264, 108, 0), ext_inline(zin, ram=len(ZIN), comp=1)),
    ]
    if with_zstd:
        items.insert(8, (key(256, 96, 9), dir_index(265, 1, "zstd.bin", 1)))
        items += [(key(265, 1, 0), inode(50, S)),
                  (key(265, 108, 0), ext_reg(d_zstd, 24, 0, 50, 50, comp=3))]
    items.sort(key=lambda kv: struct.unpack("<QBQ", kv[0]))
    half = len(items) // 2
    la, lb = im.block(items[:half]), im.block(items[half:])
    fs5 = im.block([(items[0][0], la), (items[half][0], lb)], level=1)

    # --- snapshot / sous-volume 256
    snap = im.block([
        (key(256, 1, 0), inode(0, D)),
        (key(256, 96, 2), dir_index(257, 1, "inside.txt", 1)),
        (key(257, 1, 0), inode(16, S)),
        (key(257, 108, 0), ext_inline(b"dans le snapshot")),
    ], owner=256)

    # --- arbre des extents actuel : extents vivants (taille = disk_num_bytes)
    ext = sorted([(d_big, 12288), (d_sp_a, 4096), (d_sp_b, 4096), (d_z, len(zc)), (d_l, len(lz)), (d_zstd, 24),
                  (d_reu, 8192)])                       # reused.bin : même adresse que l'ancien extent, autre taille
    extent_root = im.block([(key(a, 168, n), bytes(24)) for a, n in ext], owner=2)

    # --- arbre des racines actuel
    im.gen += 1
    cur_gen = im.gen
    root = im.block([
        (key(2, 132, 0), root_item(extent_root, cur_gen)),
        (key(5, 132, 0), root_item(fs5, cur_gen, level=1)),
        (key(256, 132, 0), root_item(snap, cur_gen)),
    ], owner=1, gen=cur_gen)

    # --- ancienne génération : racine des racines + ancien arbre 5
    old_gen = cur_gen - 1
    old_items = [
        (key(256, 1, 0), inode(0, D)),
        (key(256, 96, 2), dir_index(261, 1, "deleted.txt", 1)),
        (key(256, 96, 3), dir_index(266, 1, "gone_inline.txt", 1)),
        (key(256, 96, 4), dir_index(267, 1, "reused.bin", 1)),
        (key(256, 96, 5), dir_index(268, 1, "oldname.bin", 1)),
        (key(256, 96, 6), dir_index(258, 1, "docs", 2)),     # dossier « docs » existait déjà
        (key(261, 1, 0), inode(len(DELETED), S, 1650000000)),
        (key(261, 108, 0), ext_reg(d_del, 8192, 0, len(DELETED), len(DELETED))),
        (key(266, 1, 0), inode(11, S)),
        (key(266, 108, 0), ext_inline(b"petit perdu!")[:21 + 11]),
        (key(267, 1, 0), inode(len(REUSED), S)),
        (key(267, 108, 0), ext_reg(d_reu, 5120, 0, len(REUSED), len(REUSED))),
        (key(268, 1, 0), inode(len(BIG), S)),
        (key(268, 108, 0), ext_reg(d_big, 12288, 0, len(BIG), len(BIG))),
    ]
    old_items.sort(key=lambda kv: struct.unpack("<QBQ", kv[0]))
    old_fs = im.block(old_items, gen=old_gen, good_csum=not bad_old_csum)
    old_root = im.block([
        (key(2, 132, 0), root_item(extent_root, old_gen)),
        (key(5, 132, 0), root_item(old_fs, old_gen)),
        (key(256, 132, 0), root_item(snap, old_gen)),
    ], owner=1, gen=old_gen)
    if kill_old_fs:
        im.put(old_fs, bytes(NODE))
    if kill_old_root:
        im.put(old_root, bytes(NODE))
    dead_root = L0 + 0x300000                           # bloc jamais écrit (zéros) : racine de secours écrasée

    # --- arbre des chunks
    chunk = struct.pack("<QQQQIIIHH", CHUNK_LEN, 2, 0x10000, 7, 0x10000, 0x10000, NODE, 1, 0) + \
        struct.pack("<QQ", 1, P0) + bytes(16)
    ck = key(256, 228, L0)
    chunk_root = im.block([(ck, chunk)], owner=3)

    # --- superbloc
    sb = bytearray(4096)
    sb[0x20:0x30] = FSID
    struct.pack_into("<Q", sb, 0x30, 0x10000)
    sb[0x40:0x48] = b"_BHRfS_M"
    struct.pack_into("<QQQ", sb, 0x48, cur_gen, root, chunk_root)
    struct.pack_into("<QQ", sb, 0x70, 0x600000, 0x100000)
    struct.pack_into("<Q", sb, 0x80, 6)
    struct.pack_into("<Q", sb, 0x88, 1)
    struct.pack_into("<IIII", sb, 0x90, NODE, NODE, NODE, NODE)
    struct.pack_into("<I", sb, 0xA0, 17 + len(chunk))
    struct.pack_into("<H", sb, 0xC4, 0)
    sb[0xC6], sb[0xC7] = 0, 0
    struct.pack_into("<Q", sb, 0xC9, 1)                  # devid
    sb[0x12B:0x12B + 9] = b"MosaikTst"
    sb[0x32B:0x32B + 17 + len(chunk)] = ck + chunk
    for i, (r, g) in enumerate(((old_root, old_gen), (dead_root, old_gen - 1), (root, cur_gen))):
        struct.pack_into("<QQ", sb, 0xB2B + 168 * i, r, g)
    struct.pack_into("<I", sb, 0, crc32c(bytes(sb[32:])))
    im.buf[0x10000:0x11000] = sb
    info.update(gen=cur_gen, old_gen=old_gen, root=root, label="MosaikTst", zstd=with_zstd)
    return bytes(im.buf), info
