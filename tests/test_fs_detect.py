"""Reconnaissance des systèmes de fichiers (turbo.fs_detect) et lecteurs ISO 9660 / UDF (turbo.fs_optique).
Données synthétiques (structures minimales conformes aux spécifications) ; mkfs.minix réel si présent."""
import calendar
import os
import shutil
import struct
import subprocess

import pytest

from turbo import fs_detect as fd, fs_optique as fo
from turbo.fs_detect import LectureImpossible


class Mem:
    """Lecteur en mémoire (même interface que FileReader)."""
    def __init__(self, data):
        self.data, self.size = bytes(data), len(data)

    def read(self, off, n):
        return self.data[off:off + n]


def put(b, off, data):
    b[off:off + len(data)] = data
    return b


def detecte(b, **kw):
    return fd.detect(Mem(b), **kw)


# ── signatures simples ───────────────────────────────────────────────────────────────────────────

def ntfs():
    b = bytearray(1 << 20)
    put(b, 3, b"NTFS    ")
    struct.pack_into("<H", b, 11, 512)
    struct.pack_into("<Q", b, 0x28, 2047)
    return b


def refs():
    b = bytearray(1 << 20)
    put(b, 3, b"ReFS\0\0\0\0")
    put(b, 16, b"FSRS")
    struct.pack_into("<Q", b, 0x18, 4096)
    struct.pack_into("<I", b, 0x20, 512)
    struct.pack_into("<I", b, 0x24, 8)
    b[0x28], b[0x29] = 3, 4
    return b


def ext(incompat=0, compat=0):
    b = bytearray(1 << 20)
    sb = 1024
    struct.pack_into("<I", b, sb + 4, 1000)
    struct.pack_into("<I", b, sb + 24, 2)                    # blocs de 4 Ko
    put(b, sb + 56, b"\x53\xef")
    struct.pack_into("<I", b, sb + 92, compat)
    struct.pack_into("<I", b, sb + 96, incompat)
    put(b, sb + 120, b"DONNEES")
    return b


def zfs_label(nom=b"tank", guid=1234567890123):
    lab = bytearray(262144)
    nv = bytearray(b"\x01\x01\0\0" + struct.pack(">II", 0, 1))

    def pair(name, typ, val):
        n = name.encode()
        body = struct.pack(">III", 0, 0, len(n)) + n + b"\0" * (-len(n) % 4) + struct.pack(">II", typ, 1)
        body += val
        return struct.pack(">I", len(body) + 4)[:0] + body

    def enc(name, typ, val):
        n = name.encode()
        rest = struct.pack(">I", 0) + struct.pack(">I", len(n)) + n + b"\0" * (-len(n) % 4) + struct.pack(">II", typ, 1) + val
        return struct.pack(">I", len(rest) + 4) + rest

    s = nom + b"\0" * (-len(nom) % 4)
    nv += enc("name", 11, struct.pack(">I", len(nom)) + s)
    nv += enc("pool_guid", 10, struct.pack(">Q", guid))
    nv += struct.pack(">II", 0, 0)
    put(lab, 0x4000, nv)
    struct.pack_into("<Q", lab, 0x20000 + 1024, 0x00bab10c)
    return bytes(lab)


