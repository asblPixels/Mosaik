"""Fabrication de volumes synthétiques (FAT16, exFAT, NTFS) pour les tests, en Python pur.

Les structures sont minimales mais conformes à ce que lisent les moteurs de Mosaïk.
"""
import struct


# ─────────────────────────── FAT16 ───────────────────────────
def _lfn_checksum(short11):
    s = 0
    for c in short11:
        s = (((s & 1) << 7) + (s >> 1) + c) & 0xFF
    return s


def _lfn_entries(name, short11, deleted):
    chk = _lfn_checksum(short11)
    u = name.encode("utf-16-le") + b"\x00\x00"
    u += b"\xff" * ((-len(u)) % 26)
    parts = [u[i:i + 26] for i in range(0, len(u), 26)]
    out = []
    for k, p in enumerate(parts):
        seq = k + 1
        if k == len(parts) - 1:
            seq |= 0x40
        e = bytearray(32)
        e[0] = 0xE5 if deleted else seq
        e[1:11], e[11], e[13] = p[0:10], 0x0F, chk
        e[14:26], e[28:32] = p[10:22], p[22:26]
        out.append(bytes(e))
    return list(reversed(out))


def dir_entry(short, ext, attr, cluster, size, deleted=False, long_name=None, date=0x5A21, time=0x6000):
    s11 = (short.ljust(8)[:8] + ext.ljust(3)[:3]).encode("ascii")
    e = bytearray(32)
    e[0:11] = s11
    e[11] = attr
    struct.pack_into("<HH", e, 22, time, date)
    struct.pack_into("<HHI", e, 20, cluster >> 16, 0, 0)
    struct.pack_into("<HI", e, 26, cluster & 0xFFFF, size)
    out = _lfn_entries(long_name, s11, deleted) if long_name else []
    if deleted:
        e[0] = 0xE5
    return b"".join(out) + bytes(e)


def fat16_volume(files, total_sectors=40960, spc=4):
    """files : liste de dicts {name, ext, long, data, deleted, dir(optionnel: nom de dossier)}.
    Renvoie (octets du volume, {nom_long: données})."""
    return fat_volume(files, bits=16, total_sectors=total_sectors, spc=spc)


def _fat_set(fat, bits, c, v):
    if bits == 12:
        i = c + c // 2
        if c & 1:
            fat[i] = (fat[i] & 0x0F) | ((v << 4) & 0xF0)
            fat[i + 1] = (v >> 4) & 0xFF
        else:
            fat[i] = v & 0xFF
            fat[i + 1] = (fat[i + 1] & 0xF0) | ((v >> 8) & 0x0F)
    elif bits == 16:
        struct.pack_into("<H", fat, c * 2, v & 0xFFFF)
    else:
        struct.pack_into("<I", fat, c * 4, v & 0x0FFFFFFF)


