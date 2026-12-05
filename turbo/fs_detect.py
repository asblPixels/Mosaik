# -*- coding: utf-8 -*-
"""Reconnaissance fiable du système de fichiers (signatures du superbloc / du label), en lecture seule.

    detect(lecteur_ou_chemin, offset=0, taille=None) -> dict
        cle          identifiant court (« ntfs », « refs », « zfs_member »…) ou None si inconnu
        nom          nom lisible (« ReFS 3.4 »)
        details      dict (étiquette, UUID, taille, version… selon ce qui est lisible)
        lecture_noms True si Mosaïk sait lister les fichiers avec leurs noms (lecteur intégré ou enregistré)
        signatures   True si la récupération par signatures a un sens (faux : volume chiffré, swap)
        certitude    « sure » (signature explicite) ou « possible » (indice seulement, ex. VeraCrypt)
        message      « Reconnu : X — lecture avec noms : oui/non (récupération par signatures disponible) »

`lecteur_ou_chemin` : un chemin (ouvert en O_RDONLY, jamais en écriture) ou tout objet doté de
`read(offset, n)` (et idéalement `size`). `offset` : début du volume dans la source ; `taille` : taille
connue du volume (permet de chercher les signatures situées en fin de volume : labels ZFS 3 et 4,
superblocs mdraid 0.90 / 1.0, sauvegarde NILFS2). Aucune exception : source illisible → cle None.

Systèmes reconnus : NTFS, ReFS, exFAT, FAT12/16/32, ext2/3/4, XFS, Btrfs, F2FS, bcachefs, ZFS (labels vdev),
NILFS2, UDF, ISO 9660, Minix, JFS, ReiserFS, Reiser4, HFS, HFS+, APFS, swap Linux, LVM2, mdraid, LUKS 1/2,
BitLocker, tables GPT / MBR ; VeraCrypt/TrueCrypt seulement comme « possible » (aucune signature, par construction).

── Table d'enregistrement des lecteurs (à compléter par les modules Btrfs / XFS / F2FS…) ──────────────
Un module de lecture (ex. turbo/fs_btrfs.py) s'enregistre ainsi, à l'import :

    from turbo import fs_detect
    fs_detect.enregistrer("btrfs", ouvrir)

où `ouvrir(lecteur, offset=0, taille=None)` renvoie un objet « volume » :
    .lister(chemin="/") -> [{"nom": str, "dir": bool, "taille": int, "mtime": epoch|None}, …]
    .lire(chemin, offset=0, n=None) -> bytes
    .fermer()
et peut lever fs_detect.LectureImpossible("raison claire") (volume endommagé, option non gérée…).
Pour être chargé automatiquement, ajoutez le nom du module dans MODULES_LECTEURS ci-dessous.
`lecture_noms(cle)` devient alors vrai ; `ouvrir_volume(res, lecteur)` ouvre le volume reconnu.
Clés : celles de `detect()` — « ext4 », « btrfs », « xfs », « f2fs »… (voir TABLE).
"""
import os
import struct

# Modules de lecture chargés à la demande (nom du module dans le paquet turbo). Ajouter ici les nouveaux.
MODULES_LECTEURS = ["fs_optique", "fs_apple", "fs_f2fs", "fs_jfs", "fs_ext", "fs_apfs"]

# Systèmes dont la lecture avec noms est déjà assurée par turbo.fs_undelete (supprimés compris).
LECTURE_NATIVE = ("ntfs", "exfat", "fat12", "fat16", "fat32")

