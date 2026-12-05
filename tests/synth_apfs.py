"""Fabrication d'une image APFS synthétique (aucun outil de formatage APFS sous Linux) pour les tests.

Disposition d'après « Apple File System Reference » : conteneur NXSB (bloc 0 + zone des descripteurs
avec deux checkpoints), object maps physiques, volume APSB à arbre virtuel sur deux niveaux, ancien
checkpoint (fichiers supprimés), instantané, second volume chiffré, fichiers compressés decmpfs.
Contient aussi un petit compresseur LZVN (glouton) pour fabriquer les données.
"""
import struct
import zlib

from turbo.fs_apfs import fletcher64, name_hash

BS = 4096
NBLOCKS = 256
T_NX, T_BTREE, T_NODE, T_OMAP, T_FS = 0x80000001, 0x2, 0x3, 0x4000000B, 0xD
PHYS = 0x40000000
ROOT, LEAF, FIXED = 1, 2, 4
NS = 1000000000


def seal(b):
    b = bytearray(b)
    struct.pack_into("<Q", b, 0, fletcher64(bytes(b)))
    return bytes(b)


def obj(oid, xid, typ, subtype, body=b"", size=BS):
    b = bytearray(size)
    struct.pack_into("<QQII", b, 8, oid, xid, typ, subtype)
    b[32:32 + len(body)] = body
    return b


def node(oid, xid, level, items, root=True, fixed=False, physical=False, subtype=0xE, ks=16, vs=16):
    typ = (T_BTREE if root else T_NODE) | (PHYS if physical else 0)
    b = obj(oid, xid, typ, subtype)
    flags = (ROOT if root else 0) | (LEAF if level == 0 else 0) | (FIXED if fixed else 0)
    esz = 4 if fixed else 8
    tlen = len(items) * esz
    struct.pack_into("<HHI", b, 32, flags, level, len(items))
    struct.pack_into("<HH", b, 40, 0, tlen)
    kstart = 56 + tlen
    vend = BS - (40 if root else 0)
    kpos, voff = 0, 0
    for i, (k, v) in enumerate(items):
        b[kstart + kpos:kstart + kpos + len(k)] = k
        voff += len(v)
        b[vend - voff:vend - voff + len(v)] = v
        if fixed:
            struct.pack_into("<HH", b, 56 + 4 * i, kpos, voff)
        else:
            struct.pack_into("<HHHH", b, 56 + 8 * i, kpos, len(k), voff, len(v))
        kpos += len(k)
    assert kstart + kpos < vend - voff, "nœud trop plein"
    if root:
        struct.pack_into("<IIIIIIQQ", b, BS - 40, 0x10 if physical else 0, BS, ks if fixed else 0, vs if fixed else 0,
                         0, 0, len(items), 1)
    return seal(b)


def omap_tree(paddr, xid, entries):
    """Feuille racine d'object map : entries [(oid, xid, adresse, drapeaux)]."""
    items = [(struct.pack("<QQ", o, x), struct.pack("<IIQ", f, BS, p)) for o, x, p, f in sorted(entries)]
    return node(paddr, xid, 0, items, fixed=True, physical=True, subtype=0xB)


def omap_obj(paddr, xid, tree):
    return seal(obj(paddr, xid, T_OMAP, 0, struct.pack("<IIIIQ", 0, 0, T_BTREE | PHYS, T_BTREE | PHYS, tree)))


# ───────────────────────── enregistrements de l'arbre de fichiers
def hdr(oid, typ):
    return struct.pack("<Q", (typ << 60) | oid)