def fat_volume(files, bits=16, total_sectors=None, spc=None):
    """Volume FAT12, FAT16 ou FAT32 (mêmes `files` que fat16_volume).

    FAT12 : 3 000 secteurs, 1 secteur par cluster ; FAT16 : 40 960 secteurs, 4 par cluster ;
    FAT32 : 67 000 secteurs, 1 par cluster (plus de 65 525 clusters, racine au cluster 2)."""
    total_sectors = total_sectors or {12: 3000, 16: 40960, 32: 67000}[bits]
    spc = spc or {12: 1, 16: 4, 32: 1}[bits]
    bps, nfats = 512, 2
    reserved = 32 if bits == 32 else 1
    root_entries = 0 if bits == 32 else (224 if bits == 12 else 512)
    clusters_est = total_sectors // spc
    fatsz = (clusters_est * bits // 8 + bps + 8) // bps
    root_sectors = root_entries * 32 // bps
    data_start = (reserved + nfats * fatsz + root_sectors) * bps
    cs = bps * spc
    vol = bytearray(total_sectors * bps)
    b = bytearray(512)
    b[0:3] = b"\xeb\x3c\x90"
    b[3:11] = b"MSDOS5.0"
    struct.pack_into("<HBHBHHBHHHII", b, 11, bps, spc, reserved, nfats, root_entries,
                     total_sectors if total_sectors < 65536 else 0, 0xF8, 0 if bits == 32 else fatsz, 63, 255, 0,
                     total_sectors if total_sectors >= 65536 else 0)
    if bits == 32:
        struct.pack_into("<IHHI", b, 36, fatsz, 0, 0, 2)
        b[64], b[66] = 0x80, 0x29
        b[71:82], b[82:90] = b"TESTVOL    ", b"FAT32   "
    else:
        b[36], b[38] = 0x80, 0x29
        b[43:54], b[54:62] = b"TESTVOL    ", (b"FAT12   " if bits == 12 else b"FAT16   ")
    b[510:512] = b"\x55\xaa"
    vol[0:512] = b
    fat = bytearray(fatsz * bps)
    eoc = (1 << min(bits, 28)) - 1
    _fat_set(fat, bits, 0, eoc - 7)
    _fat_set(fat, bits, 1, eoc)
    nxt = 2
    root = bytearray()
    root_cluster = None
    if bits == 32:
        root_cluster, nxt = 2, 3
        _fat_set(fat, bits, 2, eoc)
    dirs = {}
    expected = {}

    def coff(c):
        return data_start + (c - 2) * cs

    for f in files:
        data = f["data"]
        n = max(1, (len(data) + cs - 1) // cs)
        start = nxt
        if f.get("gap"):
            start += f["gap"]           # cluster occupé intercalé
        vol[coff(start):coff(start) + len(data)] = data
        if not f.get("deleted"):
            for k in range(n):
                _fat_set(fat, bits, start + k, eoc if k == n - 1 else start + k + 1)
        nxt = start + n
        ent = dir_entry(f["name"], f["ext"], 0x20, start, len(data), f.get("deleted", False), f.get("long"))
        if f.get("dir"):
            dirs.setdefault(f["dir"], bytearray()).extend(ent)
            expected[f["dir"] + "/" + (f.get("long") or f["name"])] = data
        else:
            root += ent
            expected[f.get("long") or f["name"]] = data
    for dname, content in dirs.items():
        c = nxt
        nxt += 1
        _fat_set(fat, bits, c, eoc)
        dot = dir_entry(".", "", 0x10, c, 0) + dir_entry("..", "", 0x10, 0, 0)
        blob = bytes(dot) + bytes(content)
        vol[coff(c):coff(c) + len(blob)] = blob
        root += dir_entry(dname[:8].upper(), "", 0x10, c, 0, long_name=dname)
    fo = reserved * bps
    for i in range(nfats):
        vol[fo + i * fatsz * bps:fo + (i + 1) * fatsz * bps] = fat
    ro = coff(root_cluster) if bits == 32 else (reserved + nfats * fatsz) * bps
    vol[ro:ro + len(root)] = root
    return bytes(vol), expected


def fat_layout(vol):
    """Positions utiles d'un volume FAT fabriqué : {fat, fatsz, root, data, cs, bits}."""
    bps, spc, reserved, nfats, root_entries = struct.unpack_from("<HBHBH", vol, 11)
    fatsz = struct.unpack_from("<H", vol, 22)[0] or struct.unpack_from("<I", vol, 36)[0]
    fat = reserved * bps
    root = fat + nfats * fatsz * bps
    data = root + root_entries * 32
    bits = 32 if vol[82:87] == b"FAT32" else (12 if vol[54:59] == b"FAT12" else 16)
    if bits == 32:
        root = data
    return {"fat": fat, "fatsz": fatsz * bps, "root": root, "data": data, "cs": bps * spc, "bits": bits}


# ─────────────────────────── exFAT ───────────────────────────
def exfat_volume(files, sectors=4096, spc_shift=3):
    bps = 512
    cs = bps << spc_shift
    fat_off, fat_len = 24, 8
    heap_off = 32
    nclusters = (sectors - heap_off) >> spc_shift
    vol = bytearray(sectors * bps)
    b = bytearray(512)
    b[0:3] = b"\xeb\x76\x90"
    b[3:11] = b"EXFAT   "
    struct.pack_into("<QQIIIII", b, 64, 0, sectors, fat_off, fat_len, heap_off, nclusters, 4)
    b[108], b[109], b[110] = 9, spc_shift, 1
    b[510:512] = b"\x55\xaa"
    vol[0:512] = b
    fat = bytearray(fat_len * bps)
    struct.pack_into("<II", fat, 0, 0xFFFFFFF8, 0xFFFFFFFF)

    def coff(c):
        return heap_off * bps + (c - 2) * cs
    # cluster 2 : bitmap, 3 : upcase (vide), 4 : racine
    bitmap = bytearray((nclusters + 7) // 8)

    def alloc(c):
        bitmap[(c - 2) // 8] |= 1 << ((c - 2) % 8)
    for c in (2, 3, 4):
        alloc(c)
        struct.pack_into("<I", fat, c * 4, 0xFFFFFFFF)
    root = bytearray()
    e = bytearray(32)
    e[0] = 0x81
    struct.pack_into("<IQ", e, 20, 2, len(bitmap))
    root += e
    nxt = 5
    expected = {}
    for f in files:
        data = f["data"]
        n = max(1, (len(data) + cs - 1) // cs)
        first = nxt
        vol[coff(first):coff(first) + len(data)] = data
        nxt += n
        deleted = f.get("deleted", False)
        if not deleted:
            for k in range(n):
                alloc(first + k)
        name = f["name"]
        nent = (len(name) + 14) // 15
        fe = bytearray(32)
        fe[0] = 0x05 if deleted else 0x85
        fe[1] = 1 + nent
        struct.pack_into("<H", fe, 4, 0x20)
        se = bytearray(32)
        se[0] = 0x40 if deleted else 0xC0
        se[1] = 0x03                       # alloc possible + NoFatChain
        se[3] = len(name)
        struct.pack_into("<QIQ", se, 8, len(data), 0, 0)
        struct.pack_into("<IQ", se, 20, first, len(data))
        root += fe + se
        for k in range(nent):
            ne = bytearray(32)
            ne[0] = 0x41 if deleted else 0xC1
            chunk = name[k * 15:(k + 1) * 15].encode("utf-16-le")
            ne[2:2 + len(chunk)] = chunk
            root += ne
        expected[name] = data
    vol[fat_off * bps:fat_off * bps + len(fat)] = fat
    vol[coff(2):coff(2) + len(bitmap)] = bitmap
    vol[coff(4):coff(4) + len(root)] = root
    return bytes(vol), expected


# ─────────────────────────── NTFS ───────────────────────────
REC = 1024
BPS = 512
CS = 4096


def _runlist(runs):
    out, prev = b"", 0
    for lcn, cnt in runs:
        lb = cnt.to_bytes((cnt.bit_length() + 8) // 8, "little")
        d = lcn - prev
        ob = d.to_bytes(max(1, (d.bit_length() + 8) // 8), "little", signed=True)
        out += bytes([(len(ob) << 4) | len(lb)]) + lb + ob
        prev = lcn
    return out + b"\x00"


def _attr_resident(t, value, name=""):
    nm = name.encode("utf-16-le")
    hdr = 0x18
    voff = hdr + len(nm)
    voff += (-voff) % 8
    ln = voff + len(value)
    ln += (-ln) % 8
    a = bytearray(ln)
    struct.pack_into("<IIBBHHH", a, 0, t, ln, 0, len(name), hdr, 0, 0)
    struct.pack_into("<IH", a, 0x10, len(value), voff)
    a[hdr:hdr + len(nm)] = nm
    a[voff:voff + len(value)] = value
    return bytes(a)


def _attr_nonres(t, runs, size, flags=0):
    rl = _runlist(runs)
    ln = 0x40 + len(rl)
    ln += (-ln) % 8
    a = bytearray(ln)
    total = sum(c for _, c in runs)
    struct.pack_into("<IIBBHHH", a, 0, t, ln, 1, 0, 0x40, flags, 0)
    struct.pack_into("<QQHH", a, 0x10, 0, total - 1, 0x40, 0)
    struct.pack_into("<QQQ", a, 0x28, total * CS, size, size)
    a[0x40:0x40 + len(rl)] = rl
    return bytes(a)


def _fname(parent, name, pseq=1, size=0):
    v = bytearray(0x42)
    struct.pack_into("<Q", v, 0, parent | (pseq << 48))
    struct.pack_into("<QQ", v, 0x28, size, size)
    v[0x40], v[0x41] = len(name), 1
    return bytes(v) + name.encode("utf-16-le")


def _stdinfo(mtime_unix):
    v = bytearray(0x48)
    t = int(mtime_unix * 1e7) + 116444736000000000
    struct.pack_into("<QQQQ", v, 0, t, t, t, t)
    return bytes(v)


def _record(attrs, flags, seq=1):
    r = bytearray(REC)
    r[0:4] = b"FILE"
    usn_count = REC // BPS + 1
    struct.pack_into("<HH", r, 4, 0x30, usn_count)
    struct.pack_into("<HHH", r, 0x10, seq, 1, 0x38)
    struct.pack_into("<H", r, 0x16, flags)
    pos = 0x38
    for a in attrs:
        r[pos:pos + len(a)] = a
        pos += len(a)
    r[pos:pos + 4] = b"\xff\xff\xff\xff"
    struct.pack_into("<II", r, 0x18, pos + 8, REC)
    # correctifs de mise à jour (fixups)
    usn = b"\x07\x00"
    r[0x30:0x32] = usn
    for i in range(1, usn_count):
        end = i * BPS - 2
        r[0x30 + 2 * i:0x32 + 2 * i] = r[end:end + 2]
        r[end:end + 2] = usn
    return bytes(r)


def ntfs_volume(files, clusters=512, mirror=False):
    """files : [{name, data, deleted, dir (nom ou None), resident(bool)}].
    Organisation : cluster 4.. = MFT (32 enregistrements), données à partir du cluster 64."""
    size = clusters * CS
    vol = bytearray(size)
    b = bytearray(512)
    b[0:3] = b"\xeb\x52\x90"
    b[3:11] = b"NTFS    "
    struct.pack_into("<HB", b, 11, BPS, CS // BPS)
    struct.pack_into("<Q", b, 0x28, size // BPS - 1)
    struct.pack_into("<QQ", b, 0x30, 4, 2)
    struct.pack_into("<b", b, 0x40, -10)            # 2^10 = 1024 octets par enregistrement
    b[510:512] = b"\x55\xaa"
    vol[0:512] = b
    vol[size - 512:size] = b                        # copie de secours
    mft_lcn, nrec = 4, 32
    mft_clusters = nrec * REC // CS
    recs = {}
    bitmap = bytearray(clusters // 8)

    def use(lcn, n):
        for k in range(n):
            bitmap[(lcn + k) // 8] |= 1 << ((lcn + k) % 8)
    use(0, 64)
    recs[0] = _record([_attr_resident(0x10, _stdinfo(0)), _attr_resident(0x30, _fname(5, "$MFT")),
                       _attr_nonres(0x80, [(mft_lcn, mft_clusters)], nrec * REC)], 1)
    recs[5] = _record([_attr_resident(0x30, _fname(5, ".")), ], 3, seq=5)
    nxt = 64
    dirs, expected = {}, {}
    rn = 16
    for f in files:
        if f.get("dir") and f["dir"] not in dirs:
            dirs[f["dir"]] = rn
            recs[rn] = _record([_attr_resident(0x10, _stdinfo(1600000000)), _attr_resident(0x30, _fname(5, f["dir"]))], 3)
            rn += 1
    for f in files:
        data = f["data"]
        parent = dirs.get(f.get("dir"), 5)
        pseq = 1 if parent != 5 else 5
        if f.get("resident"):
            dattr = _attr_resident(0x80, data)
        else:
            n = (len(data) + CS - 1) // CS
            if f.get("fragmented") and n >= 2:
                h = n // 2
                runs = [(nxt, h), (nxt + h + 3, n - h)]
                for (lcn, cnt), piece in zip(runs, (data[:h * CS], data[h * CS:])):
                    vol[lcn * CS:lcn * CS + len(piece)] = piece
                nxt += n + 3
            else:
                runs = [(nxt, n)]
                vol[nxt * CS:nxt * CS + len(data)] = data
                nxt += n
            if not f.get("deleted"):
                for lcn, cnt in runs:
                    use(lcn, cnt)
            dattr = _attr_nonres(0x80, runs, len(data))
        recs[rn] = _record([_attr_resident(0x10, _stdinfo(f.get("mtime", 1700000000))),
                            _attr_resident(0x30, _fname(parent, f["name"], pseq, len(data))), dattr],
                           0 if f.get("deleted") else 1)
        expected[(f["dir"] + "/" if f.get("dir") else "") + f["name"]] = data
        rn += 1
    recs[6] = _record([_attr_resident(0x30, _fname(5, "$Bitmap")), _attr_resident(0x80, bytes(bitmap))], 1)
    for n, r in recs.items():
        o = mft_lcn * CS + n * REC
        vol[o:o + REC] = r
    if mirror:                                      # $MFTMirr au cluster 2 : copie des 4 premiers enregistrements
        vol[2 * CS:2 * CS + 4 * REC] = vol[mft_lcn * CS:mft_lcn * CS + 4 * REC]
    return bytes(vol), expected


NTFS_MFT = 4 * CS                                   # octet du début de la MFT dans ntfs_volume


def mbr(parts, disk_size):
    """parts : [(début_octet, taille_octets, type)] → secteur MBR."""
    s = bytearray(512)
    for i, (start, size, t) in enumerate(parts):
        struct.pack_into("<B3sB3sII", s, 446 + 16 * i, 0, b"\0\0\0", t, b"\0\0\0", start // 512, size // 512)
    s[510:512] = b"\x55\xaa"
    return bytes(s)


def mbr_extended(primary, logical, disk_size, ext_start, ext_size):
    """MBR avec une partition étendue (type 0x0F) contenant des partitions logiques.

    primary : [(début_octet, taille, type)] ; logical : [(début_octet, taille, type)] triées.
    Renvoie {octet: secteur} : MBR et chaîne d'EBR (un EBR juste avant chaque logique)."""
    out = {0: mbr(list(primary) + [(ext_start, ext_size, 0x0F)], disk_size)}
    for i, (start, size, t) in enumerate(logical):
        ebr_off = start - 512 * 63 if i else ext_start
        e = bytearray(512)
        struct.pack_into("<B3sB3sII", e, 446, 0, b"\0\0\0", t, b"\0\0\0", (start - ebr_off) // 512, size // 512)
        if i + 1 < len(logical):
            nxt = logical[i + 1][0] - 512 * 63
            struct.pack_into("<B3sB3sII", e, 462, 0, b"\0\0\0", 0x05, b"\0\0\0", (nxt - ext_start) // 512,
                             (logical[i + 1][1] + 63 * 512) // 512)
        e[510:512] = b"\x55\xaa"
        out[ebr_off] = bytes(e)
    return out


# ─────────────────────────── variantes abîmées (fuzzing déterministe) ───────────────────────────
def mutate(base, rng, zones, nbytes=(1, 24), truncate=0.15):
    """Variante abîmée de `base` : troncature (probabilité `truncate`) ou octets aléatoires dans
    les zones [(début, fin)] (structures sensibles). Renvoie bytes."""
    b = bytearray(base)
    if rng.random() < truncate:
        lo, hi = zones[rng.randrange(len(zones))]
        return bytes(b[:rng.randrange(max(1, lo), max(lo + 2, min(hi, len(b))))])
    for _ in range(rng.randrange(*nbytes)):
        lo, hi = zones[rng.randrange(len(zones))]
        hi = min(hi, len(b))
        if hi <= lo:
            continue
        p = rng.randrange(lo, hi)
        kind = rng.random()
        if kind < 0.6:
            b[p] = rng.randrange(256)
        elif kind < 0.8 and p + 4 <= len(b):
            struct.pack_into("<I", b, p, rng.choice((0, 1, 0xFFFFFFFF, 0x7FFFFFFF, 0x80000000, rng.getrandbits(32))))
        elif p + 8 <= len(b):
            struct.pack_into("<Q", b, p, rng.choice((0, 0xFFFFFFFFFFFFFFFF, 1 << 62, rng.getrandbits(64))))
    return bytes(b)