# cle -> (nom, signatures_utiles)
TABLE = {
    "ntfs": ("NTFS (Windows)", True), "refs": ("ReFS (Windows)", True), "exfat": ("exFAT", True),
    "fat12": ("FAT12", True), "fat16": ("FAT16", True), "fat32": ("FAT32", True),
    "ext2": ("ext2 (Linux)", True), "ext3": ("ext3 (Linux)", True), "ext4": ("ext4 (Linux)", True),
    "xfs": ("XFS (Linux)", True), "btrfs": ("Btrfs (Linux)", True), "f2fs": ("F2FS (mémoire flash)", True),
    "bcachefs": ("bcachefs (Linux)", True), "zfs_member": ("ZFS (membre de pool)", True),
    "nilfs2": ("NILFS2 (Linux)", True), "udf": ("UDF (DVD / Blu-ray / clé)", True),
    "iso9660": ("ISO 9660 (CD / DVD)", True), "minix": ("Minix", True), "jfs": ("JFS (IBM)", True),
    "reiserfs": ("ReiserFS", True), "reiser4": ("Reiser4", True), "hfs": ("HFS (Mac ancien)", True),
    "mfs": ("MFS (disquette Macintosh 1984)", True),
    "hfsplus": ("HFS+ (Mac)", True), "apfs": ("APFS (Mac)", True),
    "swap": ("Espace d'échange Linux (swap)", False), "lvm2": ("LVM2 (volume physique)", False),
    "mdraid": ("RAID logiciel Linux (mdadm)", False), "luks": ("LUKS (chiffré)", False),
    "bitlocker": ("BitLocker (chiffré)", False), "veracrypt": ("VeraCrypt / TrueCrypt (possible)", False),
    "gpt": ("Table de partitions GPT", False), "mbr": ("Table de partitions MBR", False),
    "bcache": ("bcache (cache de blocs)", False),
}
CHIFFRES = ("luks", "bitlocker", "veracrypt")
CONTENEURS = ("lvm2", "mdraid", "bcache", "zfs_member")   # contiennent d'autres volumes : à assembler d'abord


class LectureImpossible(Exception):
    """Le volume est reconnu mais ne peut pas être lu (message clair, en français)."""


_LECTEURS = {}
_charges = []


def enregistrer(cle, ouvrir):
    """Déclare le lecteur en lecture seule d'un système de fichiers (voir l'en-tête du fichier)."""
    if cle not in TABLE or not callable(ouvrir):
        raise ValueError("clé inconnue ou lecteur non appelable : %r" % (cle,))
    _LECTEURS[cle] = ouvrir


def _charger_lecteurs():
    """Importe une fois les modules de lecture déclarés ; un module absent ou cassé est ignoré."""
    if _charges:
        return
    _charges.append(True)
    import importlib
    for m in MODULES_LECTEURS:
        try:
            importlib.import_module("turbo." + m)
        except Exception:               # un lecteur en échec ne doit jamais empêcher la reconnaissance
            pass


def lecture_noms(cle):
    """Vrai si Mosaïk sait lister les fichiers de ce système avec leurs noms."""
    if cle in LECTURE_NATIVE:
        return True
    _charger_lecteurs()
    return cle in _LECTEURS


def ouvrir_volume(res, lecteur, offset=0, taille=None):
    """Ouvre le volume reconnu (résultat de detect) avec le lecteur enregistré ; LectureImpossible sinon."""
    cle = (res or {}).get("cle")
    _charger_lecteurs()
    if cle not in _LECTEURS:
        raise LectureImpossible("Pas de lecteur avec noms pour %s : utilisez la récupération par signatures."
                                % ((res or {}).get("nom") or "ce système de fichiers"))
    if isinstance(lecteur, (str, bytes, os.PathLike)):
        lecteur = _Fichier(lecteur)
    return _LECTEURS[cle](lecteur, offset, taille)


class _Fichier:
    """Lecteur minimal en lecture seule sur un chemin (périphérique ou image)."""

    def __init__(self, path):
        self.fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        self.size = 0
        try:
            from turbo.sector_reader import device_size
            self.size = device_size(self.fd, path)
        except Exception:
            try:
                self.size = os.fstat(self.fd).st_size
            except OSError:
                pass

    def read(self, off, n):
        if off < 0 or n <= 0:
            return b""
        if self.size:
            if off >= self.size:
                return b""
            n = min(n, self.size - off)
        try:
            from turbo.sector_reader import aligned_pread
            return aligned_pread(self.fd, off, n)
        except ImportError:
            return os.pread(self.fd, n, off)

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass


