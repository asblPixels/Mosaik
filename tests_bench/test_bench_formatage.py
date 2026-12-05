"""Banc : formatage d'une partition de loop (disques.formater) en FAT32, exFAT, NTFS ; vérifié par blkid."""
import shutil

import pytest

from mosaik_outils import disques as d
from tests_bench.outils_bench import MIB, exiger_outils, exiger_root, lancer, sha256_fichier

pytestmark = pytest.mark.bench

OUTIL = {"fat32": "mkfs.vfat", "exfat": "mkfs.exfat", "ntfs": "mkfs.ntfs"}
TYPE_BLKID = {"fat32": "vfat", "exfat": "exfat", "ntfs": "ntfs"}


def _disque_partitionne(banc):
    exiger_root()
    exiger_outils("losetup", "sfdisk", "blkid")
    img = banc.creer_fichier("disque.img", 96 * MIB)
    banc.table_mbr(img)
    dev = banc.loop("x", 0, partitions=True, fichier=img)
    return dev, banc.partition(dev, 1)


def _blkid(part):
    r = lancer(["blkid", "-p", "-o", "export", part], verifier=False)
    return dict(l.split("=", 1) for l in r.stdout.splitlines() if "=" in l)


@pytest.mark.parametrize("fs", ["fat32", "exfat", "ntfs"])
def test_formater(banc, fs, note):
    if not shutil.which(OUTIL[fs]):
        pytest.skip("outil absent : " + OUTIL[fs])
    dev, part = _disque_partitionne(banc)
    # ancien contenu : un ext4 qui doit disparaître
    if shutil.which("mkfs.ext4"):
        lancer(["mkfs.ext4", "-q", "-F", banc.garde(part)])
        assert _blkid(part).get("TYPE") == "ext4"
    r = d.formater(part, fs, "BENCH", "FORMATER " + part)
    assert r["ok"], r
    info = _blkid(part)
    note("blkid", "TYPE=%s LABEL=%s" % (info.get("TYPE"), info.get("LABEL")))
    assert info.get("TYPE") == TYPE_BLKID[fs], info
    assert info.get("LABEL", "").upper() == "BENCH", info


def test_formater_refus_ne_touche_a_rien(banc):
    dev, part = _disque_partitionne(banc)
    avant = sha256_fichier(dev)
    assert not d.formater(dev, "fat32", "X", "FORMATER " + dev)["ok"]            # disque entier : jamais
    assert not d.formater(part, "fat32", "X", "FORMATER autre")["ok"]            # mauvaise phrase
    assert not d.formater(part, "ext4", "X", "FORMATER " + part)["ok"]           # système non proposé
    assert not d.formater(part, "fat32", "a;b", "FORMATER " + part)["ok"]        # nom invalide
    assert not d.formater(part + "; true", "fat32", "X", "x")["ok"]              # injection
    assert sha256_fichier(dev) == avant
