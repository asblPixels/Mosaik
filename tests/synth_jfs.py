"""Fabrication d'une image JFS synthétique (mkfs.jfs absent) pour les tests, disposition de fs/jfs/*.h."""
import struct

BS = 4096
NBLOCKS = 2048


def pxd(ln, addr):
    return struct.pack("<II", (ln & 0xFFFFFF) | ((addr >> 32) << 24), addr & 0xFFFFFFFF)


def xad(off, ln, addr, flag=0):
    return bytes([flag, 0, 0, off >> 32]) + struct.pack("<I", off & 0xFFFFFFFF) + pxd(ln, addr)


def xtree(xads, flag=0x03, nextindex=None, size=288):
    b = bytearray(size)
    b[16] = flag
    struct.pack_into("<HH", b, 18, 2 + len(xads) if nextindex is None else nextindex, size // 16)
    for i, x in enumerate(xads):
        b[32 + 16 * i:48 + 16 * i] = x
    return bytes(b)


def leaf_slots(name, ino):
    """Emplacements (32 octets) d'une entrée de feuille : tête (11 caractères) + suites (15 caractères)."""
    u = name.encode("utf-16-le")
    head = bytearray(32)
    struct.pack_into("<IbB", head, 0, ino, -1, len(name))
    head[6:6 + min(22, len(u))] = u[:22]
    conts, rest = [], u[22:]
    while rest:
        c = bytearray(32)
        part = rest[:30]
        struct.pack_into("<bB", c, 0, -1, len(part) // 2)
        c[2:2 + len(part)] = part
        conts.append(c)
        rest = rest[30:]
    return head, conts


def place(entries, first_slot):
    """entries : [(nom, ino, vivant)] -> (emplacements {index: octets}, stbl des vivants)."""
    slots, stbl, k = {}, [], first_slot
    for name, ino, live in entries:
        head, conts = leaf_slots(name, ino)
        h = k
        k += 1
        prev = head
        for c in conts:
            struct.pack_into("<b", prev, 4 if prev is head else 0, k)
            slots[k] = c
            prev = c
            k += 1
        slots[h] = head
        if live:
            stbl.append(h)
    return slots, stbl


def dtroot(slots, stbl, flag=0x03, parent=2):
    b = bytearray(288)
    b[16], b[17] = flag, len(stbl)
    struct.pack_into("<I", b, 20, parent)
    for i, s in enumerate(stbl):
        struct.pack_into("<b", b, 24 + i, s)
    for k, v in slots.items():
        assert 1 <= k <= 8
        b[32 * k:32 * k + 32] = v
    return bytes(b)


def dtpage(slots, stbl, flag=0x02):
    b = bytearray(BS)
    b[16], b[17], b[20], b[21] = flag, len(stbl), 128, 1
    for i, s in enumerate(stbl):
        struct.pack_into("<b", b, 32 + i, s)
    for k, v in slots.items():
        b[32 * k:32 * k + 32] = v
    return bytes(b)


def dinode(ino, mode, size, body, nlink=1, mtime=1600000000):
    d = bytearray(512)
    struct.pack_into("<III", d, 4, 16, ino, 1)
    struct.pack_into("<QQI", d, 24, size, 0, nlink)
    struct.pack_into("<I", d, 52, mode)
    struct.pack_into("<I", d, 72, mtime)
    d[224:224 + len(body)] = body
    return bytes(d)


def image(label="JFSTEST"):
    img = bytearray(NBLOCKS * BS)
    exp = {"live": {}, "deleted": {}}

    def put(blk, data):
        img[blk * BS:blk * BS + len(data)] = data

    def pat(n, s):
        return bytes((i * 13 + s) % 253 for i in range(n))

    sb = bytearray(128)
    sb[0:4] = b"JFS1"
    struct.pack_into("<IQIHHIH", sb, 4, 1, NBLOCKS * 8, BS, 12, 3, 512, 9)
    sb[101:101 + len(label)] = label.encode()
    put(8, sb)
    # AIT : inode 16 = carte des inodes du fileset (page de contrôle bloc 20, IAG 0 bloc 21)
    img[0xB000 + 16 * 512:0xB000 + 17 * 512] = dinode(16, 0x8000, 2 * BS, xtree([xad(0, 1, 20), xad(1, 1, 21)]))
    ctl = bytearray(BS)
    struct.pack_into("<IIIIII", ctl, 0, 0xFFFFFFFF, 1, 32, 23, 4, 2)
    put(20, ctl)
    iag = bytearray(BS)
    allocated = 0
    for i in (0, 1, 2, 3, 4, 5, 6):
        allocated |= 0x80000000 >> i
    struct.pack_into("<I", iag, 2560, allocated)
    struct.pack_into("<I", iag, 2048, allocated)
    iag[3072:3080] = pxd(4, 24)
    put(21, iag)
    inodes = {}
    # fichier 4 : deux extents et un trou
    d4 = bytearray(pat(3 * BS + 5, 1))
    d4[BS:2 * BS] = bytes(BS)
    put(40, d4[:BS])
    put(41, d4[2 * BS:])
    inodes[4] = dinode(4, 0x81A4, len(d4), xtree([xad(0, 1, 40), xad(2, 2, 41)]))
    exp["live"]["a.txt"] = bytes(d4)
    # fichier 6 : xtree interne -> page feuille
    d6 = pat(8000, 2)
    put(50, d6)
    put(31, xtree([xad(0, 2, 50)], flag=0x02, size=BS))
    inodes[6] = dinode(6, 0x81A4, len(d6), xtree([xad(0, 1, 31)], flag=0x05))
    long_name = "un_nom_de_fichier_long.bin"
    exp["live"]["sous/" + long_name] = d6
    # supprimés : nlink 0, bit pmap à zéro, nextindex remis à 2 mais xad restés en place
    d7 = pat(1000, 3)
    put(60, d7)
    inodes[7] = dinode(7, 0x81A4, len(d7), xtree([xad(0, 1, 60)], nextindex=2), nlink=0)
    exp["deleted"]["efface.jpg"] = d7
    d8 = pat(300, 4)
    put(61, d8)
    inodes[8] = dinode(8, 0x81A4, len(d8), xtree([xad(0, 1, 61)], nextindex=2), nlink=0)
    exp["deleted"]["_inodes_orphelins/inode_8"] = d8
    # répertoires
    slots, stbl = place([("a.txt", 4, True), ("sous", 5, True), ("efface.jpg", 7, False)], 1)
    inodes[2] = dinode(2, 0x41ED, 1, dtroot(slots, stbl))
    pslots, pstbl = place([(long_name, 6, True)], 2)
    put(30, dtpage(pslots, pstbl))
    internal = bytearray(32)
    internal[0:8] = pxd(1, 30)
    struct.pack_into("<bB", internal, 8, -1, 1)
    inodes[5] = dinode(5, 0x41ED, 1, dtroot({1: bytes(internal)}, [1], flag=0x05))
    for ino, d in inodes.items():
        img[24 * BS + ino * 512:24 * BS + ino * 512 + 512] = d
    return bytes(img), exp