def _lire(reader, off, n):
    if off < 0 or n <= 0:
        return b""
    try:
        return reader.read(off, n) or b""
    except (OSError, ValueError):
        return b""


def _txt(b):
    return b.split(b"\0")[0].decode("utf-8", "replace").strip()


def _uuid(b):
    h = b.hex()
    return "%s-%s-%s-%s-%s" % (h[:8], h[8:12], h[12:16], h[16:20], h[20:]) if len(b) == 16 else h


def _u(fmt, b, off):
    try:
        return struct.unpack_from(fmt, b, off)[0]
    except struct.error:
        return None


# ── Détecteurs : chacun renvoie (cle, details) ou None ─────────────────────────────────────────────

def _d_boot(b, reader, off, taille):
    """Secteur de démarrage : NTFS, ReFS, exFAT, BitLocker, FAT."""
    if len(b) < 512:
        return None
    if b[3:11] == b"NTFS    ":
        bps = _u("<H", b, 11) or 512
        tot = _u("<Q", b, 0x28) or 0
        return "ntfs", {"taille": (tot + 1) * bps, "serie": "%016X" % (_u("<Q", b, 0x48) or 0)}
    if b[3:7] == b"ReFS" and b[7:11] == b"\0\0\0\0" and b[16:20] == b"FSRS":
        sect, bps, spc = _u("<Q", b, 0x18), _u("<I", b, 0x20), _u("<I", b, 0x24)
        d = {"version": "%d.%d" % (b[0x28], b[0x29])}
        if sect and bps in (512, 1024, 2048, 4096) and spc:
            d["taille"] = sect * bps
        return "refs", d
    if b[3:11] == b"EXFAT   " and b[11:64] == bytes(53):
        shift = b[108] if 9 <= b[108] <= 12 else 9
        return "exfat", {"taille": (_u("<Q", b, 72) or 0) << shift}
    if b[3:11] == b"-FVE-FS-" or (len(b) >= 176 and b[160:176] == bytes.fromhex("3bd667492e29d84a8399f6a339e3d001")):
        return "bitlocker", {}
    if b[510:512] == b"\x55\xaa" and b[0] in (0xEB, 0xE9):
        bps = _u("<H", b, 11)
        if bps in (512, 1024, 2048, 4096) and b[13] and not (b[13] & (b[13] - 1)) and b[16] in (1, 2):
            tot = _u("<H", b, 19) or _u("<I", b, 32) or 0
            if b[82:90] == b"FAT32   ":
                return "fat32", {"taille": tot * bps, "etiquette": b[71:82].decode("latin-1").strip()}
            fam = b[54:62]
            if fam in (b"FAT12   ", b"FAT16   ", b"FAT     "):
                cle = "fat12" if fam == b"FAT12   " else "fat16"
                return cle, {"taille": tot * bps, "etiquette": b[43:54].decode("latin-1").strip()}
    return None


def _d_luks(b, reader, off, taille):
    if b[0:6] == b"LUKS\xba\xbe":
        ver = _u(">H", b, 6)
        d = {"version": ver}
        if ver == 1 and len(b) >= 0xA8 + 40:
            d["uuid"] = _txt(b[0xA8:0xA8 + 40])
        elif ver == 2 and len(b) >= 0xA8 + 40:
            d["uuid"] = _txt(b[0xA8:0xA8 + 40])
        return "luks", d
    return None


