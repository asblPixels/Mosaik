#!/usr/bin/env python3
"""Tests de turbo/fs_universal.py : ordre de la chaîne d'accès et lecteur .d64 réel."""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from turbo import crypto_lock, fs_universal as fsu, mounter  # noqa: E402
from turbo.dense_logger import DenseLogger  # noqa: E402


class MR:
    def __init__(self, ok, path=None, reason=""):
        self.ok, self.path, self.reason, self.method, self.fstype, self.loop = ok, path, reason, "mount", None, None
        self.cleaned = False

    def cleanup(self):
        self.cleaned = True
        return True


class UR:
    def __init__(self, ok, status, mapped=None):
        self.ok, self.status, self.mapped_path, self.reason = ok, status, mapped, status
        self.locked = False

    def lock(self):
        self.locked = True
        return True


order = []


def setup(crypt=None, unlock=None, fstype="ext4", mount_ok=False, tools=("tsk_recover", "7z"), run=None):
    order.clear()
    crypto_lock.detect = lambda src, logger=None, **k: (order.append("detect"), crypt)[1]
    crypto_lock.unlock_ro = lambda src, kind, **k: (order.append(("unlock", k.get("key"))), unlock)[1]
    mounter.probe_fstype = lambda p: (order.append(("probe", p)), fstype)[1]
    state = {}

    def mount_ro(src, fstype=None, logger=None, **k):
        order.append(("mount", src))
        state["mr"] = MR(mount_ok, "/tmp/mosaik-ro-x" if mount_ok else None, "refus")
        return state["mr"]

    mounter.mount_ro = mount_ro
    fsu._which = lambda n: ("/usr/bin/" + n) if n in tools else None
    fsu._run = run or (lambda cmd, timeout=1, input_text=None: (order.append(cmd), (1, "", "échec"))[1])
    return state


work = tempfile.mkdtemp()
log = DenseLogger("TEST")
SRC = "/dev/sdz1"

# dossier
d = tempfile.mkdtemp()
setup()
r = fsu.access(d, work, logger=log)
assert r.mode == "dossier" and r.path == d and order == []

# chiffré sans clé → verrouille, rien d'autre tenté
setup(crypt="LUKS", unlock=UR(False, "LOCKED"))
r = fsu.access(SRC, work, logger=log)
assert r.mode == "verrouille" and r.path is None and r.details["statut"] == "LOCKED"
assert order == ["detect", ("unlock", None)], order

# chiffré, mauvaise clé → verrouille (ENCRYPTED)
setup(crypt="BitLocker", unlock=UR(False, "ENCRYPTED"))
r = fsu.access(SRC, work, key="k")
assert r.mode == "verrouille" and r.details["statut"] == "ENCRYPTED" and order[1] == ("unlock", "k")

# chiffré déverrouillé + montage → montage sur le volume ouvert ; cleanup en ordre inverse
ur = UR(True, "DEVERROUILLE", "/dev/mapper/mosaik_ab")
st = setup(crypt="LUKS", unlock=ur, mount_ok=True)
r = fsu.access(SRC, work, key="k", logger=log)
assert r.mode == "montage" and r.path == "/tmp/mosaik-ro-x"
assert order == ["detect", ("unlock", "k"), ("probe", "/dev/mapper/mosaik_ab"), ("mount", "/dev/mapper/mosaik_ab")]
seq = []
st["mr"].cleanup = lambda: seq.append("umount")
ur.lock = lambda: seq.append("lock")
r._cleanups = [ur.lock, st["mr"].cleanup]
r.cleanup()
assert seq == ["umount", "lock"], seq

# montage possible
setup(mount_ok=True)
r = fsu.access(SRC, work)
assert r.mode == "montage" and order == ["detect", ("probe", SRC), ("mount", SRC)]

# montage refusé → tsk_recover (allocated)
w = tempfile.mkdtemp()


def tsk_ok(cmd, timeout=1, input_text=None):
    order.append(cmd)
    if cmd[0].endswith("tsk_recover"):
        open(os.path.join(cmd[-1], "a.txt"), "w").write("x")
        return 0, "", ""
    return 1, "", "échec"


setup(run=tsk_ok)
r = fsu.access(SRC, w, sector_offset=2048, logger=log)
assert r.mode == "extraction" and r.path == os.path.join(w, "extraction") and r.details["outil"] == "tsk"
assert order[2] == ("mount", SRC)
assert order[3] == ["/usr/bin/tsk_recover", "-a", "-o", "2048", SRC, os.path.join(w, "extraction")], order[3]