CAS = [
    ("ntfs", ntfs, "NTFS"),
    ("exfat", lambda: put(bytearray(1 << 20), 3, b"EXFAT   "), "exFAT"),
    ("bitlocker", lambda: put(bytearray(1 << 20), 3, b"-FVE-FS-"), "BitLocker"),
    ("luks", lambda: put(put(bytearray(1 << 20), 0, b"LUKS\xba\xbe"), 6, b"\x00\x02"), "LUKS 2"),
    ("xfs", lambda: put(put(bytearray(1 << 20), 0, b"XFSB"), 4, struct.pack(">I", 4096)), "XFS"),
    ("f2fs", lambda: put(bytearray(1 << 20), 1024, b"\x10\x20\xf5\xf2"), "F2FS"),
    ("btrfs", lambda: put(bytearray(1 << 20), 0x10040, b"_BHRfS_M"), "Btrfs"),
    ("apfs", lambda: put(bytearray(1 << 20), 32, b"NXSB"), "APFS"),
    ("hfsplus", lambda: put(bytearray(1 << 20), 1024, b"H+"), "HFS+"),
    ("swap", lambda: put(bytearray(1 << 20), 4086, b"SWAPSPACE2"), "swap"),
    ("jfs", lambda: put(bytearray(1 << 20), 0x8000, b"JFS1"), "JFS"),
    ("reiserfs", lambda: put(bytearray(1 << 20), 0x10034, b"ReIsEr2Fs"), "ReiserFS"),
    ("reiser4", lambda: put(bytearray(1 << 20), 0x10000, b"ReIsEr4"), "Reiser4"),
    ("bcachefs", lambda: put(bytearray(1 << 20), 0x1018, bytes.fromhex("c68573f666ce90a9d96a60cf803df7ef")), "bcachefs"),
    ("lvm2", lambda: put(put(bytearray(1 << 20), 512, b"LABELONE"), 512 + 24, b"LVM2 001"), "LVM2"),
    ("gpt", lambda: put(bytearray(1 << 20), 512, b"EFI PART"), "GPT"),
]


@pytest.mark.parametrize("cle,fab,mot", CAS, ids=[c[0] for c in CAS])
def test_signatures(cle, fab, mot):
    r = detecte(fab())
    assert r["cle"] == cle and mot in r["nom"]
    assert r["message"].startswith("Reconnu : ")
    assert "lecture avec noms : " in r["message"]


def test_ntfs_details_et_message():
    r = detecte(ntfs())
    assert r["details"]["taille"] == 2048 * 512 and r["lecture_noms"] is True
    assert r["message"] == "Reconnu : NTFS (Windows) — lecture avec noms : oui (récupération par signatures disponible)"


def test_refs_reconnu_sans_lecteur():
    r = detecte(refs())
    assert r["cle"] == "refs" and r["details"]["version"] == "3.4" and r["details"]["taille"] == 4096 * 512
    assert r["lecture_noms"] is False and "non (récupération par signatures disponible)" in r["message"]
    with pytest.raises(LectureImpossible):
        fd.ouvrir_volume(r, Mem(refs()))


def test_refs_exige_les_deux_signatures():
    b = refs()
    b[16:20] = b"XXXX"
    assert detecte(b)["cle"] != "refs"


def test_ext_variantes():
    assert detecte(ext())["cle"] == "ext2"
    assert detecte(ext(compat=4))["cle"] == "ext3"
    r = detecte(ext(incompat=0x40, compat=4))
    assert r["cle"] == "ext4" and r["details"]["etiquette"] == "DONNEES" and r["details"]["taille"] == 4096000


def test_fat32_et_fat16():
    b = bytearray(1 << 20)
    put(b, 0, b"\xeb\x58\x90MSWIN4.1")
    struct.pack_into("<H", b, 11, 512)
    b[13], b[16] = 8, 2
    put(b, 71, b"MA CLE     ")
    put(b, 82, b"FAT32   ")
    b[510:512] = b"\x55\xaa"
    r = detecte(b)
    assert r["cle"] == "fat32" and r["details"]["etiquette"] == "MA CLE" and r["lecture_noms"]
    b2 = bytearray(b)
    b2[82:90] = bytes(8)
    put(b2, 54, b"FAT16   ")
    assert detecte(b2)["cle"] == "fat16"


def test_zfs_labels_debut_et_fin():
    lab = zfs_label()
    b = bytearray(4 * 262144 + 1048576)
    put(b, 0, lab)
    r = detecte(b)
    assert r["cle"] == "zfs_member" and r["details"]["pool"] == "tank" and r["details"]["guid_pool"] == "1234567890123"
    assert r["lecture_noms"] is False and "conteneur" in r["message"]
    # labels de fin seulement (début de volume effacé)
    c = bytearray(len(b))
    t = len(c)
    put(c, (t & ~262143) - 524288, lab)
    put(c, (t & ~262143) - 262144, lab)
    r = detecte(c)
    assert r["cle"] == "zfs_member" and r["details"]["labels_valides"] == 2


