"""Supports Apple anciens et iPod : HFS, MFS, HFS+ (seul ou en conteneur HFS), APM, titres d'iPod.

Toutes les images sont synthétiques (fabriquées ici, en mémoire) : aucun vrai support Apple n'a
servi, voir les limites dans turbo/fs_apple.py.
"""
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import synth  # noqa: E402
from mosaik_app import recuperation  # noqa: E402
from turbo import fs_apple, fs_undelete, partitions as pt  # noqa: E402

MAC = 2082844800
T1 = 1000000000                          # 2001-09-09
T2 = 1200000000


class Mem:
    """Lecteur sur des octets (même interface que FileReader)."""

    def __init__(self, data):
        self.data, self.size = bytes(data), len(data)

    def read(self, off, n):
        return self.data[off:off + n] if 0 <= off < self.size else b""


def _pad(b):
    return b + b"\0" * (len(b) & 1)


def _btree(records, nsize):
    """Fichier d'arbre B : nœud 0 = en-tête, puis des feuilles chaînées (fLink) contenant les enregistrements."""
    leaves, cur, used = [], [], 16
    for r in records:
        if cur and used + len(r) + 2 > nsize:
            leaves.append(cur)
            cur, used = [], 16
        cur.append(r)
        used += len(r) + 2
    leaves.append(cur)
    out = bytearray((len(leaves) + 1) * nsize)
    struct.pack_into(">IIbBH", out, 0, 0, 0, 1, 0, 3)
    struct.pack_into(">HIIIIHHII", out, 14, 1, 1, len(records), 1, len(leaves), nsize, 40, len(leaves) + 1, 0)
    for i, recs in enumerate(leaves):
        n = i + 1
        base = n * nsize
        struct.pack_into(">IIbBH", out, base, n + 1 if n < len(leaves) else 0, n - 1 if n > 1 else 0, -1, 1, len(recs))
        pos = 14
        offs = []
        for r in recs:
            offs.append(pos)
            out[base + pos:base + pos + len(r)] = r
            pos += len(r)
        offs.append(pos)
        for j, o in enumerate(offs):
            struct.pack_into(">H", out, base + nsize - 2 * (j + 1), o)
    return bytes(out)


