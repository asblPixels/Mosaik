"""Banc : déverrouillage LUKS (deverrouillage.deverrouiller) d'un volume loop avec la clé connue."""
import os

import pytest

from mosaik_outils import deverrouillage as dv
from tests_bench.outils_bench import MIB, exiger_outils, exiger_root, lancer, octets, sha256_fichier

pytestmark = pytest.mark.bench

CLE = "banc-d-essai: cle de test 123"


def _volume_luks(banc):
    """Loop LUKS2 contenant un ext4 avec deux fichiers. Renvoie (loop, {chemin relatif: octets})."""
    exiger_root()
    exiger_outils("cryptsetup", "mkfs.ext4", "losetup")
    dev = banc.loop("luks.img", 32 * MIB)
    banc.luks_format(dev, CLE)
    nom = "bench_luks_prep%d" % os.getpid()
    mapper = banc.luks_ouvrir(dev, nom, CLE)
    lancer(["mkfs.ext4", "-q", "-F", banc.garde(mapper)])
    point = banc.monter(mapper)
    fichiers = {"secret.bin": octets(300000, 41), "dossier/note.txt": "Bonjour ça va ?\n".encode("utf-8") * 50}
    for rel, data in fichiers.items():
        chemin = os.path.join(point, rel)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "wb") as f:
            f.write(data)
    banc.demonter(point)
    banc.luks_fermer(nom)
    return dev, fichiers


def test_deverrouillage_luks_cle_connue(banc, note):
    dev, fichiers = _volume_luks(banc)
    avant = sha256_fichier(dev)
    r = dv.deverrouiller(dev, CLE)
    assert r["ok"], r
    nom = "mosaik_" + dev[5:].replace("/", "_")
    mapper = banc.luks_declarer(nom)
    assert os.path.exists(mapper)
    ro = lancer(["blockdev", "--getro", mapper]).stdout.strip()
    note("ouvert en lecture seule (blockdev --getro)", ro)
    assert ro == "1"
    point = banc.monter(mapper, options="ro,noload")
    for rel, data in fichiers.items():
        with open(os.path.join(point, rel), "rb") as f:
            assert f.read() == data, rel
    with pytest.raises(OSError):                                  # lecture seule : aucune écriture possible
        open(os.path.join(point, "interdit.txt"), "wb").close()
    banc.demonter(point)
    banc.luks_fermer(nom)
    assert sha256_fichier(dev) == avant, "le volume chiffré a été modifié par le déverrouillage"
    note("fichiers relus identiques", len(fichiers))


def test_deverrouillage_luks_mauvaise_cle(banc):
    dev, _ = _volume_luks(banc)
    for cle in ("mauvaise", CLE + " ", ""):
        r = dv.deverrouiller(dev, cle)
        if cle == CLE + " ":                                      # espaces de fin retirés par l'outil : c'est la bonne clé
            assert r["ok"], r
            banc.luks_declarer("mosaik_" + dev[5:].replace("/", "_"))
            banc.luks_fermer("mosaik_" + dev[5:].replace("/", "_"))
        else:
            assert not r["ok"], r
            assert not os.path.exists("/dev/mapper/mosaik_" + dev[5:].replace("/", "_"))