def test_zfs_sans_uberbloc_refuse():
    lab = bytearray(zfs_label())
    lab[0x20000:0x20000 + 4096] = bytes(4096)
    assert detecte(bytes(lab))["cle"] != "zfs_member"


def test_nilfs2():
    b = bytearray(1 << 20)
    put(b, 1024 + 6, b"\x34\x34")
    struct.pack_into("<I", b, 1024 + 20, 2)
    struct.pack_into("<Q", b, 1024 + 32, 1 << 30)
    put(b, 1024 + 168, b"nilfs-vol")
    r = detecte(b)
    assert r["cle"] == "nilfs2" and r["details"]["etiquette"] == "nilfs-vol" and r["details"]["bloc"] == 4096
    assert r["lecture_noms"] is False


def test_mdraid_versions():
    sb = bytearray(256)
    put(sb, 0, b"\xfc\x4e\x2b\xa9")
    struct.pack_into("<I", sb, 4, 1)
    struct.pack_into("<i", sb, 72, 5)
    put(sb, 32, b"serveur:0")
    struct.pack_into("<I", sb, 92, 4)
    b = put(bytearray(1 << 20), 4096, sb)
    r = detecte(b)
    assert r["cle"] == "mdraid" and r["details"]["niveau"] == "RAID 5" and r["details"]["version"] == "1.2"
    assert r["details"]["nom"] == "serveur:0"
    taille = 1 << 20
    b = put(bytearray(taille), (taille - 8192) & ~4095, sb)
    assert detecte(b)["details"]["version"] == "1.0"
    sb90 = bytearray(256)
    put(sb90, 0, b"\xfc\x4e\x2b\xa9")
    struct.pack_into("<i", sb90, 28, 1)
    b = put(bytearray(taille), (taille & ~65535) - 65536, sb90)
    r = detecte(b)
    assert r["details"] == {"version": "0.90", "niveau": "RAID 1"}


def test_mbr_et_veracrypt_possible():
    b = bytearray(1 << 20)
    b[510:512] = b"\x55\xaa"
    put(b, 446, bytes([0x80, 0, 0, 0, 0x83, 0, 0, 0]) + struct.pack("<II", 2048, 100000))
    r = detecte(b)
    assert r["cle"] == "mbr" and r["details"]["partitions"] == 1
    alea = bytes((i * 167 + 13) % 256 for i in range(512)) + bytes(1 << 19)
    r = detecte(alea)
    assert r["cle"] == "veracrypt" and r["certitude"] == "possible" and r["message"].startswith("Possible : ")
    assert "chiffré" in r["message"]


def test_inconnu_et_sources_illisibles(tmp_path):
    r = detecte(bytes(1 << 20))
    assert r["cle"] is None and "non reconnu" in r["message"] and r["lecture_noms"] is False
    r = fd.detect(str(tmp_path / "absent.img"))
    assert r["cle"] is None and "impossible" in r["message"] and "non reconnu" not in r["message"]
    assert fd.detect(Mem(b"abc"))["cle"] is None

    class Casse:
        size = 1 << 20

        def read(self, off, n):
            raise OSError("secteur illisible")
    r = fd.detect(Casse())
    assert r["cle"] is None and r["erreur"] and "impossible" in r["message"]


def test_detect_par_chemin_et_offset(tmp_path):
    img = tmp_path / "d.img"
    b = bytearray(3 << 20)
    put(b, 1 << 20, ntfs())
    img.write_bytes(bytes(b))
    assert fd.detect(str(img), 1 << 20)["cle"] == "ntfs"
    assert fd.detect(str(img), 0)["cle"] is None


def test_detect_ne_modifie_pas_la_source(tmp_path):
    img = tmp_path / "ro.img"
    img.write_bytes(bytes(ntfs()))
    img.chmod(0o444)
    avant = img.read_bytes()
    assert fd.detect(str(img))["cle"] == "ntfs"
    assert img.read_bytes() == avant


