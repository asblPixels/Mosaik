#!/usr/bin/env python3
"""Tests de turbo/mounter.py : commandes exactes via un exécuteur simulé (aucun vrai montage)."""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from turbo import mounter  # noqa: E402
from turbo.dense_logger import DenseLogger  # noqa: E402


class Fake:
    """Exécuteur simulé : réponses selon le début de la commande."""

    def __init__(self, rules):
        self.rules = rules  # liste de (préfixe, (rc, out, err)) ; le premier qui correspond gagne
        self.calls = []

    def __call__(self, cmd, timeout=60, input_text=None):
        assert timeout and timeout > 0
        self.calls.append((list(cmd), input_text))
        for prefix, resp in self.rules:
            if cmd[:len(prefix)] == prefix:
                if callable(resp):
                    return resp(cmd, input_text)
                return resp
        return (1, "", "inconnu")

    def cmds(self, first=None):
        return [c for c, _ in self.calls if first is None or c[0] == first]


def setup(rules, which=True):
    fake = Fake(rules)
    mounter._run = fake
    mounter._which = (lambda n: "/usr/bin/" + n) if which is True else which
    mounter._is_windows = lambda: False
    return fake


NOT_MOUNTED = (["findmnt"], (1, "", ""))
log = DenseLogger("TEST")

# ext4 : ro,noload
f = setup([NOT_MOUNTED, (["blkid"], (0, "ext4\n", "")), (["mount"], (0, "", ""))])
r = mounter.mount_ro("/dev/sdb1", logger=log)
assert r.ok and r.method == "mount" and r.fstype == "ext4", r
m = f.cmds("mount")[0]
assert m == ["mount", "-t", "ext4", "-o", "ro,noload", "/dev/sdb1", r.path], m
assert os.path.basename(r.path).startswith("mosaik-ro-") and os.path.isdir(r.path)
# nettoyage : umount puis suppression du dossier
f.calls.clear()
f.rules.insert(0, (["umount"], (0, "", "")))
assert r.cleanup()
assert f.cmds() == [["umount", r.path]], f.cmds()
assert not os.path.exists(r.path)
assert r.cleanup()  # idempotent
assert len(f.cmds()) == 1

# xfs : ro,norecovery (type fourni)
f = setup([NOT_MOUNTED, (["mount"], (0, "", ""))])
r = mounter.mount_ro("/dev/sdc1", fstype="xfs")
assert f.cmds("mount")[0][:5] == ["mount", "-t", "xfs", "-o", "ro,norecovery"]
r.cleanup()

# ntfs : ntfs3 refusé → ntfs-3g
f = setup([NOT_MOUNTED, (["mount", "-t", "ntfs3"], (32, "", "unknown filesystem type")),
           (["mount", "-t", "ntfs-3g"], (0, "", ""))])
r = mounter.mount_ro("/dev/sdd1", fstype="ntfs", logger=log)
assert r.ok and r.fstype == "ntfs-3g"
ms = f.cmds("mount")
assert [c[:5] for c in ms] == [["mount", "-t", "ntfs3", "-o", "ro"], ["mount", "-t", "ntfs-3g", "-o", "ro"]]
r.cleanup()

# ntfs : tout échoue → dossier supprimé, ok False
f = setup([NOT_MOUNTED, (["mount"], (32, "", "bad superblock"))])
r = mounter.mount_ro("/dev/sdd1", fstype="ntfs")
assert not r.ok and "bad superblock" in r.reason
assert not os.path.exists(f.cmds("mount")[0][-1])

# ufs : ufs2 puis ufs1
f = setup([NOT_MOUNTED, (["mount"], (32, "", "x"))])
mounter.mount_ro("/dev/sde1", fstype="ufs")
assert [c[4] for c in f.cmds("mount")] == ["ro,ufstype=ufs2", "ro,ufstype=ufs1"]

# déjà monté
f = setup([(["findmnt"], (0, "/media/usb\n", ""))])
r = mounter.mount_ro("/dev/sdf1")
assert r.ok and r.method == "deja_monte" and r.path == "/media/usb"
f.calls.clear()
assert r.cleanup() and f.calls == []  # rien à faire

