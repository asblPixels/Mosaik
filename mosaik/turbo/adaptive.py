"""Performance adaptative : nombre de workers selon le CPU, la RAM et le support.

Pleine vitesse sur NVMe / SSD local, cadence maîtrisée sur clé USB lente,
disque mécanique ou partage réseau (évite les timeouts d'entrées/sorties).
"""
import os

NETWORK_FS = ("cifs", "smb3", "smbfs", "nfs", "nfs4", "fuse.sshfs", "sshfs", "9p", "davfs", "fuse.rclone")


def _mounts():
    try:
        with open("/proc/mounts", encoding="utf-8") as f:
            return [ln.split()[:3] for ln in f if len(ln.split()) >= 3]
    except OSError:
        return []


def _fs_of(path):
    path = os.path.realpath(path)
    best, fstype = "", ""
    for _dev, mnt, fs in _mounts():
        mnt = mnt.replace("\\040", " ")
        if (path == mnt or path.startswith(mnt.rstrip("/") + "/")) and len(mnt) > len(best):
            best, fstype = mnt, fs
    return fstype


def _sys_block_of(path):
    """Renvoie le dossier /sys/block/<disque> correspondant au chemin."""
    try:
        st = os.stat(path)
        dev = st.st_rdev if os.path.exists(path) and path.startswith("/dev/") else st.st_dev
        link = os.path.realpath("/sys/dev/block/%d:%d" % (os.major(dev), os.minor(dev)))
    except (OSError, AttributeError):
        return None
    if not os.path.isdir(link):
        return None
    if not os.path.exists(os.path.join(link, "queue")):      # partition -> disque parent
        link = os.path.dirname(link)
    return link


def media_kind(path):
    """'network' | 'nvme' | 'ssd' | 'usb' | 'hdd' | 'unknown'."""
    if os.name == "nt":
        return "unknown"
    if _fs_of(path) in NETWORK_FS:
        return "network"
    sysblk = _sys_block_of(path)
    if not sysblk:
        return "unknown"
    name = os.path.basename(sysblk)
    if "/usb" in sysblk:
        return "usb"
    try:
        if open(os.path.join(sysblk, "removable")).read().strip() == "1":
            return "usb"
    except OSError:
        pass
    if name.startswith("nvme"):
        return "nvme"
    try:
        rot = open(os.path.join(sysblk, "queue", "rotational")).read().strip()
        return "hdd" if rot == "1" else "ssd"
    except OSError:
        return "unknown"


def available_ram():
    try:
        with open("/proc/meminfo") as f:
            for ln in f:
                if ln.startswith("MemAvailable:"):
                    return int(ln.split()[1]) * 1024
    except OSError:
        pass
    return None


def recommend(path, cpu=None, ram=None, kind=None):
    """Renvoie un dict {kind, workers, chunk, timeout} adapté au support."""
    cpu = cpu or os.cpu_count() or 2
    kind = kind or media_kind(path)
    ram = available_ram() if ram is None else ram
    table = {
        "nvme": (min(32, cpu * 2), 8 << 20, 30),
        "ssd": (min(16, cpu), 4 << 20, 30),
        "unknown": (min(8, max(2, cpu // 2)), 2 << 20, 60),
        "hdd": (2, 4 << 20, 60),
        "usb": (2, 1 << 20, 120),
        "network": (4, 1 << 20, 180),
    }
    workers, chunk, timeout = table.get(kind, table["unknown"])
    if ram is not None and ram < (1 << 30):
        workers = min(workers, 2)
        chunk = min(chunk, 1 << 20)
    return {"kind": kind, "workers": max(1, workers), "chunk": chunk, "timeout": timeout, "cpu": cpu}