@pytest.mark.skipif(not shutil.which("mkfs.minix") and not os.path.exists("/usr/sbin/mkfs.minix"), reason="mkfs.minix absent")
@pytest.mark.parametrize("opt,ver", [([], 1), (["-2"], 2), (["-3"], 3)])
def test_minix_reel(tmp_path, opt, ver):
    img = tmp_path / "m.img"
    img.write_bytes(bytes(8 << 20))
    exe = shutil.which("mkfs.minix") or "/usr/sbin/mkfs.minix"
    p = subprocess.run([exe] + opt + [str(img)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode:
        pytest.skip("mkfs.minix refuse : %s" % p.stderr[:80])
    r = fd.detect(str(img))
    assert r["cle"] == "minix" and r["details"]["version"] == ver


# ── table d'enregistrement ───────────────────────────────────────────────────────────────────────

def test_enregistrement_d_un_lecteur(monkeypatch):
    monkeypatch.setattr(fd, "_LECTEURS", dict(fd._LECTEURS))
    assert detecte(put(bytearray(1 << 20), 3, b"\x00" * 0 + b"EXFAT   "))["cle"] == "exfat"
    b = put(bytearray(1 << 20), 0x10040, b"_BHRfS_M")
    r = detecte(b)
    assert r["lecture_noms"] is False
    marque = object()
    fd.enregistrer("btrfs", lambda lect, off=0, taille=None: marque)
    r = detecte(b)
    assert r["lecture_noms"] is True and "lecture avec noms : oui" in r["message"]
    assert fd.ouvrir_volume(r, Mem(b)) is marque
    with pytest.raises(ValueError):
        fd.enregistrer("inconnu", lambda: None)
    with pytest.raises(ValueError):
        fd.enregistrer("xfs", "pas appelable")


def test_lecteurs_optiques_enregistres():
    assert fd.lecture_noms("iso9660") and fd.lecture_noms("udf") and fd.lecture_noms("fat32")
    assert not fd.lecture_noms("refs") and not fd.lecture_noms("zfs_member")


# ── ISO 9660 ─────────────────────────────────────────────────────────────────────────────────────

def _rec(nom, lba, ln, dossier=False, su=b"", multi=False, date=b"\x7d\x06\x0f\x0c\x1e\x00\x00"):
    nm = nom if isinstance(nom, bytes) else nom.encode("latin-1")
    r = bytearray(33 + len(nm))
    r[2:6] = struct.pack("<I", lba)
    r[10:14] = struct.pack("<I", ln)
    r[18:25] = date
    r[25] = (2 if dossier else 0) | (0x80 if multi else 0)
    r[32] = len(nm)
    r[33:] = nm
    if len(r) % 2:
        r += b"\0"
    r += su
    if len(r) % 2:
        r += b"\0"
    r[0] = len(r)
    return bytes(r)


def iso(joliet=False, rr=False):
    b = bytearray(40 * 2048)
    nm = lambda n: (b"NM" + bytes([5 + len(n), 1, 0]) + n)

    def dossier(entrees, lba, parent):
        d = _rec(b"\x00", lba, 2048, True, su=(b"SP\x07\x01\xbe\xef\x00" if rr and lba == 20 else b"")) + \
            _rec(b"\x01", parent, 2048, True)
        for e in entrees:
            d += e
        return d
    sub = dossier([_rec("NOTES.TXT;1", 25, 5)], 21, 20)
    racine = dossier([_rec("PHOTO.JPG;1", 22, 3000, su=nm(b"photo \xc3\xa9t\xc3\xa9.jpg") if rr else b""),
                      _rec("DOCS", 21, len(sub), True), _rec("GRAND.BIN;1", 23, 2048, multi=True), _rec("GRAND.BIN;1", 24, 100)], 20, 20)
    racine = racine.replace(struct.pack("<I", 2048), struct.pack("<I", 2048), 1)
    put(b, 20 * 2048, racine)
    put(b, 21 * 2048, sub)
    put(b, 22 * 2048, bytes(range(256)) * 12)
    put(b, 23 * 2048, b"A" * 2048)
    put(b, 24 * 2048, b"B" * 100)
    put(b, 25 * 2048, b"salut")
    pvd = bytearray(2048)
    pvd[0:7] = b"\x01CD001\x01"
    pvd[40:72] = b"MON_DISQUE".ljust(32)
    pvd[80:84] = struct.pack("<I", 40)
    pvd[128:130] = struct.pack("<H", 2048)
    pvd[156:190] = _rec(b"\x00", 20, 2048, True)[:34]
    put(b, 16 * 2048, pvd)
    n = 17
    if joliet:
        svd = bytearray(2048)
        svd[0:7] = b"\x02CD001\x01"
        svd[88:91] = b"%/E"
        svd[156:190] = _rec(b"\x00", 26, 2048, True)[:34]
        put(b, n * 2048, svd)
        n += 1
        put(b, 26 * 2048, _rec(b"\x00", 26, 2048, True) + _rec(b"\x01", 26, 2048, True)
            + _rec("Été.txt;1".encode("utf-16-be"), 25, 5))
    put(b, n * 2048, b"\xffCD001\x01")
    return bytes(b)


def test_iso_detection_et_lecture():
    data = iso()
    r = fd.detect(Mem(data))
    assert r["cle"] == "iso9660" and r["details"]["etiquette"] == "MON_DISQUE" and r["lecture_noms"]
    v = fd.ouvrir_volume(r, Mem(data))
    noms = {e["nom"]: e for e in v.lister("/")}
    assert set(noms) == {"PHOTO.JPG", "DOCS", "GRAND.BIN"} and noms["DOCS"]["dir"]
    assert noms["GRAND.BIN"]["taille"] == 2148                     # deux extents fusionnés
    assert v.lire("/DOCS/NOTES.TXT") == b"salut"
    assert v.lire("/PHOTO.JPG", 250, 10) == bytes(range(250, 256)) + bytes(range(4))
    assert v.lire("/GRAND.BIN") == b"A" * 2048 + b"B" * 100
    assert noms["PHOTO.JPG"]["mtime"] is not None
    assert sorted(p for p, _ in v.parcourir()) == ["/DOCS", "/DOCS/NOTES.TXT", "/GRAND.BIN", "/PHOTO.JPG"]
    with pytest.raises(FileNotFoundError):
        v.lire("/absent")
    with pytest.raises(IsADirectoryError):
        v.lire("/DOCS")


def test_iso_joliet_et_rock_ridge():
    v = fo.ouvrir_iso(Mem(iso(joliet=True)))
    assert [e["nom"] for e in v.lister("/")] == ["Été.txt"] and v.lire("/Été.txt") == b"salut"
    v = fo.ouvrir_iso(Mem(iso(rr=True)))
    assert "photo été.jpg" in [e["nom"] for e in v.lister("/")]


def test_iso_extraction_sure(tmp_path):
    v = fo.ouvrir_iso(Mem(iso()))
    dest = tmp_path / "out"
    ok, err = v.extraire_tout(str(dest))
    assert ok == 3 and not err
    assert (dest / "DOCS" / "NOTES.TXT").read_bytes() == b"salut"
    assert (dest / "GRAND.BIN").stat().st_size == 2148
    p = v.extraire("/PHOTO.JPG", str(tmp_path / "x"))
    assert os.path.dirname(p) == str(tmp_path / "x")


def test_iso_corrompu_ne_plante_pas():
    d = bytearray(iso())
    d[16 * 2048 + 128:16 * 2048 + 130] = struct.pack("<H", 777)
    with pytest.raises(LectureImpossible):
        fo.ouvrir_iso(Mem(bytes(d)))
    d = bytearray(iso())
    d[20 * 2048 + 68] = 200                                       # longueur d'enregistrement absurde
    v = fo.ouvrir_iso(Mem(bytes(d)))
    v.lister("/")


def test_iso_cycle_dans_les_dossiers():
    d = bytearray(iso())
    put(d, 21 * 2048, _rec(b"\x00", 21, 2048, True) + _rec(b"\x01", 20, 2048, True) + _rec("BOUCLE", 20, 2048, True))
    v = fo.ouvrir_iso(Mem(bytes(d)))
    assert len(list(v.parcourir())) < 50


# ── UDF ──────────────────────────────────────────────────────────────────────────────────────────

BS = 2048


def tag(ident, loc, corps):
    d = bytearray(corps)
    d[0:2] = struct.pack("<H", ident)
    d[2:4] = struct.pack("<H", 3)
    d[12:16] = struct.pack("<I", loc)
    d[4] = (sum(d[0:4]) + sum(d[5:16])) & 0xFF
    return bytes(d)


def dstr(s, n):
    e = bytes([8]) + s.encode("latin-1")
    return e.ljust(n - 1, b"\0") + bytes([len(e)])


def fe(loc, ftype, info, flags, ads=b"", mtime=(2024, 3, 5, 10, 20, 30)):
    d = bytearray(176 + len(ads))
    d[27] = ftype
    d[34:36] = struct.pack("<H", flags)
    d[56:64] = struct.pack("<Q", info)
    d[84:96] = struct.pack("<HHBBBBBBBB", 0x1000, *mtime, 0, 0, 0)
    d[172:176] = struct.pack("<I", len(ads))
    d[176:] = ads
    return tag(261, loc, d)


def fid(nom, icb_blk, pref, dossier=False, parent=False):
    nm = (bytes([8]) + nom.encode("latin-1")) if nom else b""
    d = bytearray(38 + len(nm))
    d[16:18] = struct.pack("<H", 1)
    d[18] = (2 if dossier else 0) | (8 if parent else 0)
    d[19] = len(nm)
    d[20:24] = struct.pack("<I", BS)
    d[24:28] = struct.pack("<I", icb_blk)
    d[28:30] = struct.pack("<H", pref)
    d[38:] = nm
    d = bytearray(tag(257, 0, d))
    d += b"\0" * (-len(d) % 4)
    return bytes(d)


def short_ad(ln, blk, typ=0):
    return struct.pack("<II", ln | (typ << 30), blk)


def long_ad(ln, blk, pref):
    return struct.pack("<IIH", ln, blk, pref) + bytes(6)


def udf(meta=False, sparable=False, virtuel=False):
    """Image UDF 2.01 minimale. Partition physique : secteurs 40+. Mode `meta` : FSD/FE/dossiers dans une
    partition de métadonnées (carte 1) logée à partir du bloc 10 de la partition physique."""
    total = 400
    b = bytearray(total * BS)
    put(b, 16 * BS, b"\x00BEA01\x01")
    put(b, 17 * BS, b"\x00NSR02\x01")
    put(b, 18 * BS, b"\x00TEA01\x01")
    PD0 = 40                                   # début de la partition physique (secteur)
    base = 10 if meta else 0                   # décalage des métadonnées dans la partition physique
    pref_m = 1 if meta else 0                  # carte utilisée pour les structures
    # blocs (relatifs à la partition qui les contient)
    FSD, ROOT_FE, SUB_FE, F1_FE, F2_FE = 0, 1, 3, 5, 6
    DATA = 100                                  # données de fichiers (partition physique)
    sub_dir = fid("", ROOT_FE, pref_m, True, True) + fid("a.txt", F1_FE, pref_m)
    root_dir = fid("", ROOT_FE, pref_m, True, True) + fid("sous", SUB_FE, pref_m, True) + fid("gros.bin", F2_FE, pref_m)
    contenu = {
        FSD: tag(256, 0, bytearray(112) + dstr("MonUDF", 128) + bytearray(400 - 240) + long_ad(BS, ROOT_FE, pref_m)),
        ROOT_FE: fe(0, 4, len(root_dir), 3, root_dir),
        SUB_FE: fe(0, 4, len(sub_dir), 3, sub_dir),
        F1_FE: fe(0, 5, 5, 3, b"salut"),
        F2_FE: fe(0, 5, 3000, 1, long_ad(2048, DATA, 0) + long_ad(952 | 0, DATA + 1, 0)),
    }
    for k, v in contenu.items():
        put(b, (PD0 + base + k) * BS, v)
    put(b, (PD0 + DATA) * BS, b"X" * 2048)
    put(b, (PD0 + DATA + 1) * BS, b"Y" * 952)
    # séquence de descripteurs de volume (secteur 32..35)
    pvd = tag(1, 32, bytearray(24) + dstr("VOL_UDF", 32) + bytearray(472))
    pdesc = bytearray(512)
    pdesc[22:24] = struct.pack("<H", 0)
    pdesc[188:192] = struct.pack("<I", PD0)
    pdesc[192:196] = struct.pack("<I", total - PD0)
    lv = bytearray(512 + 64)
    lv[212:216] = struct.pack("<I", BS)
    lv[248:256] = struct.pack("<II", BS, FSD)
    lv[256:258] = struct.pack("<H", pref_m)
    maps = struct.pack("<BBHH", 1, 6, 1, 0)
    n = 1
    if virtuel:
        m = bytearray(64)
        m[0], m[1] = 2, 64
        m[5:5 + 22] = b"*UDF Virtual Partition"
        maps = bytes(m)
    if sparable:
        m = bytearray(64)
        m[0], m[1] = 2, 64
        m[5:5 + 23] = b"*UDF Sparable Partition"
        maps = bytes(m)
    if meta:
        m = bytearray(64)
        m[0], m[1] = 2, 64
        m[5:5 + 23] = b"*UDF Metadata Partition"
        m[38:40] = struct.pack("<H", 0)
        m[40:44] = struct.pack("<I", 8)         # fichier de métadonnées (bloc 8 de la partition physique)
        maps += bytes(m)
        n = 2
        # fichier de métadonnées : 20 blocs à partir du bloc 10, adressés en short_ad
        put(b, (PD0 + 8) * BS, fe(0, 250, 20 * BS, 0, short_ad(20 * BS, base)))
    lv[268:272] = struct.pack("<I", n)
    lv[264:268] = struct.pack("<I", len(maps))
    lv = bytes(lv[:440]) + maps
    put(b, 32 * BS, pvd)
    put(b, 33 * BS, tag(5, 33, pdesc))
    put(b, 34 * BS, tag(6, 34, lv.ljust(BS, b"\0")[:BS]))
    put(b, 35 * BS, tag(8, 35, bytearray(512)))
    avdp = bytearray(512)
    avdp[16:24] = struct.pack("<II", 4 * BS, 32)
    put(b, 256 * BS, tag(2, 256, avdp))
    return bytes(b)


def test_udf_detection_et_lecture():
    data = udf()
    r = fd.detect(Mem(data))
    assert r["cle"] == "udf" and r["lecture_noms"] and "UDF" in r["nom"]
    v = fd.ouvrir_volume(r, Mem(data))
    assert v.infos["etiquette"] == "MonUDF" or v.infos["etiquette"] == "VOL_UDF"
    noms = {e["nom"]: e for e in v.lister("/")}
    assert set(noms) == {"sous", "gros.bin"} and noms["sous"]["dir"] and noms["gros.bin"]["taille"] == 3000
    assert v.lire("/sous/a.txt") == b"salut"
    assert v.lire("/gros.bin") == b"X" * 2048 + b"Y" * 952
    assert v.lire("/gros.bin", 2040, 16) == b"X" * 8 + b"Y" * 8
    assert noms["gros.bin"]["mtime"] is not None and v.lister("/sous")[0]["mtime"] == calendar.timegm((2024, 3, 5, 10, 20, 30))
    assert sorted(p for p, _ in v.parcourir()) == ["/gros.bin", "/sous", "/sous/a.txt"]


def test_udf_partition_de_metadonnees_et_sparable():
    v = fo.ouvrir_udf(Mem(udf(meta=True)))
    assert v.lire("/sous/a.txt") == b"salut"
    assert v.lire("/gros.bin") == b"X" * 2048 + b"Y" * 952
    v = fo.ouvrir_udf(Mem(udf(sparable=True)))
    assert v.lire("/sous/a.txt") == b"salut" and v.infos["avertissements"]


def test_udf_virtuel_refuse_clairement():
    with pytest.raises(LectureImpossible) as e:
        fo.ouvrir_udf(Mem(udf(virtuel=True)))
    assert "virtuelle" in str(e.value)


def test_udf_corrompu():
    d = bytearray(udf())
    d[256 * BS + 4] ^= 0xFF                                       # somme de contrôle de l'AVDP fausse
    with pytest.raises(LectureImpossible):
        fo.ouvrir_udf(Mem(bytes(d)))
    d = bytearray(udf())
    d[(40 + 5) * BS + 56:(40 + 5) * BS + 64] = struct.pack("<Q", 1 << 40)   # taille de fichier démesurée
    v = fo.ouvrir_udf(Mem(bytes(d)))
    assert v.lire("/sous/a.txt", 0, 10) == b"salut"


def test_udf_extraction(tmp_path):
    v = fo.ouvrir_udf(Mem(udf()))
    ok, err = v.extraire_tout(str(tmp_path / "o"))
    assert ok == 2 and not err
    assert (tmp_path / "o" / "sous" / "a.txt").read_bytes() == b"salut"
    assert (tmp_path / "o" / "gros.bin").stat().st_size == 3000


def test_udf_nom_malveillant_reste_dans_le_dossier(tmp_path):
    d = bytearray(udf())
    # nom de fichier « ../../evil » dans le dossier racine : même longueur que « gros.bin » (8) -> 8 caractères
    i = bytes(d).index(b"\x08gros.bin")
    d[i + 1:i + 9] = b"../evil."
    d[i + 1] = ord(".")
    v = fo.ouvrir_udf(Mem(bytes(d)))
    v.extraire_tout(str(tmp_path / "o"))
    assert not (tmp_path / "evil.").exists()
    for racine, _, fichiers in os.walk(tmp_path):
        assert racine.startswith(str(tmp_path / "o")) or racine == str(tmp_path)


# ── intégration : liste des disques et des partitions ─────────────────────────────────────────────

def test_annoter_fs_liste_des_disques(tmp_path):
    from mosaik_app.disques import annoter_fs
    a, b, c = tmp_path / "a.img", tmp_path / "b.img", tmp_path / "c.img"
    a.write_bytes(bytes(refs()))
    b.write_bytes(bytes(ntfs()))
    c.write_bytes(bytes(1 << 20))
    devs = [{"path": str(a), "fs": ""}, {"path": str(b), "fs": ""}, {"path": str(c), "fs": "ext4"},
            {"path": str(tmp_path / "absent"), "fs": "xfs"}]
    annoter_fs(devs)
    assert devs[0]["fs_message"] == ("Reconnu : ReFS 3.4 (Windows) — lecture avec noms : non "
                                     "(récupération par signatures disponible)")
    assert devs[0]["lecture_noms"] is False and devs[1]["lecture_noms"] is True
    assert devs[2]["fs_message"].startswith("Reconnu par le système : ext4")
    assert "impossible" in devs[3]["fs_message"] and devs[3]["fs_reconnu"] == ""     # jamais « non reconnu » à tort


def test_partitions_affichent_le_systeme_reconnu(tmp_path):
    from turbo import partitions as pt
    disque = bytearray(8 << 20)
    put(disque, 446, bytes([0, 0, 0, 0, 0x07, 0, 0, 0]) + struct.pack("<II", 2048, 8192))      # MBR : 1 partition
    put(disque, 510, b"\x55\xaa")
    put(disque, 2048 * 512, refs()[:4096])
    r = pt.analyze(Mem(disque))
    p = r["partitions"][0]
    assert p["fs"].startswith("ReFS 3.4") and "Reconnu : ReFS" in p["fs_message"]
