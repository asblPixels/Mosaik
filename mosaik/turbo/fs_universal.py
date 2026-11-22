"""Aiguilleur universel des systèmes de fichiers.

Reconnaît les formats standards (ext2/3/4, FAT12/16/32, exFAT, NTFS, HFS/HFS+,
APFS, Btrfs, JFS, XFS, F2FS, ISO 9660, squashfs, swap) et exotiques (ReiserFS,
BeFS, UFS, Amiga OFS/FFS, disquettes C64…), puis choisit la stratégie :

  1. montage en lecture seule (RO) ;
  2. sinon extraction en espace utilisateur (tsk_recover, 7z, outils dédiés) ;
  3. sinon lecture secteur par secteur avec fichier .map (et recherche par signature).
"""
import os
import struct

from .syscmd import Runner, which

# nom -> (libellé, famille, type noyau pour mount, options RO supplémentaires)
FS_TABLE = {
    "ext2": ("ext2", "standard", "ext2", ""),
    "ext3": ("ext3", "standard", "ext3", "noload"),
    "ext4": ("ext4", "standard", "ext4", "noload"),
    "vfat": ("FAT12/16/32", "standard", "vfat", ""),
    "exfat": ("exFAT", "standard", "exfat", ""),
    "ntfs": ("NTFS", "standard", "ntfs3", ""),
    "hfsplus": ("HFS+", "standard", "hfsplus", ""),
    "hfs": ("HFS", "standard", "hfs", ""),
    "apfs": ("APFS", "standard", None, ""),
    "btrfs": ("Btrfs", "standard", "btrfs", "rescue=nologreplay"),
    "jfs": ("IBM JFS", "standard", "jfs", ""),
    "xfs": ("XFS", "standard", "xfs", "norecovery"),
    "f2fs": ("F2FS", "standard", "f2fs", "norecovery"),
    "iso9660": ("ISO 9660", "standard", "iso9660", ""),
    "squashfs": ("squashfs", "standard", "squashfs", ""),
    "swap": ("swap", "standard", None, ""),
    "reiserfs": ("ReiserFS", "exotique", "reiserfs", "nolog"),
    "befs": ("BeFS (BeOS/Haiku)", "exotique", "befs", ""),
    "ufs": ("UFS (BSD/Solaris)", "exotique", "ufs", "ufstype=ufs2"),
    "affs": ("Amiga OFS/FFS", "exotique", "affs", ""),
    "amiga-rdb": ("Amiga (table RDB)", "exotique", None, ""),
    "c64": ("Commodore 64 (D64/D71/D81)", "exotique", None, ""),
    "lvm2": ("LVM2 (volume physique)", "conteneur", None, ""),
    "gpt": ("Table de partitions GPT", "conteneur", None, ""),
    "mbr": ("Table de partitions MBR", "conteneur", None, ""),
}

# Systèmes lisibles par The Sleuth Kit / 7-Zip en espace utilisateur
TSK_FS = {"ext2", "ext3", "ext4", "vfat", "exfat", "ntfs", "hfsplus", "hfs", "ufs", "iso9660", "apfs"}
SEVENZIP_FS = {"ext2", "ext3", "ext4", "vfat", "exfat", "ntfs", "hfsplus", "hfs", "apfs", "iso9660",
               "squashfs", "gpt", "mbr"}
C64_SIZES = {174848: "d64", 175531: "d64", 196608: "d64", 197376: "d64", 349696: "d71", 819200: "d81"}
HEAD_SIZE = 70 * 1024     # couvre les superblocs jusqu'à 0x10040 (Btrfs)


def _at(buf, off, sig):
    return buf[off:off + len(sig)] == sig


def _u32(buf, off, endian="<"):
    if len(buf) < off + 4:
        return None
    return struct.unpack_from(endian + "I", buf, off)[0]


def detect_signature(buf, size=None, name=""):
    """Identifie le système de fichiers à partir des premiers octets (~70 Ko)."""
    if _at(buf, 1080, b"\x53\xef"):
        compat = _u32(buf, 1024 + 0x5C) or 0
        incompat = _u32(buf, 1024 + 0x60) or 0
        if incompat & (0x40 | 0x80 | 0x200):
            return "ext4"
        return "ext3" if compat & 0x4 else "ext2"
    if _at(buf, 0, b"XFSB"):
        return "xfs"
    if _at(buf, 0x10040, b"_BHRfS_M"):
        return "btrfs"
    if _at(buf, 0x8000, b"JFS1"):
        return "jfs"
    if any(_at(buf, 0x10034, s) for s in (b"ReIsErFs", b"ReIsEr2Fs", b"ReIsEr3Fs")):
        return "reiserfs"
    if _at(buf, 3, b"NTFS    "):
        return "ntfs"
    if _at(buf, 3, b"EXFAT   "):
        return "exfat"
    if _at(buf, 82, b"FAT32   ") or _at(buf, 54, b"FAT16   ") or _at(buf, 54, b"FAT12   ") or _at(buf, 54, b"FAT     "):
        return "vfat"
    if _at(buf, 1024, b"H+") or _at(buf, 1024, b"HX"):
        return "hfsplus"
    if _at(buf, 1024, b"BD"):
        return "hfs"
    if _at(buf, 32, b"NXSB"):
        return "apfs"
    if _u32(buf, 1024) == 0xF2F52010:
        return "f2fs"
    if _at(buf, 0x8001, b"CD001"):
        return "iso9660"
    if _at(buf, 0, b"hsqs"):
        return "squashfs"
    if _at(buf, 4086, b"SWAPSPACE2") or _at(buf, 4086, b"SWAP-SPACE"):
        return "swap"
    if _u32(buf, 512 + 32) == 0x42465331:
        return "befs"
    for base in (8192, 65536):
        m = _u32(buf, base + 1372)
        if m in (0x00011954, 0x19540119) or _u32(buf, base + 1372, ">") in (0x00011954, 0x19540119):
            return "ufs"
    if _at(buf, 0, b"DOS") and len(buf) > 3 and buf[3] <= 7:
        return "affs"
    if _at(buf, 0, b"RDSK"):
        return "amiga-rdb"
    if _at(buf, 536, b"LVM2 001") or _at(buf, 24 + 512, b"LVM2 001"):
        return "lvm2"
    if size in C64_SIZES or name.lower().endswith((".d64", ".d71", ".d81")):
        return "c64"
    if _at(buf, 512, b"EFI PART"):
        return "gpt"
    if _at(buf, 510, b"\x55\xaa") and any(buf[446 + 16 * i + 4] for i in range(4)):
        return "mbr"
    return None