def _d_ext(b, reader, off, taille):
    if len(b) >= 1024 + 0x78 and b[1024 + 56:1024 + 58] == b"\x53\xef":
        sb = b[1024:]
        blocks, log = _u("<I", sb, 4), _u("<I", sb, 24)
        if log is None or log > 6 or not blocks:
            return None
        compat, incompat = _u("<I", sb, 92), _u("<I", sb, 96)
        ro = _u("<I", sb, 100) or 0
        # ext4 = extents / 64 bits / flex_bg ; ext3 = journal ; sinon ext2
        cle = "ext4" if incompat & 0x2C0 or ro & 0x78 else ("ext3" if compat & 0x4 else "ext2")
        return cle, {"taille": blocks * (1024 << log), "etiquette": _txt(sb[120:136]), "uuid": _uuid(sb[104:120])}
    return None


def _d_simple(b, reader, off, taille):
    """Signatures situées dans le premier ko / les 4 premiers ko."""
    if b[0:4] == b"XFSB":
        bs = _u(">I", b, 4) or 0
        return "xfs", {"taille": (_u(">Q", b, 8) or 0) * bs, "etiquette": _txt(b[108:120])}
    if len(b) >= 1024 + 8 and b[1024:1028] == b"\x10\x20\xf5\xf2":
        return "f2fs", {}
    if len(b) >= 1100 and b[1024:1026] == b"BD":
        if _u(">H", b, 1024 + 0x7C) in (0x482B, 0x4858):          # HFS+ dans un conteneur HFS (wrapper)
            return "hfsplus", {"variante": "HFS+", "conteneur": "HFS"}
        return "hfs", {}
    if len(b) >= 1100 and b[1024:1026] == b"\xd2\xd7" and (_u(">I", b, 1024 + 20) or 1) % 512 == 0:
        return "mfs", {}
    if len(b) >= 1026 and b[1024:1026] in (b"H+", b"HX"):
        return "hfsplus", {"variante": "HFSX" if b[1025:1026] == b"X" else "HFS+"}
    if len(b) >= 36 and b[32:36] == b"NXSB":
        return "apfs", {}
    if len(b) >= 4096 and b[4086:4096] in (b"SWAPSPACE2", b"SWAP-SPACE"):
        return "swap", {}
    return None


def _d_nilfs2(b, reader, off, taille):
    if len(b) >= 1024 + 200 and b[1024 + 6:1024 + 8] == b"\x34\x34":
        sb = b[1024:]
        if (_u("<I", sb, 0) or 0) > 2:                       # niveau de révision plausible
            return None
        lbs = _u("<I", sb, 20)
        if lbs is None or lbs > 8:
            return None
        return "nilfs2", {"taille": _u("<Q", sb, 32), "etiquette": _txt(sb[168:248]), "uuid": _uuid(sb[152:168]),
                          "bloc": 1024 << lbs}
    return None


def _d_minix(b, reader, off, taille):
    if len(b) < 1024 + 32:
        return None
    sb = b[1024:]
    magic = _u("<H", sb, 16)
    if magic in (0x137F, 0x138F, 0x2468, 0x2478):
        ninodes, imap, zmap, first = _u("<H", sb, 0), _u("<H", sb, 4), _u("<H", sb, 6), _u("<H", sb, 8)
        if ninodes and imap and zmap and first >= 2:
            ver = 1 if magic in (0x137F, 0x138F) else 2
            return "minix", {"version": ver, "noms_longs": magic in (0x138F, 0x2478)}
    if _u("<H", sb, 24) == 0x4D5A and _u("<I", sb, 0):         # Minix 3 (blocs de 1 Ko à 64 Ko)
        return "minix", {"version": 3}
    return None


