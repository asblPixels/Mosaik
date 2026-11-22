#!/usr/bin/env python3
"""Tests de l'exécution encadrée des outils de vérification (turbo/repair_runner.py)."""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

from turbo import repair_runner as rr  # noqa: E402
from turbo.dense_logger import DenseLogger  # noqa: E402

if os.name == "nt":  # les outils fsck (e2fsck, xfs_repair…) et leurs simulations shell sont propres à Linux
    print("OK (test réservé à Linux)")
    sys.exit(0)

tmp = tempfile.mkdtemp(prefix="mosaik_repair_")
for name in ("e2fsck", "fsck.fat", "xfs_repair"):
    path = os.path.join(tmp, name)
    with open(path, "w") as f:
        f.write("#!%s\nimport os, sys, time\nprint('outil factice', sys.argv[1:])\n"
                "time.sleep(float(os.environ.get('FAKE_SLEEP', '0')))\n"
                "sys.exit(int(os.environ.get('FAKE_RC', '0')))\n" % sys.executable)
    os.chmod(path, 0o755)
os.environ["PATH"] = tmp + os.pathsep + "/nonexistent-only"
img = os.path.join(tmp, "disque.img")
open(img, "wb").close()
log = DenseLogger("TEST")


def run(fs, rc=0, sleep=0, **kw):
    os.environ["FAKE_RC"], os.environ["FAKE_SLEEP"] = str(rc), str(sleep)
    return rr.check(img, fs, logger=log, **kw)


r = run("ext4")
assert r["status"] == "propre" and r["returncode"] == 0, r
assert r["cmd"] == ["e2fsck", "-n", "-f", img] and "outil factice" in r["output_tail"], r
assert run("ext4", 4)["status"] == "erreurs"
assert run("ext4", 1, repair=True)["status"] == "repare"
assert run("ext3", 4, repair=True)["status"] == "erreurs"
assert run("vfat", 1)["status"] == "erreurs"
assert run("fat32", 1, repair=True)["status"] == "repare"
assert run("xfs", 1)["status"] == "erreurs"
assert run("xfs", 0, timeout=0.5, sleep=3)["status"] == "delai_depasse"
assert run("ntfs")["status"] == "indisponible"  # ntfsfix absent du PATH
assert run("btrfs", repair=True)["status"] == "indisponible"  # pas de réparation automatique
assert run("zfs")["status"] == "indisponible"

# Refus de réparer directement un périphérique bloc
orig = rr.is_block_device
rr.is_block_device = lambda t: True
r = run("ext4", repair=True)
assert r["status"] == "refuse" and r["returncode"] is None, r
assert run("ext4", 0)["status"] == "propre"  # vérification seule : autorisée
assert run("ext4", 1, repair=True, allow_device_repair=True)["status"] == "repare"
rr.is_block_device = orig
assert rr.is_block_device("\\\\.\\PhysicalDrive0") and not rr.is_block_device(img)

assert any("[REPAIR]" in line and "statut=refuse" in line for line in log.tail())
print("OK")