# image disque : boucle lecture seule, puis montage, nettoyage umount → losetup -d → rmdir
tmp = tempfile.mkdtemp()
img = os.path.join(tmp, "disque.img")
open(img, "wb").write(b"\0" * 4096)
f = setup([(["losetup", "-j"], (0, "", "")), (["losetup", "--find"], (0, "/dev/loop7\n", "")),
           NOT_MOUNTED, (["blkid"], (0, "vfat\n", "")), (["mount"], (0, "", "")),
           (["umount"], (0, "", "")), (["losetup", "-d"], (0, "", ""))])
r = mounter.mount_ro(img, logger=log)
assert r.ok and r.method == "loop" and r.loop == "/dev/loop7", r
assert ["losetup", "--find", "--show", "--read-only", "--partscan", img] in f.cmds()
assert ["mount", "-t", "vfat", "-o", "ro", "/dev/loop7", r.path] in f.cmds()
f.calls.clear()
r.cleanup()
assert f.cmds() == [["umount", r.path], ["losetup", "-d", "/dev/loop7"]], f.cmds()
assert not os.path.exists(r.path)

# image partitionnée : liste des partitions
parts = {"blockdevices": [{"name": "loop7", "path": "/dev/loop7", "size": 8192, "type": "loop", "children": [
    {"name": "loop7p1", "path": "/dev/loop7p1", "size": 4096, "type": "part", "fstype": "ext4", "label": "A"},
    {"name": "loop7p2", "path": "/dev/loop7p2", "size": 4096, "type": "part", "fstype": "ntfs", "label": None}]}]}
f = setup([(["losetup", "-j"], (0, "", "")), (["losetup", "--find"], (0, "/dev/loop7\n", "")),
           (["blkid"], (2, "", "")), (["lsblk"], (0, json.dumps(parts), "")), (["losetup", "-d"], (0, "", ""))])
r = mounter.mount_ro(img)
assert not r.ok and r.reason == "image partitionnée" and [p["path"] for p in r.partitions] == [
    "/dev/loop7p1", "/dev/loop7p2"]
assert mounter.list_partitions("/dev/loop7")[1]["fstype"] == "ntfs"
f.calls.clear()
r.cleanup()
assert f.cmds() == [["losetup", "-d", "/dev/loop7"]]

# image déjà montée
f = setup([(["losetup", "-j"], (0, "/dev/loop3: []: (%s)\n" % img, "")),
           (["findmnt"], (0, "/mnt/img\n", ""))])
r = mounter.mount_ro(img)
assert r.ok and r.method == "deja_monte" and r.path == "/mnt/img"

# détection des sources
tree = {"blockdevices": [{"name": "sda", "path": "/dev/sda", "size": "500107862016", "type": "disk", "fstype": None,
                          "ro": False, "rota": "0", "tran": "nvme", "rm": "0", "children": [
                              {"name": "sda1", "path": "/dev/sda1", "size": 1000, "type": "part", "fstype": None,
                               "ro": "1", "rota": False, "tran": None, "rm": True}]}]}
f = setup([(["lsblk"], (0, json.dumps(tree), "")), (["blkid", "-o", "export"], (0, "TYPE=exfat\nUUID=1\n", ""))])
src = mounter.detect_sources(logger=log)
assert [s["path"] for s in src] == ["/dev/sda", "/dev/sda1"]
assert src[0]["size"] == 500107862016 and src[0]["transport"] == "nvme" and not src[0]["rotational"]
assert src[1]["fstype"] == "exfat" and src[1]["ro"] and src[1]["removable"]
assert f.cmds("lsblk")[0][1:] == ["-J", "-b", "-o", "NAME,PATH,SIZE,TYPE,FSTYPE,LABEL,UUID,MOUNTPOINT,RO,ROTA,TRAN,RM"]

# LVM : --readonly refusé → activation simple avec WARN
f = setup([(["vgscan"], (0, "", "")), (["vgchange", "-ay", "--readonly"], (3, "", "option inconnue")),
           (["vgchange", "-ay"], (0, "", "")), (["lvs"], (0, "  /dev/vg0/home\n  /dev/vg0/root\n", ""))])