def inode(oid, parent, mode, name=None, size=None, priv=None, t=1700000000, nlink=1, bsd=0):
    v = struct.pack("<QQQQQQQiIIIIIHHQ", parent, oid if priv is None else priv, (t - 100) * NS, t * NS, t * NS,
                    (t + 5) * NS, 0, nlink, 0, 0, bsd, 501, 20, mode, 0, 0)
    xf = []
    if name is not None:
        xf.append((4, name.encode() + b"\0"))
    if size is not None:
        xf.append((8, struct.pack("<QQQQQ", size, (size + BS - 1) // BS * BS, 0, 0, 0)))
    data = b""
    heads = b""
    for t_, d in xf:
        heads += struct.pack("<BBH", t_, 0, len(d))
        data += d + bytes((-len(d)) % 8)
    v += struct.pack("<HH", len(xf), len(data)) + heads + data
    return hdr(oid, 3), v


def drec(parent, name, child, dtype, hashed=True):
    nb = name.encode() + b"\0"
    if hashed:
        k = hdr(parent, 9) + struct.pack("<I", len(nb) | (name_hash(name, True) << 10)) + nb
    else:
        k = hdr(parent, 9) + struct.pack("<H", len(nb)) + nb
    return k, struct.pack("<QQH", child, 0, dtype)


def extent(priv, logical, length, phys):
    return hdr(priv, 8) + struct.pack("<Q", logical), struct.pack("<QQQ", length, phys, 0)


def xattr(oid, name, data, stream=False):
    nb = name.encode() + b"\0"
    return hdr(oid, 4) + struct.pack("<H", len(nb)) + nb, struct.pack("<HH", 1 if stream else 2, len(data)) + data


def snap_rec(xid, name, sblock, t):
    nb = name.encode() + b"\0"
    return hdr(xid, 1), struct.pack("<QQQQQIIH", 0, sblock, t * NS, t * NS, 0, 0, 0, len(nb)) + nb


def apsb(oid, xid, name, omap, root, snap=0, encrypted=False, uuid=b"U" * 16):
    b = obj(oid, xid, T_FS, 0)
    b[32:36] = b"APSB"
    struct.pack_into("<Q", b, 0x38, 1)                       # insensible à la casse : clés hachées
    struct.pack_into("<III", b, 0x74, T_BTREE, 0, T_BTREE | PHYS)
    struct.pack_into("<QQQQ", b, 0x80, omap, root, 0, snap)
    b[0xF0:0x100] = uuid
    struct.pack_into("<Q", b, 0x108, 0 if encrypted else 1)
    nb = name.encode()
    b[0x2C0:0x2C0 + len(nb)] = nb
    return seal(b)


def nxsb(xid, omap, fs_oids):
    b = obj(1, xid, T_NX, 0)
    b[32:36] = b"NXSB"
    struct.pack_into("<IQ", b, 36, BS, NBLOCKS)
    struct.pack_into("<IIQQ", b, 0x68, 8, 8, 1, 9)
    struct.pack_into("<Q", b, 0xA0, omap)
    struct.pack_into("<I", b, 0xB4, 100)
    for i, o in enumerate(fs_oids):
        struct.pack_into("<Q", b, 0xB8 + 8 * i, o)
    return seal(b)


# ───────────────────────── compresseur LZVN (pour fabriquer les données de test)
def lzvn_encode(data):
    out, lits, i, prev = bytearray(), bytearray(), 0, 0
    n = len(data)

    def flush():
        while lits:
            k = min(len(lits), 271)
            if k >= 16:
                out.extend((0xE0, k - 16))
            else:
                k = min(k, 15)
                out.append(0xE0 | k)
            out.extend(lits[:k])
            del lits[:k]

    while i < n:
        best_l, best_d = 0, 0
        lo = max(0, i - 0xFFFF)
        for j in range(i - 1, lo - 1, -1):
            ln = 0
            while i + ln < n and data[j + ln] == data[i + ln] and ln < 271:
                ln += 1
            if ln > best_l:
                best_l, best_d = ln, i - j
                if ln >= 64:
                    break
            if i - j > 4096 and best_l >= 3:
                break
        if best_l < 3:
            lits.append(data[i])
            i += 1
            continue
        m, d = best_l, best_d
        if len(lits) > 3:
            flush()
        L = len(lits)
        first = min(m, (10, 8, 6, 4)[L])                  # opcodes valides selon le nombre de littéraux
        if d == prev and L == 0:
            k = min(m, 271)
            out.extend((0xF0, k - 16) if k >= 16 else (0xF0 | k,))
            i += k
            continue
        if d == prev:
            out.append((L << 6) | ((first - 3) << 3) | 6)
        elif d < 0x600:
            out.extend(((L << 6) | ((first - 3) << 3) | (d >> 8), d & 0xFF))
        elif d < 0x4000 and m >= 3:
            first = min(m, 34)
            mm = first - 3
            out.extend((0xA0 | (L << 3) | (mm >> 2), ((d & 0x3F) << 2) | (mm & 3), d >> 6))
        else:
            out.extend(((L << 6) | ((first - 3) << 3) | 7, d & 0xFF, d >> 8))
        out.extend(lits)
        del lits[:]
        prev = d
        i += first
    flush()
    out += b"\x06" + bytes(7)
    return bytes(out)


# ───────────────────────── image complète
def pattern(seed, n):
    return bytes((seed * 31 + i * 7 + (i >> 9)) & 0xFF for i in range(n))


def text(seed, n):
    base = ("Bonjour %d, ceci est un texte APFS répétitif. " % seed).encode()
    return (base * (n // len(base) + 1))[:n]


def image():
    img = bytearray(BS * NBLOCKS)

    def put(paddr, block):
        img[paddr * BS:paddr * BS + len(block)] = block

    exp = {"live": {}, "deleted": {}}
    # ---- données
    a = text(1, 3000)
    put(110, a)
    b1, b3 = pattern(2, BS), pattern(3, 5000)
    put(111, b1)
    put(112, b3)
    b = b1 + bytes(BS) + b3                                 # trou de 4 Kio au milieu
    exp["live"]["a.txt"] = a
    exp["live"]["dossier/lien.txt"] = a
    exp["live"]["dossier/b.bin"] = b
    z_in = text(4, 2500)
    exp["live"]["zlib.txt"] = z_in
    v_in = text(5, 1800) + pattern(5, 300)
    exp["live"]["lzvn.txt"] = v_in
    # fourchette de ressources zlib (2 blocs, le second stocké brut) en flux xattr
    r_zlib = text(6, 65536) + pattern(6, 4000)
    blocks = [zlib.compress(r_zlib[:65536]), b"\xff" + r_zlib[65536:]]
    tab = struct.pack("<I", len(blocks))
    pos = 4 + 8 * len(blocks)
    for blk in blocks:
        tab += struct.pack("<II", pos, len(blk))
        pos += len(blk)
    body = tab + b"".join(blocks)
    rsrc = struct.pack(">IIII", 0x100, 0x100 + 4 + len(body), len(body) + 4, 50) + bytes(0x100 - 16)
    rsrc += struct.pack(">I", len(body)) + body + bytes(50)
    put(115, rsrc)
    exp["live"]["rsrc_zlib.bin"] = r_zlib
    # fourchette de ressources LZVN (2 blocs, le second brut) en ligne
    r_lzvn = text(7, 65536) + pattern(7, 1000)
    chunks = [lzvn_encode(r_lzvn[:65536]), b"\x06" + r_lzvn[65536:]]
    offs = [4 * (len(chunks) + 1)]
    for c in chunks:
        offs.append(offs[-1] + len(c))
    rsrc8 = struct.pack("<%dI" % len(offs), *offs) + b"".join(chunks)
    exp["live"]["rsrc_lzvn.bin"] = r_lzvn
    # supprimés
    eff = pattern(8, 6000)
    put(100, eff)
    doc = text(9, 700)
    put(120, doc)
    snap = text(10, 1500)
    put(125, snap)
    exp["deleted"]["efface.jpg"] = (eff, "probable")
    exp["deleted"]["vieux/doc.txt"] = (doc, "probable")
    exp["deleted"]["ecrase.bin"] = (bytes(2000), "écrasé ?")
    exp["deleted"]["instantane.txt"] = (snap, "intact")

    DIR, REG = 0o40755, 0o100644
    t = 1700000000
    # ---- arbre courant : index 1028 -> feuilles 1030, 1031
    leaf1 = sorted([
        inode(2, 1, DIR, "root"),
        drec(2, "a.txt", 16, 8), drec(2, "dossier", 17, 4), drec(2, "zlib.txt", 30, 8),
        drec(2, "lzvn.txt", 31, 8), drec(2, "rsrc_zlib.bin", 32, 8), drec(2, "rsrc_lzvn.bin", 33, 8),
        drec(2, "lzfse.bin", 34, 8),
        inode(16, 2, REG, "a.txt", len(a), nlink=2, t=t), extent(16, 0, BS, 110), xattr(16, "user.tag", b"rouge"),
    ], key=lambda kv: kv[0][:8][::-1])
    dec = lambda ty, us, extra=b"": b"fpmc" + struct.pack("<IQ", ty, us) + extra  # noqa: E731
    leaf2 = sorted([
        inode(17, 2, DIR, "dossier"),
        drec(17, "b.bin", 18, 8), drec(17, "lien.txt", 16, 8),
        inode(18, 17, REG, "b.bin", len(b)), extent(18, 0, BS, 111), extent(18, 2 * BS, 2 * BS, 112),
        inode(30, 2, REG, "zlib.txt", bsd=0x20), xattr(30, "com.apple.decmpfs", dec(3, len(z_in), zlib.compress(z_in))),
        inode(31, 2, REG, "lzvn.txt", bsd=0x20), xattr(31, "com.apple.decmpfs", dec(7, len(v_in), lzvn_encode(v_in))),
        inode(32, 2, REG, "rsrc_zlib.bin", bsd=0x20), xattr(32, "com.apple.decmpfs", dec(4, len(r_zlib))),
        xattr(32, "com.apple.ResourceFork", struct.pack("<QQQQQQ", 40, len(rsrc), 2 * BS, 0, 0, 0), stream=True),
        extent(40, 0, 2 * BS, 115),
        inode(33, 2, REG, "rsrc_lzvn.bin", bsd=0x20), xattr(33, "com.apple.decmpfs", dec(8, len(r_lzvn))),
        xattr(33, "com.apple.ResourceFork", rsrc8),
        inode(34, 2, REG, "lzfse.bin", bsd=0x20), xattr(34, "com.apple.decmpfs", dec(11, 1234, b"bvx2xxxx")),
    ], key=lambda kv: kv[0][:8][::-1])
    put(44, node(1030, 20, 0, leaf1, root=False))
    put(45, node(1031, 20, 0, leaf2, root=False))
    put(40, node(1028, 20, 1, [(leaf1[0][0], struct.pack("<Q", 1030)), (leaf2[0][0], struct.pack("<Q", 1031))]))
    # ---- ancien arbre (checkpoint xid 10) : une seule feuille
    old = sorted([
        inode(2, 1, DIR, "root"),
        drec(2, "efface.jpg", 20, 8), drec(2, "ecrase.bin", 21, 8), drec(2, "vieux", 22, 4),
        inode(20, 2, REG, "efface.jpg", len(eff)), extent(20, 0, 2 * BS, 100),
        inode(21, 2, REG, "ecrase.bin", 2000), extent(21, 0, 2 * BS, 109),
        inode(22, 2, DIR, "vieux"), drec(22, "doc.txt", 23, 8),
        inode(23, 22, REG, "doc.txt", len(doc)), extent(23, 0, BS, 120),
    ], key=lambda kv: kv[0][:8][::-1])
    put(43, node(1028, 10, 0, old))
    # ---- instantané (xid 15)
    sn = sorted([inode(2, 1, DIR, "root"), drec(2, "instantane.txt", 24, 8),
                 inode(24, 2, REG, "instantane.txt", len(snap)), extent(24, 0, BS, 125)],
                key=lambda kv: kv[0][:8][::-1])
    put(42, node(1028, 15, 0, sn))
    put(50, node(50, 20, 0, [snap_rec(15, "avant-menage", 23, t)], physical=True, subtype=0x10))
    # ---- object maps des volumes
    put(31, omap_tree(31, 20, [(1028, 20, 40, 0), (1030, 20, 44, 0), (1031, 20, 45, 0), (1028, 15, 42, 0)]))
    put(30, omap_obj(30, 20, 31))
    put(33, omap_tree(33, 10, [(1028, 10, 43, 0)]))
    put(32, omap_obj(32, 10, 33))
    # ---- superblocs de volumes
    put(20, apsb(1026, 20, "Macintosh HD", 30, 1028, snap=50))
    put(21, apsb(1026, 10, "Macintosh HD", 32, 1028))
    put(22, apsb(1027, 20, "Secret", 30, 1028, encrypted=True, uuid=b"S" * 16))
    put(23, apsb(1026, 15, "Macintosh HD", 30, 1028))
    # ---- object maps du conteneur
    put(11, omap_tree(11, 20, [(1026, 20, 20, 0), (1027, 20, 22, 0)]))
    put(10, omap_obj(10, 20, 11))
    put(13, omap_tree(13, 10, [(1026, 10, 21, 0)]))
    put(12, omap_obj(12, 10, 13))
    # ---- checkpoints : zone des descripteurs (blocs 1-8)
    put(1, nxsb(10, 12, [1026]))
    put(2, seal(obj(2, 10, 0x4000000C, 0)))
    put(3, nxsb(20, 10, [1026, 1027]))
    put(4, seal(obj(4, 20, 0x4000000C, 0)))
    put(0, nxsb(20, 10, [1026, 1027]))
    return bytes(img), exp