# avec fichiers supprimés : -e
w = tempfile.mkdtemp()
setup(run=tsk_ok)
fsu.access(SRC, w, include_deleted=True)
assert order[3][:2] == ["/usr/bin/tsk_recover", "-e"] and "-o" not in order[3]

# tsk absent → 7z
w = tempfile.mkdtemp()


def z_ok(cmd, timeout=1, input_text=None):
    order.append(cmd)
    if cmd[0].endswith("7z"):
        open(os.path.join(w, "extraction", "b.bin"), "wb").write(b"1")
        return 0, "", ""
    return 1, "", ""


setup(tools=("7z",), run=z_ok)
r = fsu.access(SRC, w)
assert r.mode == "extraction" and r.details["outil"] == "7z"
assert order[3] == ["/usr/bin/7z", "x", "-y", "-o" + os.path.join(w, "extraction"), SRC], order[3]

# prefer='extraction' : extraction avant montage
w = tempfile.mkdtemp()
setup(run=tsk_ok, mount_ok=True)
r = fsu.access(SRC, w, prefer="extraction")
assert r.mode == "extraction" and not any(isinstance(o, tuple) and o[0] == "mount" for o in order)

# tout échoue → secteurs
w = tempfile.mkdtemp()
setup()
r = fsu.access(SRC, w, logger=log)
assert r.mode == "secteurs" and r.path == SRC
assert [o[0] for o in order[3:]] == ["/usr/bin/tsk_recover", "/usr/bin/7z"]

# système non montable nativement (apfs) : montage sauté
setup(fstype="apfs")
r = fsu.access(SRC, tempfile.mkdtemp())
assert r.mode == "secteurs" and ("mount", SRC) not in order

# swap → ignoré
setup(fstype="swap")
log2 = DenseLogger("TEST")
r = fsu.access(SRC, work, logger=log2)
assert r.mode == "ignore" and r.path is None and log2.counters["INFO"] == 1 and len(order) == 2

# table : champs complets
for k, v in fsu.FS_TABLE.items():
    assert set(v) == {"label", "family", "mount", "extractors", "fsck"}, k
    assert v["family"] in ("standard", "exotique")
for k in ("ext4", "vfat", "ntfs", "apfs", "btrfs", "xfs", "swap", "zfs_member", "affs", "c64", "udf", "squashfs"):
    assert k in fsu.FS_TABLE

# ---- vraie image .d64 : un PRG de 300 octets sur deux secteurs + un fichier supprimé
data = bytearray(174848)


def off(t, s):
    return fsu._d64_offset(t, s, 35)


assert off(18, 0) == 0x16500  # position classique de la BAM
bam = off(18, 0)
data[bam:bam + 2] = bytes([18, 1])
dirb = off(18, 1)
data[dirb:dirb + 2] = bytes([0, 0xFF])
payload = bytes([0x01, 0x08]) + bytes((i * 7) % 256 for i in range(298))


def entry(i, ftype, t, s, name, blocks):
    e = dirb + i * 32
    data[e + 2] = ftype
    data[e + 3], data[e + 4] = t, s
    n = name.encode("ascii").ljust(16, b"\xa0")
    data[e + 5:e + 21] = n
    data[e + 30], data[e + 31] = blocks, 0


entry(0, 0x82, 17, 0, "HELLO", 2)
entry(1, 0x00, 17, 5, "EFFACE", 1)
entry(2, 0x81, 1, 3, "NOTES/1", 1)
a, b = off(17, 0), off(17, 10)
data[a:a + 2] = bytes([17, 10])
data[a + 2:a + 256] = payload[:254]
rest = payload[254:]
data[b:b + 2] = bytes([0, 1 + len(rest)])
data[b + 2:b + 2 + len(rest)] = rest
c = off(1, 3)
data[c:c + 2] = bytes([0, 1 + 5])
data[c + 2:c + 7] = b"BONJ!"
d64 = os.path.join(tempfile.mkdtemp(), "jeux.d64")
open(d64, "wb").write(bytes(data))

lst = fsu.d64_list(d64)
assert [(e["name"], e["type"], e["blocks"]) for e in lst] == [("HELLO", "prg", 2), ("NOTES_1", "seq", 1)], lst
setup()
w = tempfile.mkdtemp()
r = fsu.access(d64, w, logger=log)
assert r.mode == "extraction" and r.fstype == "c64" and r.details["fichiers"] == 2, r
assert open(os.path.join(r.path, "HELLO.prg"), "rb").read() == payload
assert open(os.path.join(r.path, "NOTES_1.seq"), "rb").read() == b"BONJ!"
assert order == []  # aucun outil externe

print("OK")
