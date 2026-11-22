"""Vérification et réparation contrôlées (timeout) des systèmes de fichiers.

Par défaut : vérification seule, sans écriture (``-n`` / ``--readonly``).
La réparation n'est autorisée que sur une COPIE (image produite par Mosaïk),
jamais sur la source d'origine.
"""
import time

from .syscmd import Runner, which

# fs -> (commande de vérification sans écriture, commande de réparation)
TOOLS = {
    "ext2": (["e2fsck", "-n", "-f"], ["e2fsck", "-p", "-f"]),
    "ext3": (["e2fsck", "-n", "-f"], ["e2fsck", "-p", "-f"]),
    "ext4": (["e2fsck", "-n", "-f"], ["e2fsck", "-p", "-f"]),
    "jfs": (["jfs_fsck", "-n"], ["jfs_fsck", "-a"]),
    "xfs": (["xfs_repair", "-n"], ["xfs_repair"]),
    "ntfs": (["ntfsfix", "-n"], ["ntfsfix"]),
    "vfat": (["fsck.fat", "-n"], ["fsck.fat", "-a"]),
    "exfat": (["fsck.exfat", "-n"], ["fsck.exfat", "-y"]),
    "btrfs": (["btrfs", "check", "--readonly"], ["btrfs", "check", "--repair"]),
    "reiserfs": (["reiserfsck", "--check", "-y"], ["reiserfsck", "--fix-fixable", "-y"]),
    "hfsplus": (["fsck.hfsplus", "-n"], ["fsck.hfsplus", "-y"]),
    "f2fs": (["fsck.f2fs", "--dry-run"], ["fsck.f2fs", "-a"]),
}


class RepairResult:
    def __init__(self, fs, target, status, action, rc, duration, detail=""):
        self.fs, self.target, self.status, self.action = fs, target, status, action
        self.rc, self.duration, self.detail = rc, duration, detail

    def as_dict(self):
        return dict(fs=self.fs, target=self.target, status=self.status, action=self.action,
                    rc=self.rc, duration=round(self.duration, 2), detail=self.detail)


def command(fs, target, repair=False):
    if fs not in TOOLS:
        return None
    base = TOOLS[fs][1 if repair else 0]
    return list(base) + [target]


def check(fs, target, logger, repair=False, is_copy=False, timeout=1800, runner=None):
    """Lance la vérification (ou la réparation si ``repair`` ET ``is_copy``)."""
    runner = runner or Runner()
    if repair and not is_copy:
        logger.warn("repair", "réparation refusée sur la source d'origine : vérification seule", cible=target)
        repair = False
    cmd = command(fs, target, repair)
    if not cmd:
        return RepairResult(fs, target, "SKIP", "aucun outil", None, 0.0)
    if not which(cmd[0]):
        logger.warn("repair", "outil de vérification absent", outil=cmd[0], fs=fs)
        return RepairResult(fs, target, "WARN", "outil absent", 127, 0.0, cmd[0])
    t0 = time.time()
    res = runner(cmd, timeout=timeout)
    dur = time.time() - t0
    action = "réparation" if repair else "vérification"
    if res.timed_out:
        logger.err("repair", "délai dépassé", outil=cmd[0], fs=fs, s=dur)
        return RepairResult(fs, target, "ERR", action, -1, dur, "timeout")
    # Codes fsck : 0 = propre, 1 = corrigé, 4 = erreurs non corrigées
    if res.rc == 0:
        logger.ok("repair", "système de fichiers cohérent", outil=cmd[0], fs=fs, s=dur)
        status = "OK"
    elif repair and res.rc in (1, 2):
        logger.fix("repair", "erreurs corrigées sur la copie", outil=cmd[0], fs=fs, rc=res.rc, s=dur)
        status = "FIX"
    else:
        logger.warn("repair", "incohérences détectées", outil=cmd[0], fs=fs, rc=res.rc, s=dur)
        status = "WARN"
    return RepairResult(fs, target, status, action, res.rc, dur, res.tail(200))