log2 = DenseLogger("TEST")
assert mounter.activate_lvm(logger=log2) == ["/dev/vg0/home", "/dev/vg0/root"]
assert f.cmds()[0] == ["vgscan", "--mknodes"] and log2.counters["WARN"] == 1

# réseau CIFS avec identifiants : fichier 0600 supprimé, mot de passe jamais dans argv
seen = {}


def cifs_ok(cmd, stdin):
    cred = [o for o in cmd[4].split(",") if o.startswith("credentials=")][0].split("=", 1)[1]
    seen["cred"] = cred
    seen["mode"] = os.stat(cred).st_mode & 0o777
    seen["content"] = open(cred).read()
    return (0, "", "")


f = setup([(["mount", "-t", "cifs"], cifs_ok)])
r = mounter.mount_network("smb://nas/photos", user="MAISON\\marie", password="S3cret!", logger=log)
assert r.ok and r.method == "reseau" and r.fstype == "cifs"
c = f.cmds("mount")[0]
assert c[:4] == ["mount", "-t", "cifs", "-o"] and c[4].startswith("ro,vers=3.0,credentials=") and c[5] == "//nas/photos"
assert (os.name == "nt" or seen["mode"] == 0o600) and "password=S3cret!" in seen["content"] and "domain=MAISON" in seen["content"]  # droits Unix absents sous Windows
assert not os.path.exists(seen["cred"])
assert all("S3cret!" not in " ".join(cmd) for cmd, _ in f.calls)
f.rules.insert(0, (["umount"], (0, "", "")))
r.cleanup()

# CIFS : refus → fichier quand même supprimé, versions 3.0/2.1/1.0
f = setup([(["mount", "-t", "cifs"], (13, "", "Permission denied"))])
r = mounter.mount_network("//nas/docs", user="u", password="pw")
assert not r.ok and "Permission denied" in r.reason
assert [c[4].split(",")[1] for c in f.cmds("mount")] == ["vers=3.0", "vers=2.1", "vers=1.0"]
creds = [o.split("=", 1)[1] for o in f.cmds("mount")[0][4].split(",") if o.startswith("credentials=")]
assert creds and not os.path.exists(creds[0])

# CIFS invité
f = setup([(["mount"], (0, "", ""))])
mounter.mount_network("//nas/public")
assert f.cmds("mount")[0][4] == "ro,vers=3.0,guest"

# NFS (deux syntaxes)
for url, tgt in (("nfs://srv/export/data", "srv:/export/data"), ("srv:/export/data", "srv:/export/data")):
    f = setup([(["mount"], (0, "", ""))])
    r = mounter.mount_network(url)
    assert f.cmds("mount")[0][:6] == ["mount", "-t", "nfs", "-o", "ro,soft,timeo=100", tgt], f.cmds()
    os.rmdir(r.path)

# SFTP : mot de passe par stdin
f = setup([(["sshfs"], (0, "", ""))])
r = mounter.mount_network("sftp://paul@serveur:2222/home/paul", password="pa ss")
cmd, stdin = f.calls[0]
assert cmd == ["sshfs", "paul@serveur:/home/paul", r.path, "-o", "ro,reconnect", "-p", "2222", "-o",
               "password_stdin"], cmd
assert stdin == "pa ss\n" and "pa ss" not in " ".join(cmd)
f.rules.insert(0, (["fusermount"], (0, "", "")))
r.cleanup()
assert f.cmds()[-1] == ["fusermount", "-u", r.path]

# client absent
setup([], which=lambda n: None)
r = mounter.mount_network("sftp://h/x")
assert not r.ok and "sshfs" in r.reason
r = mounter.mount_network("//nas/x")
assert not r.ok and "cifs-utils" in r.reason
r = mounter.mount_network("ftp://h/x")
assert not r.ok and "non reconnue" in r.reason

# Windows
f = setup([])
mounter._is_windows = lambda: True
log3 = DenseLogger("TEST")
assert mounter.detect_sources(logger=log3) == [] and log3.counters["INFO"] == 1
r = mounter.mount_ro("D:\\image.img")
assert not r.ok and "Windows" in r.reason
assert not mounter.mount_network("//nas/x").ok and mounter.activate_lvm() == []
assert f.calls == []

print("OK")
