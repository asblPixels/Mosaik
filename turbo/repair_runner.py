"""Exécution encadrée des outils de vérification / réparation de systèmes de fichiers.

Par défaut, seule la vérification (sans modification) est lancée. Une réparation
directe sur un périphérique bloc est refusée sauf autorisation explicite :
il faut réparer une COPIE (image) du disque, jamais l'original.
"""
import os
import shutil
import stat
import subprocess
import time

_FAT = (["fsck.fat", "-n"], ["fsck.fat", "-a"])
_EXT = (["e2fsck", "-n", "-f"], ["e2fsck", "-p", "-f"])

# type de FS -> (commande de vérification sans modification, commande de réparation ou None)
TOOLS = {
    "ext2": _EXT, "ext3": _EXT, "ext4": _EXT,
    "xfs": (["xfs_repair", "-n"], ["xfs_repair"]),
    "ntfs": (["ntfsfix", "--no-action"], ["ntfsfix"]),
    "vfat": _FAT, "fat": _FAT, "fat12": _FAT, "fat16": _FAT, "fat32": _FAT, "msdos": _FAT,
    "exfat": (["fsck.exfat", "-n"], ["fsck.exfat", "-y"]),
    "jfs": (["jfs_fsck", "-n"], ["jfs_fsck", "-a"]),
    "btrfs": (["btrfs", "check", "--readonly"], None),
    "hfsplus": (["fsck.hfsplus", "-n"], ["fsck.hfsplus", "-y"]),
    "reiserfs": (["reiserfsck", "--check"], None),
}


def _interpret(tool, code, repair):
    """Traduit le code retour en statut : 'propre', 'erreurs' ou 'repare'."""
    if code == 0:
        return "propre"
    if tool == "e2fsck":
        if code & 4 or code & 8:
            return "erreurs"
        return "repare" if (code & 1 or code & 2) else "erreurs"
    if tool in ("fsck.fat", "fsck.exfat", "jfs_fsck", "fsck.hfsplus") and repair and code == 1:
        return "repare"
    return "erreurs"


def is_block_device(target):
    """Vrai si la cible est un périphérique bloc (ou un disque brut Windows \\\\.\\...)."""
    if str(target).startswith("\\\\.\\"):
        return True
    try:
        return stat.S_ISBLK(os.stat(target).st_mode)
    except OSError:
        return False


def check(target, fstype, repair=False, allow_device_repair=False, timeout=600, logger=None):
    """Vérifie (ou répare si repair=True) le système de fichiers de `target`.

    Retourne dict(tool, cmd, returncode, status, output_tail) ;
    status ∈ propre, erreurs, repare, indisponible, delai_depasse, refuse.
    """
    fstype = (fstype or "").lower()
    res = {"tool": None, "cmd": None, "returncode": None, "status": "indisponible", "output_tail": ""}

    def log(status, msg, **m):
        if logger:
            logger.log(status, "REPAIR", msg, cible=target, fs=fstype, outil=res["tool"],
                       statut=res["status"], code=res["returncode"], **m)
        return res

    entry = TOOLS.get(fstype)
    base = entry and (entry[1] if repair else entry[0])
    if not base:
        res["output_tail"] = ("Aucune réparation automatique pour ce système de fichiers" if entry
                              else "Système de fichiers non pris en charge")
        return log("WARN", res["output_tail"])
    res["tool"] = base[0]
    res["cmd"] = base + [str(target)]
    if repair and is_block_device(target) and not allow_device_repair:
        res["status"] = "refuse"
        res["output_tail"] = "Réparation refusée sur un périphérique : réparez une copie (image) du disque"
        return log("WARN", "réparation refusée sur périphérique, travailler sur une image")
    exe = shutil.which(base[0])
    if not exe:
        res["output_tail"] = "Outil %s non installé" % base[0]
        return log("WARN", "outil non installé")
    t0 = time.time()
    try:
        p = subprocess.run([exe] + res["cmd"][1:], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL, timeout=timeout)
        res["returncode"] = p.returncode
        out = p.stdout
        res["status"] = _interpret(base[0], p.returncode, repair)
    except subprocess.TimeoutExpired as e:
        out = e.output or b""
        res["status"] = "delai_depasse"
    except OSError as e:
        out = str(e).encode()
        res["status"] = "indisponible"
    res["output_tail"] = "\n".join(out.decode("utf-8", "replace").splitlines()[-20:])
    level = {"propre": "OK", "repare": "FIX", "erreurs": "WARN"}.get(res["status"], "ERR")
    return log(level, "réparation" if repair else "vérification", duree_s=round(time.time() - t0, 2))
