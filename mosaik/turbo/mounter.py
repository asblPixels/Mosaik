"""Détection et montage sécurisé des sources, en lecture seule (RO) par défaut.

Supports locaux (/dev/…), images (.img, .dd, .raw, .iso…) via loop RO avec
partitions, volumes LVM, partages réseau SMB/CIFS, NFS et SFTP (SSHFS).
Chaque montage est suivi et démonté à la fin (``unmount_all``).
"""
import json
import os
import re
import stat
import tempfile
import urllib.parse

from .fs_universal import FS_TABLE
from .syscmd import Runner, which

IMAGE_EXT = (".img", ".dd", ".raw", ".iso", ".bin", ".001", ".dmg", ".hdd", ".d64", ".d71", ".d81", ".adf")
NETWORK_SCHEMES = ("smb", "cifs", "nfs", "sftp", "ssh")


def is_root():
    return hasattr(os, "geteuid") and os.geteuid() == 0


def source_kind(src):
    """'network' | 'directory' | 'device' | 'image' | 'missing'."""
    scheme = urllib.parse.urlparse(src).scheme.lower()
    if scheme in NETWORK_SCHEMES:
        return "network"
    if src.startswith("//") or src.startswith("\\\\"):
        return "network"
    if os.path.isdir(src):
        return "directory"
    try:
        st = os.stat(src)
    except OSError:
        return "missing"
    if stat.S_ISBLK(st.st_mode):
        return "device"
    return "image"


def mount_options(fs, ro=True, extra=""):
    opts = ["ro" if ro else "rw"]
    if fs in FS_TABLE and ro and FS_TABLE[fs][3]:
        opts += FS_TABLE[fs][3].split(",")
    if fs in ("vfat", "exfat", "ntfs", "hfsplus", "hfs", "affs", "iso9660"):
        opts.append("noexec")
    opts += ["nodev", "nosuid"]
    if extra:
        opts += [o for o in extra.split(",") if o]
    seen, out = set(), []
    for o in opts:
        if o not in seen:
            seen.add(o)
            out.append(o)
    return ",".join(out)


def mount_cmd(source, mountpoint, fs=None, ro=True, extra=""):
    kernel = FS_TABLE.get(fs, (None, None, fs, ""))[2] if fs else None
    cmd = ["mount"]
    if kernel:
        cmd += ["-t", kernel]
    return cmd + ["-o", mount_options(fs, ro, extra), source, mountpoint]


def parse_network(url):
    """smb://user@hôte/partage/chemin, nfs://hôte/export, sftp://user@hôte:22/chemin."""
    if url.startswith(("//", "\\\\")):
        url = "smb:" + url.replace("\\", "/")
    u = urllib.parse.urlparse(url)
    scheme = {"cifs": "smb", "ssh": "sftp"}.get(u.scheme.lower(), u.scheme.lower())
    return {"scheme": scheme, "host": u.hostname or "", "port": u.port,
            "user": urllib.parse.unquote(u.username or ""),
            "password": urllib.parse.unquote(u.password or ""),
            "path": urllib.parse.unquote(u.path or "/")}


def network_cmd(net, mountpoint, ro=True, creds_file=None):
    mode = "ro" if ro else "rw"
    if net["scheme"] == "smb":
        parts = net["path"].strip("/").split("/", 1)
        unc = "//%s/%s" % (net["host"], parts[0])
        opts = [mode, "nodev", "nosuid", "noexec"]
        opts.append("credentials=%s" % creds_file if creds_file else "guest")
        return ["mount", "-t", "cifs", unc, mountpoint, "-o", ",".join(opts)], (parts[1] if len(parts) > 1 else "")
    if net["scheme"] == "nfs":
        return ["mount", "-t", "nfs", "-o", mode + ",nodev,nosuid,noexec,soft,timeo=150,retrans=3",
                "%s:%s" % (net["host"], net["path"]), mountpoint], ""
    if net["scheme"] == "sftp":
        who = ("%s@" % net["user"] if net["user"] else "") + net["host"]
        cmd = ["sshfs", "-o", mode + ",reconnect,ServerAliveInterval=15"]
        if net["port"]:
            cmd += ["-p", str(net["port"])]
        return cmd + ["%s:%s" % (who, net["path"]), mountpoint], ""
    raise ValueError("protocole non pris en charge : %s" % net["scheme"])


def lsblk(runner=None):
    if not which("lsblk"):
        return []
    res = (runner or Runner())(["lsblk", "-J", "-b", "-o", "NAME,PATH,SIZE,TYPE,FSTYPE,LABEL,MOUNTPOINT,RM,TRAN,RO"],
                               timeout=15)
    try:
        return json.loads(res.out or "{}").get("blockdevices", [])
    except ValueError:
        return []