def _d_iso_udf(b, reader, off, taille):
    """Zone d'identification des volumes optiques : secteurs de 2 Ko à partir de 0x8000."""
    vrs = _lire(reader, off + 0x8000, 2048 * 12)
    iso, nsr, bea = None, None, False
    for i in range(0, len(vrs) - 6, 2048):
        ident = vrs[i + 1:i + 6]
        if ident == b"CD001" and iso is None and vrs[i] == 1 and vrs[i + 6:i + 7] == b"\x01":
            iso = vrs[i:i + 2048]
        elif ident == b"BEA01":
            bea = True
        elif ident in (b"NSR02", b"NSR03") and bea:
            nsr = ident.decode()
        elif ident == b"TEA01":
            break
        elif ident not in (b"CD001", b"CDW02", b"BOOT2") and i >= 2048 * 2 and iso is None and not bea:
            break
    if nsr:
        d = {"version_nsr": nsr, "pont_iso9660": iso is not None}
        if iso:
            d["etiquette"] = iso[40:72].decode("latin-1").strip()
        return "udf", d
    if iso:
        blocs = _u("<I", iso, 80) or 0
        bs = _u("<H", iso, 128) or 2048
        return "iso9660", {"taille": blocs * bs, "etiquette": iso[40:72].decode("latin-1").strip()}
    return None


def _d_grands_offsets(b, reader, off, taille):
    """JFS, ReiserFS, Reiser4, Btrfs, bcachefs : signatures au-delà du premier ko."""
    h = _lire(reader, off + 0x8000, 8)
    if h[0:4] == b"JFS1":
        return "jfs", {}
    h = _lire(reader, off + 0x10000, 0x80)
    if h[0x34:0x34 + 8] == b"ReIsErFs" or h[0x34:0x34 + 9] == b"ReIsEr2Fs" or h[0x34:0x34 + 9] == b"ReIsEr3Fs":
        return "reiserfs", {}
    if h[0:7] == b"ReIsEr4":
        return "reiser4", {}
    h = _lire(reader, off + 0x10000, 0x100)
    if h[0x40:0x48] == b"_BHRfS_M":
        return "btrfs", {"taille": _u("<Q", h, 0x70), "etiquette": _txt(_lire(reader, off + 0x1012B, 256)),
                         "uuid": _uuid(h[0x20:0x30])}
    h = _lire(reader, off + 0x1000, 0x100)                  # superbloc bcachefs / bcache : secteur 8
    if h[0x18:0x28] == bytes.fromhex("c68573f666ce90a9d96a60cf803df7ef"):
        return "bcachefs", {"uuid": _uuid(h[0x38:0x48]) if len(h) >= 0x48 else ""}
    if h[0x18:0x28] == bytes.fromhex("c68573f64e1a45ca8265f57f48ba6d81"):
        return "bcache", {}
    return None


def _d_lvm(b, reader, off, taille):
    for s in range(4):                                      # étiquette dans l'un des 4 premiers secteurs
        sec = _lire(reader, off + 512 * s, 512) if s else b[:512]
        if sec[0:8] == b"LABELONE" and sec[24:32] == b"LVM2 001":
            ofs = _u("<I", sec, 20) or 32
            pv = sec[ofs:ofs + 32] if 32 <= ofs <= 480 else b""
            return "lvm2", {"uuid": pv.decode("ascii", "replace") if pv else ""}
    return None


_MD_MAGIC = b"\xfc\x4e\x2b\xa9"
_MD_NIVEAUX = {-4: "multipath", -1: "linéaire", 0: "RAID 0", 1: "RAID 1", 4: "RAID 4", 5: "RAID 5",
               6: "RAID 6", 10: "RAID 10"}


def _md1(sb, version):
    if len(sb) < 100 or sb[0:4] != _MD_MAGIC or _u("<I", sb, 4) != 1:
        return None
    niv = struct.unpack_from("<i", sb, 72)[0]
    return "mdraid", {"version": version, "niveau": _MD_NIVEAUX.get(niv, "niveau %d" % niv),
                      "nom": _txt(sb[32:64]), "uuid": _uuid(sb[16:32]), "disques": _u("<I", sb, 92)}