def _split(data, bs, pieces):
    """Découpe en `pieces` morceaux alignés sur des blocs (le dernier garde le reste)."""
    blocks = max(1, (len(data) + bs - 1) // bs)
    per = max(1, blocks // pieces)
    out, b = [], 0
    while b < blocks:
        n = per if len(out) < pieces - 1 else blocks - b
        out.append((b, min(n, blocks - b)))
        b += n
    return out


# ───────────────────────────── HFS classique ─────────────────────────────

def hfs_key(par, name):
    nb = name.encode("mac_roman")
    k = b"\0" + struct.pack(">IB", par, len(nb)) + nb
    return _pad(bytes([len(k)]) + k)


def hfs_ext(exts):
    exts = (list(exts) + [(0, 0)] * 3)[:3]
    return b"".join(struct.pack(">HH", s, c) for s, c in exts)


def hfs_mdb(nfiles, nblocks, bs, alblst):
    m = bytearray(162)
    struct.pack_into(">HIIHH", m, 0, 0x4244, T1 + MAC, T1 + MAC, 0, nfiles)
    struct.pack_into(">H", m, 18, nblocks)
    struct.pack_into(">I", m, 20, bs)
    struct.pack_into(">H", m, 28, alblst)
    return m


def build_hfs(files, dirs=(), alblst=4, bs=1024, embed=None):
    """files : {name, parent, data, rsrc, mtime, ftype, creator, pieces} ; dirs : (id, parent, name).
    Disposition : bloc 0 = arbre des extensions, blocs 1-7 = catalogue, données dès le bloc 8."""
    recs = [hfs_key(1, "Disque") + struct.pack(">BBHHIIII", 1, 0, 0, 0, 2, 0, 0, 0).ljust(70, b"\0"),
            hfs_key(2, "") + b"\x03\0" + b"\0" * 12]                      # dossier racine + fil (ignoré)
    for did, par, name in dirs:
        recs.append(hfs_key(par, name) + struct.pack(">BBHHIII", 1, 0, 0, 0, did, T1 + MAC, T1 + MAC).ljust(70, b"\0"))
    data_blocks, over = {}, []
    nxt = 8
    nfid = 16
    for f in files:
        nfid += 1
        ents = {}
        for fork, key in ((0, "data"), (0xFF, "rsrc")):
            d = f.get(key, b"")
            ex = []
            for b0, cnt in (_split(d, bs, f.get("pieces", 1)) if d else []):
                ex.append((nxt, cnt))
                data_blocks[nxt] = d[b0 * bs:(b0 + cnt) * bs]
                nxt += cnt + 1                                         # un bloc libre entre deux morceaux
            ents[fork] = ex
            for k in range(3, len(ex), 3):                            # reste : arbre de débordement
                sb = sum(c for _s, c in ex[:k])
                over.append(_pad(bytes([7, fork]) + struct.pack(">IH", nfid, sb)) + hfs_ext(ex[k:k + 3]))
        r = bytearray(102)
        r[0] = 2
        r[4:8], r[8:12] = f.get("ftype", "TEXT").encode(), f.get("creator", "ttxt").encode()
        struct.pack_into(">I", r, 20, nfid)
        struct.pack_into(">I", r, 26, len(f.get("data", b"")))
        struct.pack_into(">I", r, 36, len(f.get("rsrc", b"")))
        struct.pack_into(">II", r, 44, f.get("mtime", T1) + MAC, f.get("mtime", T1) + MAC)
        r[74:86], r[86:98] = hfs_ext(ents[0][:3]), hfs_ext(ents[0xFF][:3])
        recs.append(hfs_key(f.get("parent", 2), f["name"]) + bytes(r))
    cat, xt = _btree(recs, 512), _btree(over, 512)
    assert len(cat) <= 7 * bs and len(xt) <= bs
    nblocks = nxt + 4
    img = bytearray(alblst * 512 + nblocks * bs + 1024)
    img[alblst * 512:alblst * 512 + len(xt)] = xt
    img[alblst * 512 + bs:alblst * 512 + bs + len(cat)] = cat
    for b, d in data_blocks.items():
        img[alblst * 512 + b * bs:alblst * 512 + b * bs + len(d)] = d
    m = hfs_mdb(len(files), nblocks, bs, alblst)
    m[36] = 6
    m[37:43] = "Disque".encode("mac_roman")
    struct.pack_into(">I", m, 130, len(xt))
    m[134:146] = hfs_ext([(0, 1)])
    struct.pack_into(">I", m, 146, len(cat))
    m[150:162] = hfs_ext([(1, 7)])
    if embed:
        m[124:126] = b"H+"
        struct.pack_into(">HH", m, 126, *embed)
    img[1024:1024 + 162] = m
    return bytes(img)


def test_hfs_liste_et_extrait_avec_dossiers_dates_et_ressources():
    f1 = bytes(range(256)) * 9
    img = build_hfs(
        [{"name": "Lisez-moi", "parent": 2, "data": f1, "mtime": T1},
         {"name": "Café.txt", "parent": 20, "data": b"bonjour" * 300, "rsrc": b"RSRC" * 100, "mtime": T2},
         {"name": "a/b", "parent": 20, "data": b"x" * 10}],
        dirs=[(20, 2, "Documents")])
    r = Mem(img)
    assert pt.probe_fs(r, 0)[0] == "HFS" and pt.probe_fs(r, 0)[2] == "Disque"
    v = fs_undelete.open_volume(r, 0)
    assert v.kind == "HFS"
    got = {e["path"]: e for e in v.walk()}
    assert set(got) == {"Lisez-moi", "Documents/Café.txt", "Documents/Café.txt.rsrc", "Documents/a_b"}
    e = got["Lisez-moi"]
    assert e["mtime"] == T1 and e["status"] == "intact" and not e["deleted"]
    assert b"".join(r.read(o, n) for o, n in e["runs"]) == f1
    e = got["Documents/Café.txt.rsrc"]
    assert b"".join(r.read(o, n) for o, n in e["runs"]) == b"RSRC" * 100


def test_hfs_fichier_fragmente_avec_extensions_de_debordement():
    data = os.urandom(1024 * 8 + 300)
    img = build_hfs([{"name": "gros", "parent": 2, "data": data, "pieces": 6}])
    r = Mem(img)
    e = fs_undelete.open_volume(r, 0).walk()[0]
    assert len(e["runs"]) == 6 and e["status"] == "intact"
    assert b"".join(r.read(o, n) for o, n in e["runs"]) == data


def test_hfs_catalogue_sur_plusieurs_feuilles():
    files = [{"name": "f%03d" % i, "parent": 2, "data": b"%d" % i * 5} for i in range(40)]
    v = fs_undelete.open_volume(Mem(build_hfs(files)), 0)
    assert len(v.walk()) == 40


def test_hfs_abime_ne_leve_pas():
    img = bytearray(build_hfs([{"name": "a", "parent": 2, "data": b"z" * 3000}]))
    img[1024 + 20:1024 + 24] = struct.pack(">I", 100)              # taille de bloc invalide
    why = []
    assert fs_undelete.open_volume(Mem(bytes(img)), 0, why=why) is None and why
    img = bytearray(build_hfs([{"name": "a", "parent": 2, "data": b"z" * 3000}]))
    img[2048 + 1024:2048 + 1024 + 512] = b"\xff" * 512              # nœud d'en-tête du catalogue détruit
    why = []
    assert fs_undelete.open_volume(Mem(bytes(img)), 0, why=why) is None and why
    # image tronquée : pas d'exception, fichiers hors du support écartés plus tard par recover
    full = build_hfs([{"name": "a", "parent": 2, "data": b"z" * 3000}])
    v = fs_undelete.open_volume(Mem(full[:2048 + 9 * 1024]), 0)
    assert v is not None
    assert isinstance(v.walk(), list)


# ───────────────────────────── MFS ─────────────────────────────

def build_mfs(files):
    """Disquette MFS de 400 Ko : MDB secteur 2, répertoire secteurs 4-15, blocs de 1024 octets dès le secteur 16."""
    bs, first, nblocks = 1024, 16, 392
    img = bytearray(800 * 512)
    amap = bytearray((nblocks * 12 + 7) // 8)

    def setmap(k, v):
        i = (k - 2) * 3
        o = i // 2
        if i % 2 == 0:
            amap[o], amap[o + 1] = (v >> 4) & 0xFF, (amap[o + 1] & 0x0F) | ((v & 0x0F) << 4)
        else:
            amap[o], amap[o + 1] = (amap[o] & 0xF0) | ((v >> 8) & 0x0F), v & 0xFF

    nxt, entries = 2, []
    for f in files:
        d = f["data"]
        n = max(1, (len(d) + bs - 1) // bs)
        blocks = list(range(nxt, nxt + n)) if not f.get("scatter") else [nxt + 2 * i for i in range(n)]
        nxt = blocks[-1] + 1 + (1 if f.get("scatter") else 0)
        for i, b in enumerate(blocks):
            img[first * 512 + (b - 2) * bs:first * 512 + (b - 2) * bs + bs] = d[i * bs:(i + 1) * bs].ljust(bs, b"\0")
            if not f.get("deleted"):
                setmap(b, blocks[i + 1] if i + 1 < n else 1)
        e = bytearray(53)
        e[0] = 0 if f.get("deleted") else 0x80
        e[4:8], e[8:12] = b"TEXT", b"MACS"
        struct.pack_into(">HIIHII", e, 24, blocks[0], len(d), n * bs, 0, 0, 0)
        struct.pack_into(">II", e, 44, f.get("mtime", T1) + MAC, f.get("mtime", T1) + MAC)
        nb = f["name"].encode("mac_roman")
        e[52] = len(nb)
        entries.append(_pad(bytes(e) + nb))
    sec, pos = 4, 0
    for e in entries:
        if pos + len(e) > 512:
            sec, pos = sec + 1, 0
        img[sec * 512 + pos:sec * 512 + pos + len(e)] = e
        pos += len(e)
    m = bytearray(64)
    struct.pack_into(">HIIHHHHHI", m, 0, 0xD2D7, T1 + MAC, T1 + MAC, 0, len(files), 4, 12, nblocks, bs)
    struct.pack_into(">H", m, 28, first)
    m[36] = 4
    m[37:41] = b"Disq"
    img[1024:1088] = m
    img[1088:1088 + len(amap)] = amap
    return bytes(img)


def test_mfs_liste_chaine_dallocation_et_supprime():
    a = os.urandom(1024 * 3 + 17)
    img = build_mfs([{"name": "Premier", "data": a, "scatter": True, "mtime": T2},
                     {"name": "Deuxième", "data": b"hello" * 50},
                     {"name": "Perdu", "data": b"supprime" * 100, "deleted": True}])
    r = Mem(img)
    assert pt.probe_fs(r, 0)[0] == "MFS" and pt.probe_fs(r, 0)[2] == "Disq"
    v = fs_undelete.open_volume(r, 0)
    assert v.kind == "MFS"
    got = {e["path"]: e for e in v.walk()}
    assert set(got) == {"Premier", "Deuxième", "Perdu"}
    assert b"".join(r.read(o, n) for o, n in got["Premier"]["runs"]) == a and got["Premier"]["mtime"] == T2
    assert len(got["Premier"]["runs"]) == 4                         # blocs non contigus
    assert b"".join(r.read(o, n) for o, n in got["Deuxième"]["runs"]) == b"hello" * 50
    assert got["Perdu"]["deleted"] and got["Perdu"]["status"] == "probable"
    assert b"".join(r.read(o, n) for o, n in got["Perdu"]["runs"]) == b"supprime" * 100


def test_mfs_chaine_en_boucle_ne_boucle_pas():
    img = bytearray(build_mfs([{"name": "x", "data": b"a" * 5000}]))
    # le bloc 2 (premier) renvoie vers lui-même : entrée 0 de la table = 0x002
    img[1088] = 0x00
    img[1089] = (img[1089] & 0x0F) | 0x20
    img[1090] = (img[1090] & 0xF0)
    v = fs_undelete.open_volume(Mem(bytes(img)), 0)
    e = v.walk()[0]
    assert e["status"] == "partiel"


# ───────────────────────────── HFS+ ─────────────────────────────

def hp_key(par, name):
    u = name.encode("utf-16-be")
    return struct.pack(">HIH", 6 + len(u), par, len(name)) + u


def hp_fork(size, exts):
    exts = (list(exts) + [(0, 0)] * 8)[:8]
    return struct.pack(">QII", size, 0, sum(c for _s, c in exts)) + b"".join(struct.pack(">II", s, c) for s, c in exts)


def build_hfsplus(files, dirs=(), bs=4096, nsize=1024, hardlink=None):
    """files : {name, parent, data, rsrc, mtime, pieces, ftype, creator} ; dirs : (id, parent, name).
    Disposition : bloc 0 = en-tête, 1 = extensions, 2-9 = catalogue, données dès le bloc 10."""
    recs = [hp_key(1, "Disque") + struct.pack(">HHII", 1, 0, 0, 2).ljust(88, b"\0")]
    for did, par, name in dirs:
        recs.append(hp_key(par, name) + struct.pack(">HHIIIII", 1, 0, 0, did, T1 + MAC, T1 + MAC, 0).ljust(88, b"\0"))
    data_blocks, over, nxt, fid = {}, [], 10, 30
    for f in files:
        fid += 1
        forks = {}
        for fork, key in ((0, "data"), (0xFF, "rsrc")):
            d = f.get(key, b"")
            ex = []
            for b0, cnt in (_split(d, bs, f.get("pieces", 1)) if d else []):
                ex.append((nxt, cnt))
                data_blocks[nxt] = d[b0 * bs:(b0 + cnt) * bs]
                nxt += cnt + 1
            forks[fork] = (len(d), ex)
            for k in range(8, len(ex), 8):
                sb = sum(c for _s, c in ex[:k])
                over.append(struct.pack(">HBBII", 10, fork, 0, fid, sb)
                            + b"".join(struct.pack(">II", s, c) for s, c in (ex[k:k + 8] + [(0, 0)] * 8)[:8]))
        r = bytearray(248)
        struct.pack_into(">HHII", r, 0, 2, 0, 0, f.get("fid", fid))
        struct.pack_into(">II", r, 12, f.get("mtime", T1) + MAC, f.get("mtime", T1) + MAC)
        struct.pack_into(">I", r, 44, f.get("special", 0))
        r[48:52], r[52:56] = f.get("ftype", "TEXT").encode(), f.get("creator", "ttxt").encode()
        r[88:168] = hp_fork(*forks[0])
        r[168:248] = hp_fork(*forks[0xFF])
        recs.append(hp_key(f.get("parent", 2), f["name"]) + bytes(r))
    cat, xt = _btree(recs, nsize), _btree(over, nsize)
    assert len(cat) <= 8 * bs and len(xt) <= bs
    nblocks = nxt + 2
    img = bytearray(nblocks * bs)
    img[bs:bs + len(xt)] = xt
    img[2 * bs:2 * bs + len(cat)] = cat
    for b, d in data_blocks.items():
        img[b * bs:b * bs + len(d)] = d
    v = bytearray(512)
    v[0:2] = b"H+"
    struct.pack_into(">HI", v, 2, 4, 0)
    struct.pack_into(">II", v, 40, bs, nblocks)
    v[192:272] = hp_fork(len(xt), [(1, 1)])
    v[272:352] = hp_fork(len(cat), [(2, 8)])
    img[1024:1536] = v
    return bytes(img)


def test_hfsplus_noms_nfd_resource_et_debordement():
    big = os.urandom(4096 * 12 + 5)
    img = build_hfsplus(
        [{"name": "Élan.txt", "parent": 20, "data": b"salut" * 1000, "mtime": T2},
         {"name": "gros.bin", "parent": 2, "data": big, "pieces": 10},
         {"name": "app", "parent": 2, "data": b"", "rsrc": b"R" * 5000}],
        dirs=[(20, 2, "Docs")])
    r = Mem(img)
    assert pt.probe_fs(r, 0)[0] == "HFS+"
    v = fs_undelete.open_volume(r, 0)
    assert v.kind == "HFS+"
    got = {e["path"]: e for e in v.walk()}
    assert set(got) == {"Docs/Élan.txt", "gros.bin", "app.rsrc"}
    assert got["Docs/Élan.txt"]["mtime"] == T2
    e = got["gros.bin"]
    assert len(e["runs"]) == 10 and e["status"] == "intact"        # 8 extensions + 2 en débordement
    assert b"".join(r.read(o, n) for o, n in e["runs"]) == big
    assert b"".join(r.read(o, n) for o, n in got["app.rsrc"]["runs"]) == b"R" * 5000


def test_hfsplus_lien_physique_resolu_par_inode():
    # les iNode vivent dans le dossier privé (ID 40)
    img = build_hfsplus(
        [{"name": "iNode77", "parent": 40, "data": b"contenu partage" * 100, "fid": 77},
         {"name": "lien.txt", "parent": 2, "data": b"", "ftype": "hlnk", "creator": "hfs+", "special": 77}],
        dirs=[(40, 2, "\0\0\0\0HFS+ Private Data")])
    r = Mem(img)
    got = {e["path"]: e for e in fs_undelete.open_volume(r, 0).walk()}
    assert list(got) == ["lien.txt"]
    assert b"".join(r.read(o, n) for o, n in got["lien.txt"]["runs"]) == b"contenu partage" * 100


def test_hfsplus_dans_un_conteneur_hfs():
    inner = build_hfsplus([{"name": "dans_wrapper.txt", "parent": 2, "data": b"wrapped" * 400}])
    bs = 4096
    # volume HFS « wrapper » : le HFS+ occupe les blocs 3.. (blocs de 4096, alBlSt = 4)
    nb = 3 + len(inner) // bs + 2
    outer = bytearray(4 * 512 + nb * bs + 1024)
    outer[4 * 512 + 3 * bs:4 * 512 + 3 * bs + len(inner)] = inner
    m = hfs_mdb(2, nb, bs, 4)
    m[124:126] = b"H+"
    struct.pack_into(">HH", m, 126, 3, len(inner) // bs)
    outer[1024:1186] = m
    r = Mem(bytes(outer))
    assert pt.probe_fs(r, 0)[0] == "HFS+"
    v = fs_undelete.open_volume(r, 0)
    assert v.kind == "HFS+"
    e = v.walk()[0]
    assert e["path"] == "dans_wrapper.txt" and b"".join(r.read(o, n) for o, n in e["runs"]) == b"wrapped" * 400


def test_hfsplus_abime():
    img = bytearray(build_hfsplus([{"name": "a", "parent": 2, "data": b"q" * 100}]))
    img[1024 + 40:1024 + 44] = struct.pack(">I", 1000)             # taille de bloc non puissance de 2
    why = []
    assert fs_undelete.open_volume(Mem(bytes(img)), 0, why=why) is None and why
    img = bytearray(build_hfsplus([{"name": "a", "parent": 2, "data": b"q" * 100}]))
    img[2 * 4096 + 8] = 0x05                                        # nœud d'en-tête invalide
    why = []
    assert fs_undelete.open_volume(Mem(bytes(img)), 0, why=why) is None and why


# ───────────────────────────── APM ─────────────────────────────

def build_apm(parts, bs=512, blocks=None):
    """parts : (nom, type, premier bloc, nombre de blocs). Retourne le bloc 0 + les entrées PM."""
    out = bytearray(bs * (1 + len(parts)))
    out[0:2] = b"ER"
    struct.pack_into(">HI", out, 2, bs, blocks or 0)
    for i, (name, typ, st, n) in enumerate(parts):
        o = bs * (1 + i)
        out[o:o + 2] = b"PM"
        struct.pack_into(">III", out, o + 4, len(parts), st, n)
        out[o + 16:o + 16 + len(name)] = name.encode()
        out[o + 48:o + 48 + len(typ)] = typ.encode()
        struct.pack_into(">II", out, o + 80, 0, n)
        struct.pack_into(">I", out, o + 88, 0x3)
    return bytes(out)


def _ipod_disk(files, dirs):
    """Disque iPod à l'ancienne : APM (table, micrologiciel, HFS+)."""
    vol = build_hfsplus(files, dirs)
    nblk = len(vol) // 512
    total = 64 + nblk + 8
    disk = bytearray(total * 512)
    disk[0:512 * 4] = build_apm([("Apple", "Apple_partition_map", 1, 63), ("Firmware", "Apple_MDFW", 64, 0),
                                 ("iPod", "Apple_HFS", 64, nblk)], blocks=total)[0:512 * 4]
    disk[64 * 512:64 * 512 + len(vol)] = vol
    return bytes(disk)


def test_apm_analyse_partitions_et_systeme_de_fichiers(tmp_path):
    vol = build_hfs([{"name": "a.txt", "parent": 2, "data": b"abc" * 100}])
    nblk = len(vol) // 512 + 1
    disk = bytearray((100 + nblk) * 512)
    disk[:512 * 5] = build_apm([("Apple", "Apple_partition_map", 1, 63), ("Macintosh Driver", "Apple_Driver43", 64, 16),
                                ("libre", "Apple_Free", 80, 20), ("Macintosh HD", "Apple_HFS", 100, nblk)],
                               blocks=len(disk) // 512)
    disk[100 * 512:100 * 512 + len(vol)] = vol
    p = tmp_path / "apm.img"
    p.write_bytes(bytes(disk))
    with pt.FileReader(str(p)) as r:
        a = pt.analyze(r)
        assert a["scheme"] == "APM" and a["ok"], a["problems"]
        assert [(x["index"], x["type_code"], x["fs"], x.get("system", False)) for x in a["partitions"]] == [
            (1, "Apple_partition_map", "", True), (2, "Apple_Driver43", "", True), (4, "Apple_HFS", "HFS", False)]
        hd = a["partitions"][-1]
        assert hd["start"] == 100 * 512 and hd["name"] == "Macintosh HD" and hd["label"] == "Disque"
        assert hd["type"] == "Apple HFS / HFS+"
        assert recuperation.apple_native(str(p)) is True
        # récupération de bout en bout depuis cette table
        out = tmp_path / "sortie"
        vols = [(x["start"], "partition%d" % x["index"]) for x in a["partitions"] if not x.get("system")]
        rec = fs_undelete.recover(r, vols, str(out))
    assert len(rec) == 1 and rec[0]["fs"] == "HFS"
    assert open(rec[0]["dest"], "rb").read() == b"abc" * 100
    assert int(os.path.getmtime(rec[0]["dest"])) == T1


def test_apm_non_apple_et_table_tronquee(tmp_path):
    fat, _ = synth.fat16_volume([{"name": "A", "ext": "TXT", "data": b"x" * 100}])
    p = tmp_path / "fat.img"
    p.write_bytes(fat)
    assert recuperation.apple_native(str(p)) is False
    with pt.FileReader(str(p)) as r:
        assert pt.read_apm(r) is None
    # entrée sans signature « PM » au milieu : signalée, lecture arrêtée
    t = bytearray(build_apm([("a", "Apple_HFS", 10, 10), ("b", "Apple_HFS", 30, 10), ("c", "Apple_HFS", 50, 10)]))
    t[512 * 2:512 * 2 + 2] = b"\0\0"
    a = pt.read_apm(Mem(bytes(t).ljust(512 * 80, b"\0")))
    assert [e["index"] for e in a["entries"]] == [1] and a["problems"]
    # nombre d'entrées aberrant : borné
    t = bytearray(build_apm([("a", "Apple_HFS", 10, 10)]))
    struct.pack_into(">I", t, 512 + 4, 4000000000)
    a = pt.read_apm(Mem(bytes(t).ljust(512 * 200, b"\0")))
    assert a["problems"] and len(a["entries"]) <= pt.APM_MAX_ENTRIES
    # disque de 2048 octets par bloc (CD)
    a = pt.read_apm(Mem(build_apm([("cd", "Apple_HFS", 4, 4)], bs=2048).ljust(2048 * 6, b"\0")))
    assert a["block_size"] == 2048 and a["entries"][0]["start"] == 4 * 2048


def test_probe_fs_hfs_mfs_sans_table():
    r = Mem(build_mfs([{"name": "x", "data": b"1"}]))
    a = pt.analyze(r)
    assert a["scheme"] == "volume" and a["partitions"][0]["fs"] == "MFS", a
    a = pt.analyze(Mem(build_hfs([{"name": "x", "parent": 2, "data": b"1"}])))
    assert a["scheme"] == "volume" and a["partitions"][0]["fs"] == "HFS"


# ───────────────────────────── iPod ─────────────────────────────

def _mhod(typ, text, enc=2):
    raw = text.encode("utf-8" if enc == 2 else "utf-16-le")
    return b"mhod" + struct.pack("<III", 24, 40 + len(raw), typ) + b"\0" * 8 + struct.pack("<IIII", 1, len(raw), enc, 0) + raw


def _mhit(loc, title, artist, album, track, year, enc=2):
    mhods = (_mhod(2, loc, 1) + _mhod(1, title, enc) + _mhod(4, artist, enc) + _mhod(3, album, enc))
    h = bytearray(0x40)
    h[0:4] = b"mhit"
    struct.pack_into("<III", h, 4, 0x40, 0x40 + len(mhods), 4)
    struct.pack_into("<I", h, 0x2C, track)
    struct.pack_into("<I", h, 0x34, year)
    return bytes(h) + mhods


def make_itunesdb(tracks):
    body = b"".join(tracks)
    mhlt = b"mhlt" + struct.pack("<II", 12, len(tracks)) + body
    mhsd = b"mhsd" + struct.pack("<III", 16, 16 + len(mhlt), 1) + mhlt
    return b"mhbd" + struct.pack("<II", 32, 32 + len(mhsd)) + b"\0" * 20 + mhsd


def make_mp3(title, artist, album="", track=""):
    def frame(fid, txt):
        d = b"\x03" + txt.encode("utf-8")
        return fid + struct.pack(">I", len(d)) + b"\0\0" + d
    body = frame(b"TIT2", title) + frame(b"TPE1", artist) + (frame(b"TALB", album) if album else b"") + (
        frame(b"TRCK", track) if track else b"")
    sz = len(body)
    ss = bytes([(sz >> 21) & 0x7F, (sz >> 14) & 0x7F, (sz >> 7) & 0x7F, sz & 0x7F])
    return b"ID3\x03\0\0" + ss + body + b"\xff\xfb\x90\x00" * 200


def make_m4a(title, artist, album):
    def atom(n, b):
        return struct.pack(">I4s", 8 + len(b), n) + b

    def item(n, t):
        return atom(n, atom(b"data", struct.pack(">II", 1, 0) + t.encode()))
    ilst = atom(b"ilst", item(b"\xa9nam", title) + item(b"\xa9ART", artist) + item(b"\xa9alb", album)
                + atom(b"trkn", atom(b"data", struct.pack(">II", 0, 0) + struct.pack(">HHHH", 0, 7, 12, 0))))
    moov = atom(b"moov", atom(b"udta", atom(b"meta", b"\0" * 4 + ilst)))
    return atom(b"ftyp", b"M4A \0\0\0\0M4A mp42") + atom(b"mdat", b"\0" * 500) + moov


def test_lecture_des_balises_id3_mp4_et_id3v1():
    m = make_mp3("Titre é", "Artiste", "Album", "3/12")
    assert fs_apple.read_tags(Mem(m).read, len(m)) == {"title": "Titre é", "artist": "Artiste", "album": "Album",
                                                       "track": "3/12"}
    a = make_m4a("Chanson", "Groupe", "Disque")
    t = fs_apple.read_tags(Mem(a).read, len(a))
    assert (t["title"], t["artist"], t["album"], t["track"]) == ("Chanson", "Groupe", "Disque", "7")
    v1 = bytearray(b"\xff\xfb" * 300 + b"TAG" + b"\0" * 125)
    tail = len(v1) - 128
    v1[tail + 3:tail + 3 + 5] = b"Vieux"
    v1[tail + 33:tail + 33 + 4] = b"Moby"
    assert fs_apple.read_tags(Mem(bytes(v1)).read, len(v1))["title"] == "Vieux"
    assert fs_apple.read_tags(Mem(b"\0" * 1000).read, 1000) == {}
    assert fs_apple.read_tags(Mem(b"ID3\x03\0\0\x7f\x7f\x7f\x7f" + b"\1" * 50).read, 60) == {}   # tag aberrant : pas d'exception


def test_itunesdb_et_nom_de_fichier_ipod():
    db = make_itunesdb([_mhit(":iPod_Control:Music:F07:ABCD.mp3", "Mon Titre", "Mon Artiste", "Mon Album", 4, 1999),
                        _mhit(":iPod_Control:Music:F12:WXYZ.m4a", "Zéro", "Ça/Va", "", 0, 0, enc=0)])
    t = fs_apple.parse_itunesdb(db)
    assert t["f07/abcd.mp3"]["title"] == "Mon Titre" and t["f07/abcd.mp3"]["track"] == 4
    assert t["f12/wxyz.m4a"]["title"] == "Zéro" and t["f12/wxyz.m4a"]["artist"] == "Ça/Va"
    assert fs_apple.ipod_path(t["f07/abcd.mp3"], "ABCD.mp3") == "Musique iPod/Mon Artiste/Mon Album/04 - Mon Titre.mp3"
    assert fs_apple.ipod_path(t["f12/wxyz.m4a"], "WXYZ.m4a") == "Musique iPod/Ça_Va/Sans album/Zéro.m4a"
    assert fs_apple.ipod_path({}, "x.mp3") is None
    # base tronquée ou absurde : jamais d'exception
    for cut in range(0, len(db), 37):
        assert isinstance(fs_apple.parse_itunesdb(db[:cut]), dict)
    assert fs_apple.parse_itunesdb(b"mhbd" + b"\xff" * 100) == {}


def test_ipod_hfsplus_apm_titres_via_itunesdb_puis_balises(tmp_path):
    db = make_itunesdb([_mhit(":iPod_Control:Music:F07:ABCD.mp3", "Mon Titre", "Mon Artiste", "Mon Album", 4, 1999)])
    mp3_known = make_mp3("autre titre", "autre artiste") + b"A" * 50
    mp3_tagged = make_mp3("Sous ID3", "Groupe ID3", "Disque ID3", "2")
    img = _ipod_disk(
        [{"name": "iTunesDB", "parent": 22, "data": db},
         {"name": "ABCD.mp3", "parent": 21, "data": mp3_known},
         {"name": "EFGH.mp3", "parent": 21, "data": mp3_tagged},
         {"name": "QRST.mp3", "parent": 23, "data": b"\xff\xfb" * 3000},
         {"name": "Contacts.vcf", "parent": 2, "data": b"BEGIN:VCARD"}],
        dirs=[(19, 2, "iPod_Control"), (20, 19, "Music"), (21, 20, "F07"), (22, 19, "iTunes"), (23, 20, "F49")])
    p = tmp_path / "ipod.img"
    p.write_bytes(img)
    with pt.FileReader(str(p)) as r:
        a = pt.analyze(r)
        assert a["scheme"] == "APM" and a["partitions"][-1]["fs"] == "HFS+"
        msgs = []
        rec = fs_undelete.recover(r, [(a["partitions"][-1]["start"], "partition3")], str(tmp_path / "out"),
                                  log=msgs.append)
    rel = {os.path.relpath(x["dest"], str(tmp_path / "out")).replace(os.sep, "/").split("/", 1)[1]: x for x in rec}
    assert "Musique iPod/Mon Artiste/Mon Album/04 - Mon Titre.mp3" in rel                 # via iTunesDB
    assert "Musique iPod/Groupe ID3/Disque ID3/02 - Sous ID3.mp3" in rel                  # via ID3 (absent de la base)
    assert "iPod_Control/Music/F49/QRST.mp3" in rel                                        # sans titre : nom d'origine
    assert "Contacts.vcf" in rel and "iPod_Control/iTunes/iTunesDB" in rel
    x = rel["Musique iPod/Mon Artiste/Mon Album/04 - Mon Titre.mp3"]
    assert x["path"] == "iPod_Control/Music/F07/ABCD.mp3" and "iTunesDB" in x["note"]
    assert open(x["dest"], "rb").read() == mp3_known
    assert any("iPod : 1 titre(s) retrouvé(s) via iTunesDB, 1 via les balises" in m for m in msgs)
    assert recuperation.apple_native(str(p))


def test_retitle_ipod_sans_base_ni_entrees_ipod_ne_change_rien():
    data = make_mp3("T", "A")
    ents = [{"path": "Docs/x.mp3", "size": len(data), "runs": [(0, len(data))]}]
    assert fs_apple.retitle_ipod(Mem(data), ents) == ents
    ents = [{"path": "iPod_Control/Music/F00/AAAA.mp3", "size": len(data), "runs": [(0, len(data))]}]
    out = fs_apple.retitle_ipod(Mem(data), ents)                      # FAT32 comme HFS+ : même chemin de code
    assert out[0]["dest_path"] == "Musique iPod/A/Sans album/T.mp3" and "path" in out[0] and "dest_path" not in ents[0]


def test_robustesse_images_aleatoires_et_mutees():
    import random
    rng = random.Random(7)
    imgs = [build_hfs([{"name": "a", "parent": 2, "data": b"z" * 2000, "pieces": 2}], dirs=[(20, 2, "D")]),
            build_hfsplus([{"name": "a", "parent": 20, "data": b"z" * 9000, "pieces": 2}], dirs=[(20, 2, "D")]),
            build_mfs([{"name": "a", "data": b"z" * 3000}])]
    for base in imgs:
        for _ in range(60):
            b = bytearray(base)
            for _k in range(rng.randint(1, 30)):
                b[rng.randrange(len(b))] = rng.randrange(256)
            if rng.random() < 0.3:
                b = b[:rng.randrange(1024, len(b))]
            why = []
            v = fs_undelete.open_volume(Mem(bytes(b)), 0, why=why)
            if v is not None:
                res = v.walk()
                assert isinstance(res, list)
                for e in res:
                    assert e["size"] >= 0 and all(o >= 0 and n >= 0 for o, n in e["runs"])


# ───────────────────────────── fs_detect ─────────────────────────────

def test_fs_detect_reconnait_et_ouvre_les_volumes_apple():
    from turbo import fs_detect as fd
    hfs = build_hfs([{"name": "Lisez-moi", "parent": 20, "data": b"abc" * 500, "mtime": T2}], dirs=[(20, 2, "Docs")])
    plus = build_hfsplus([{"name": "a.txt", "parent": 2, "data": b"plus" * 100}])
    mfs = build_mfs([{"name": "Note", "data": b"mfs" * 10}])
    nb = 3 + len(plus) // 4096 + 2
    wrap = bytearray(4 * 512 + nb * 4096 + 1024)
    wrap[4 * 512 + 3 * 4096:4 * 512 + 3 * 4096 + len(plus)] = plus
    m = hfs_mdb(1, nb, 4096, 4)
    m[124:126] = b"H+"
    struct.pack_into(">HH", m, 126, 3, len(plus) // 4096)
    wrap[1024:1186] = m
    for img, cle in ((hfs, "hfs"), (plus, "hfsplus"), (mfs, "mfs"), (bytes(wrap), "hfsplus")):
        r = fd.detect(Mem(img))
        assert r["cle"] == cle and r["lecture_noms"], r
        v = fd.ouvrir_volume(r, Mem(img))
        assert v.lister("/")
        v.fermer()
    v = fd.ouvrir_volume(fd.detect(Mem(hfs)), Mem(hfs))
    assert v.lister("/") == [{"nom": "Docs", "dir": True, "taille": 0, "mtime": None}]
    assert v.lister("/Docs") == [{"nom": "Lisez-moi", "dir": False, "taille": 1500, "mtime": T2}]
    assert v.lire("/Docs/Lisez-moi") == b"abc" * 500 and v.lire("Docs/Lisez-moi", 3, 4) == b"abca"
    for bad, exc in (("/Docs/x", FileNotFoundError), ("/Docs", IsADirectoryError)):
        try:
            v.lire(bad)
            raise AssertionError(bad)
        except exc:
            pass
    try:
        fd.ouvrir_volume({"cle": "hfs"}, Mem(b"\0" * 4096))
        raise AssertionError("volume vide accepté")
    except fd.LectureImpossible:
        pass
