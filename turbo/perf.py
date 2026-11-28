"""Performance adaptative : nombre de tâches parallèles selon la machine et le support.

Pleine vitesse sur NVMe / SSD local, cadence maîtrisée sur clé USB lente,
disque mécanique ou partage réseau (pour éviter les délais d'E/S dépassés).
"""
import os
import re

NETWORK_FS = {"cifs", "smb3", "smbfs", "nfs", "nfs4", "fuse.sshfs", "9p", "afs", "davfs"}


def ram_go():
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3
    except (ValueError, OSError, AttributeError):
        pass
    try:  # Windows
        import ctypes

        class MEM(ctypes.Structure):
            _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("avail", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                        ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
        m = MEM()
        m.l = ctypes.sizeof(MEM)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.total / 1024 ** 3
    except Exception:
        return 4.0


def _mount_of(path):
    """(périphérique, type de FS) du point de montage contenant path (Linux)."""
    best = ("", "", "")
    try:
        real = os.path.realpath(path)
        with open("/proc/mounts", encoding="utf-8") as fh:
            for line in fh:
                dev, mnt, fs = line.split()[:3]
                mnt = mnt.replace("\\040", " ")
                if (real == mnt or real.startswith(mnt.rstrip("/") + "/")) and len(mnt) > len(best[1]):
                    best = (dev, mnt, fs)
    except OSError:
        pass
    return best[0], best[2]


def _block_name(dev):
    name = os.path.basename(os.path.realpath(dev)) if dev else ""
    m = re.match(r"^(nvme\d+n\d+|mmcblk\d+|[a-z]+)", name)
    return m.group(1) if m else name


def media_kind(path):
    """'reseau', 'nvme', 'ssd', 'usb', 'hdd' ou 'inconnu'."""
    if os.name == "nt":
        return "inconnu"
    dev, fs = (path, "") if path.startswith("/dev/") else _mount_of(path)
    if fs in NETWORK_FS or path.startswith(("//", "smb://", "nfs://", "sftp://")):
        return "reseau"
    blk = _block_name(dev)
    if not blk:
        return "inconnu"
    sysd = "/sys/block/%s" % blk
    try:
        if "usb" in os.path.realpath(sysd):
            return "usb"
        if blk.startswith("nvme"):
            return "nvme"
        with open(sysd + "/queue/rotational") as fh:
            return "hdd" if fh.read().strip() == "1" else "ssd"
    except OSError:
        return "inconnu"


def plan(source, dest=None):
    """Nombre de tâches parallèles et taille de bloc recommandés."""
    cpu = os.cpu_count() or 2
    ram = ram_go()
    kinds = [media_kind(source)] + ([media_kind(dest)] if dest else [])
    slowest = "reseau" if "reseau" in kinds else "usb" if "usb" in kinds else "hdd" if "hdd" in kinds else kinds[0]
    # Disque mécanique et clé USB : lecture séquentielle (une seule tâche). Mesuré sur
    # 15 000 fichiers : 1 tâche ≈ 4,2 s, 2 tâches ≈ 7,8 s (allers-retours de la tête).
    workers = {"nvme": cpu * 2, "ssd": cpu, "inconnu": max(2, cpu // 2), "hdd": 1, "usb": 1, "reseau": 2}[slowest]
    workers = max(1, min(workers, 32, int(ram * 2) or 1))
    chunk = {"nvme": 16, "ssd": 8, "inconnu": 4, "hdd": 4, "usb": 1, "reseau": 1}[slowest] * 1024 * 1024
    # Écritures simultanées vers la destination : plusieurs flux d'écriture se gênent
    # sur un disque (mesuré : 4 copies parallèles 3x plus lentes qu'une seule sur
    # ext4 virtualisé) ; seuls les SSD encaissent des écritures parallèles.
    dest_kind = kinds[-1] if dest else slowest
    writes = {"nvme": 4, "ssd": 2}.get(dest_kind, 1)
    return {"workers": workers, "chunk": chunk, "support": slowest, "cpu": cpu, "ram_go": round(ram, 1),
            "writes": writes}