def _d_mdraid(b, reader, off, taille):
    r = _md1(_lire(reader, off + 4096, 256), "1.2") or _md1(b[:256], "1.1")
    if r:
        return r
    if taille and taille > 262144:                          # 1.0 : fin de volume ; 0.90 : fin alignée sur 64 Ko
        e = _md1(_lire(reader, off + ((taille - 8192) & ~4095), 256), "1.0")
        if e:
            return e
        sb = _lire(reader, off + ((taille & ~65535) - 65536), 256)
        for fin, ent in (("<", _MD_MAGIC), (">", _MD_MAGIC[::-1])):
            if sb[0:4] == ent and _u(fin + "I", sb, 4) == 0 and len(sb) >= 32:
                niv = struct.unpack_from(fin + "i", sb, 28)[0]
                return "mdraid", {"version": "0.90", "niveau": _MD_NIVEAUX.get(niv, "niveau %d" % niv)}
    return None


def _nv_xdr(lab):
    """Lit les paires simples (chaîne / entier 64 bits) de la liste de noms ZFS (XDR) d'un label."""
    out = {}
    if len(lab) < 16 or lab[0] != 1:
        return out
    p = 12
    for _ in range(64):
        if p + 12 > len(lab):
            break
        enc = _u(">I", lab, p)
        if not enc or enc > 65536 or p + enc > len(lab):
            break
        nlen = _u(">I", lab, p + 8)
        if nlen is None or nlen > 64 or p + 12 + ((nlen + 3) & ~3) + 8 > len(lab):
            break
        name = lab[p + 12:p + 12 + nlen].decode("ascii", "replace")
        q = p + 12 + ((nlen + 3) & ~3)
        typ = _u(">I", lab, q)
        if typ == 11:                                       # chaîne
            sl = _u(">I", lab, q + 8)
            if sl is not None and sl < 4096:
                out[name] = lab[q + 12:q + 12 + sl].decode("utf-8", "replace")
        elif typ in (9, 10):                                # entier 64 bits
            v = _u(">Q", lab, q + 8)
            if v is not None:
                out[name] = v
        p += enc
    return out


def _zfs_label(lab):
    """Un label ZFS de 256 Ko est valide si sa liste de noms est en XDR et si un uberbloc est présent."""
    if len(lab) < 0x20000 + 8 or lab[0x4000] != 1 or lab[0x4001] not in (0, 1):
        return None
    magic_ub = 0x00bab10c
    ub = False
    for i in range(0x20000, min(len(lab), 0x40000), 1024):  # anneau d'uberblocs (1 Ko mini)
        if magic_ub in (_u("<Q", lab, i), _u(">Q", lab, i)):
            ub = True
            break
    if not ub:
        return None
    nv = _nv_xdr(lab[0x4000:0x4000 + 0x1C000])
    d = {}
    if "name" in nv:
        d["pool"] = nv["name"]
    if "pool_guid" in nv:
        d["guid_pool"] = "%d" % nv["pool_guid"]
    if "version" in nv:
        d["version"] = nv["version"]
    return d


def _d_zfs(b, reader, off, taille):
    """Labels vdev : 2 au début (0 et 256 Ko), 2 à la fin (taille − 512 Ko et − 256 Ko) du volume."""
    cand = [0, 262144]
    if taille and taille >= 1048576:
        cand += [(taille & ~262143) - 524288, (taille & ~262143) - 262144]
    ok = 0
    d = None
    for c in cand:
        r = _zfs_label(_lire(reader, off + c, 262144))
        if r is not None:
            ok += 1
            d = d or r
    if ok:
        d["labels_valides"] = ok
        return "zfs_member", d
    return None


def _d_tables(b, reader, off, taille):
    for ss in (512, 4096):
        h = b[ss:ss + 8] if len(b) >= ss + 8 else _lire(reader, off + ss, 8)
        if h == b"EFI PART":
            return "gpt", {"secteur": ss}
    if len(b) >= 512 and b[510:512] == b"\x55\xaa":
        n = 0
        for i in range(4):
            e = b[446 + 16 * i:462 + 16 * i]
            if e[0] not in (0, 0x80):
                return None
            if e[4] and (_u("<I", e, 12) or 0) and (_u("<I", e, 8) or 0):
                n += 1
        if n:
            return "mbr", {"partitions": n}
    return None