def read_head(path, n=HEAD_SIZE):
    try:
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


def blkid_type(path, runner=None):
    if not which("blkid"):
        return None
    res = (runner or Runner())(["blkid", "-p", "-o", "export", path], timeout=30)
    for ln in res.out.splitlines():
        if ln.startswith("TYPE="):
            t = ln[5:].strip().lower()
            return {"ntfs3": "ntfs", "hfs+": "hfsplus", "lvm2_member": "lvm2", "crypto_luks": "luks",
                    "bitlocker": "bitlocker", "linux_raid_member": "raid", "zfs_member": "zfs"}.get(t, t)
    return None


def identify(path, runner=None):
    """Combine blkid (si présent) et la détection interne. Renvoie (fs, info)."""
    try:
        size = os.path.getsize(path) if os.path.isfile(path) else None
    except OSError:
        size = None
    fs = detect_signature(read_head(path), size, os.path.basename(path))
    if not fs:
        fs = blkid_type(path, runner)
    info = FS_TABLE.get(fs, (fs or "inconnu", "inconnu", None, ""))
    return fs, {"fs": fs, "label": info[0], "family": info[1], "kernel": info[2], "ro_opts": info[3]}


def plan(fs):
    """Stratégies ordonnées pour ce système de fichiers."""
    steps = []
    info = FS_TABLE.get(fs)
    if info and info[2]:
        steps.append("mount")
    if fs == "apfs":
        steps.append("apfs-fuse")
    if fs in TSK_FS:
        steps.append("tsk")
    if fs in SEVENZIP_FS:
        steps.append("7z")
    if fs == "c64":
        steps.append("c1541")
    steps.append("sector")
    return steps


def _nonempty(d):
    for _root, _dirs, files in os.walk(d):
        if files:
            return True
    return False


class Extraction:
    def __init__(self, method, root, fs, cleanup=None):
        self.method, self.root, self.fs, self.cleanup = method, root, fs, cleanup or []


def process(source, workdir, logger, mounter=None, runner=None, allow_mount=True, fs=None):
    """Applique le plan jusqu'à obtenir une arborescence lisible.

    Renvoie une ``Extraction`` (method = mount | tsk | 7z | apfs-fuse | c1541 | sector).
    Pour ``sector``, ``root`` vaut None : l'appelant passe à la lecture secteur.
    """
    runner = runner or Runner()
    if fs is None:
        fs, _info = identify(source, runner)
    label = FS_TABLE.get(fs, (fs or "inconnu",))[0]
    logger.info("fs", "système de fichiers identifié", source=source, fs=label)
    for step in plan(fs):
        target = os.path.join(workdir, "extrait-" + step)
        if step == "mount":
            if not (allow_mount and mounter and mounter.can_mount()):
                logger.warn("fs", "montage RO impossible (droits administrateur requis) : extraction", fs=label)
                continue
            mp = mounter.mount_ro(source, fs)
            if mp:
                return Extraction("mount", mp, fs, [mp])
            continue
        if step == "tsk" and which("tsk_recover"):
            os.makedirs(target, exist_ok=True)
            res = runner(["tsk_recover", "-e", source, target], timeout=6 * 3600)
            if res.ok and _nonempty(target):
                logger.ok("fs", "extraction en espace utilisateur", outil="tsk_recover", fs=label)
                return Extraction("tsk", target, fs)
            logger.warn("fs", "tsk_recover sans résultat", rc=res.rc)
        if step == "7z":
            exe = which("7z") or which("7zz") or which("7za")
            if exe:
                os.makedirs(target, exist_ok=True)
                res = runner([exe, "x", "-y", "-bd", "-o" + target, source], timeout=6 * 3600)
                if _nonempty(target):
                    logger.ok("fs", "extraction en espace utilisateur", outil="7z", fs=label, rc=res.rc)
                    return Extraction("7z", target, fs)
                logger.warn("fs", "7z sans résultat", rc=res.rc)
        if step == "apfs-fuse" and which("apfs-fuse") and mounter and mounter.can_mount():
            mp = mounter.new_mountpoint()
            res = runner(["apfs-fuse", "-o", "ro", source, mp], timeout=120)
            if res.ok:
                mounter.mounted.append(mp)
                return Extraction("apfs-fuse", mp, fs, [mp])
        if step == "c1541" and which("c1541"):
            os.makedirs(target, exist_ok=True)
            res = runner(["c1541", "-attach", os.path.abspath(source), "-extract"], timeout=300, cwd=target)
            if _nonempty(target):
                logger.ok("fs", "disquette Commodore extraite", outil="c1541")
                return Extraction("c1541", target, fs)
        if step == "sector":
            logger.warn("fs", "aucune lecture structurée : bascule en lecture secteur + .map", fs=label)
            return Extraction("sector", None, fs)
    return Extraction("sector", None, fs)