class Mounter:
    def __init__(self, logger, runner=None, base=None, ro=True):
        self.log = logger
        self.run = runner or Runner()
        self.base = base or tempfile.mkdtemp(prefix="mosaik-mnt-")
        self.ro = ro
        self.mounted = []       # points de montage (ordre de montage)
        self.loops = []         # périphériques loop
        self.vgs = []           # groupes LVM activés
        self._tmpfiles = []

    def can_mount(self):
        return is_root() and bool(which("mount"))

    def new_mountpoint(self):
        p = os.path.join(self.base, "m%02d" % (len(self.mounted) + len(self._tmpfiles) + 1))
        while os.path.exists(p) and os.listdir(p):
            p += "_"
        os.makedirs(p, exist_ok=True)
        return p

    # ── images ──
    def attach_image(self, image):
        """losetup RO avec analyse des partitions. Renvoie (loop, [partitions])."""
        if not (self.can_mount() and which("losetup")):
            return None, []
        res = self.run(["losetup", "--find", "--show", "--read-only", "--partscan", image], timeout=60)
        if not res.ok:
            self.log.warn("mount", "image non attachée", image=image, rc=res.rc)
            return None, []
        loop = res.out.strip()
        self.loops.append(loop)
        parts = sorted(p for p in (os.path.join("/dev", n) for n in os.listdir("/dev"))
                       if re.match(re.escape(loop) + r"p\d+$", p))
        self.log.ok("mount", "image attachée en lecture seule", image=os.path.basename(image),
                    loop=loop, partitions=len(parts))
        return loop, parts

    # ── LVM ──
    def activate_lvm(self, pv):
        if not (self.can_mount() and which("pvs")):
            return []
        res = self.run(["pvs", "--noheadings", "-o", "vg_name", pv], timeout=60)
        vg = res.out.strip()
        if not vg:
            return []
        self.run(["vgchange", "-ay", vg], timeout=120)
        self.vgs.append(vg)
        lvs = self.run(["lvs", "--noheadings", "-o", "lv_path", vg], timeout=60).out.split()
        self.log.ok("mount", "volumes LVM activés", vg=vg, lv=len(lvs))
        return lvs

    # ── montage ──
    def mount_ro(self, source, fs=None, extra=""):
        mp = self.new_mountpoint()
        res = self.run(mount_cmd(source, mp, fs, self.ro, extra), timeout=120)
        if not res.ok and fs == "ntfs" and which("ntfs-3g"):
            res = self.run(["ntfs-3g", "-o", "ro,nodev,nosuid,noexec", source, mp], timeout=120)
        if not res.ok and fs == "ufs":
            res = self.run(mount_cmd(source, mp, fs, self.ro, "ufstype=44bsd"), timeout=120)
        if res.ok:
            self.mounted.append(mp)
            self.log.ok("mount", "montage en lecture seule", source=source, fs=fs or "auto", ro="oui")
            return mp
        self.log.warn("mount", "échec du montage RO", source=source, fs=fs or "auto", rc=res.rc)
        try:
            os.rmdir(mp)
        except OSError:
            pass
        return None

    def mount_network(self, url, username=None, password=None):
        net = parse_network(url)
        if username:
            net["user"] = username
        if password:
            net["password"] = password
        mp = self.new_mountpoint()
        creds = None
        if net["scheme"] == "smb" and (net["user"] or net["password"]):
            fd, creds = tempfile.mkstemp(prefix="mosaik-cred-")
            os.chmod(creds, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write("username=%s\npassword=%s\n" % (net["user"], net["password"]))
            self._tmpfiles.append(creds)
        cmd, sub = network_cmd(net, mp, self.ro, creds)
        res = self.run(cmd, timeout=120)
        self._wipe_creds()
        if not res.ok:
            self.log.err("mount", "partage réseau inaccessible", protocole=net["scheme"], hote=net["host"], rc=res.rc)
            return None
        self.mounted.append(mp)
        self.log.ok("mount", "partage réseau monté", protocole=net["scheme"], hote=net["host"],
                    ro="oui" if self.ro else "non")
        return os.path.join(mp, sub) if sub else mp

    def _wipe_creds(self):
        for p in self._tmpfiles:
            try:
                os.remove(p)
            except OSError:
                pass
        self._tmpfiles = []

    def unmount_all(self):
        for mp in reversed(self.mounted):
            res = self.run(["umount", mp], timeout=120)
            if not res.ok and which("fusermount"):
                self.run(["fusermount", "-u", mp], timeout=60)
            try:
                os.rmdir(mp)
            except OSError:
                pass
        self.mounted = []
        for vg in self.vgs:
            self.run(["vgchange", "-an", vg], timeout=120)
        self.vgs = []
        for loop in self.loops:
            self.run(["losetup", "-d", loop], timeout=60)
        self.loops = []
        self._wipe_creds()