def _d_veracrypt(b, reader, off, taille):
    """Aucune signature par conception : indice seulement (premiers 512 o d'aspect aléatoire, tout est vide ailleurs)."""
    if len(b) >= 512 and len(set(b[:512])) >= 200 and b[:512].count(0) < 8:
        return "veracrypt", {"indice": "contenu d'aspect aléatoire, aucune signature connue"}
    return None


_ORDRE = (_d_boot, _d_luks, _d_ext, _d_nilfs2, _d_simple, _d_iso_udf, _d_grands_offsets, _d_lvm, _d_mdraid,
          _d_zfs, _d_minix, _d_tables, _d_veracrypt)


def _resultat(cle, details, certitude="sure", erreur=None):
    nom, sig = TABLE.get(cle, (cle or "Inconnu", True)) if cle else ("Inconnu", True)
    if cle == "refs":
        nom = "ReFS %s (Windows)" % details.get("version", "")
    elif cle == "luks" and details.get("version"):
        nom = "LUKS %s (chiffré)" % details["version"]
    elif cle == "hfsplus" and details.get("variante") == "HFSX":
        nom = "HFSX (Mac)"
    noms = bool(cle) and lecture_noms(cle)
    r = {"cle": cle, "nom": nom, "details": details, "lecture_noms": noms, "signatures": sig,
         "certitude": certitude}
    if erreur:
        r["erreur"] = erreur
    r["message"] = _message(r)
    return r


def _message(r):
    if r.get("erreur"):
        return "Lecture du début du volume impossible (%s) : droits insuffisants ou support illisible" % r["erreur"]
    if not r["cle"]:
        return "Système de fichiers non reconnu (récupération par signatures disponible)"
    prefixe = "Reconnu : " if r["certitude"] == "sure" else "Possible : "
    if r["cle"] in CHIFFRES:
        fin = "(volume chiffré : à déverrouiller d'abord)"
    elif r["cle"] in CONTENEURS:
        fin = "(conteneur : assemblez-le d'abord pour atteindre les fichiers)"
    elif r["cle"] in ("gpt", "mbr"):
        fin = "(table de partitions : choisissez une partition)"
    elif not r["signatures"]:
        fin = "(aucun fichier à récupérer)"
    else:
        fin = "(récupération par signatures disponible)"
    return "%s%s — lecture avec noms : %s %s" % (prefixe, r["nom"], "oui" if r["lecture_noms"] else "non", fin)


def detect(lecteur_ou_chemin, offset=0, taille=None):
    """Reconnaît le système de fichiers à `offset` (voir l'en-tête). Ne lève jamais d'exception."""
    own = None
    try:
        if isinstance(lecteur_ou_chemin, (str, bytes, os.PathLike)):
            own = reader = _Fichier(lecteur_ou_chemin)
        else:
            reader = lecteur_ou_chemin
        offset = max(0, int(offset or 0))
        if taille is None and offset == 0:
            taille = getattr(reader, "size", None) or None
        try:
            b = reader.read(offset, 4096) or b""
        except (OSError, ValueError) as e:
            return _resultat(None, {}, erreur=(getattr(e, "strerror", None) or str(e) or "erreur d'entrée-sortie")[:60])
        if len(b) < 512:
            return _resultat(None, {})
        for f in _ORDRE:
            try:
                r = f(b, reader, offset, taille)
            except (struct.error, IndexError, ValueError, UnicodeError):
                r = None
            if r:
                return _resultat(r[0], r[1], "possible" if r[0] == "veracrypt" else "sure")
        return _resultat(None, {})
    except (OSError, ValueError, TypeError) as e:
        return _resultat(None, {}, erreur=(getattr(e, "strerror", None) or str(e) or "erreur d'entrée-sortie")[:60])
    finally:
        if own is not None:
            own.close()
