"""Banc : découpage / recollage d'image (disques.py) avec vérification SHA-256, sur fichiers réels (sans root)."""
import os
import shutil

import pytest

from mosaik_outils import disques as d
from tests_bench.outils_bench import MIB, lancer, octets, sha256_fichier

pytestmark = pytest.mark.bench


def test_decoupage_recollage_sha256(banc, note):
    img = banc.chemin("disque.img")
    with open(img, "wb") as f:
        f.write(octets(10 * MIB + 12345, 7))             # taille volontairement non multiple du morceau
        f.seek(5 * MIB)
        f.write(bytes(MIB))                              # un trou de zéros au milieu
    sortie = banc.chemin("morceaux")
    os.mkdir(sortie)
    nb, sha = d.decouper_fichier(img, 3 * MIB, sortie)
    assert nb == 4
    parts = sorted(p for p in os.listdir(sortie) if p[-4:-3] == "." and p[-3:].isdigit())
    assert [os.path.getsize(os.path.join(sortie, p)) for p in parts] == [3 * MIB] * 3 + [10 * MIB + 12345 - 9 * MIB]
    assert sha == sha256_fichier(img)
    if shutil.which("sha256sum"):                        # recoupement avec l'outil de référence
        ref = lancer(["sha256sum", img]).stdout.split()[0]
        assert ref == sha
    cible = banc.chemin("recolle")
    os.mkdir(cible)
    chemin, conforme = d.recoller_fichier(os.path.join(sortie, "disque.img.001"), cible)
    assert conforme and sha256_fichier(chemin) == sha
    note("morceaux", nb)
    note("SHA-256", sha[:16] + "…")


def test_recollage_detecte_un_morceau_corrompu(banc):
    img = banc.chemin("disque.img")
    with open(img, "wb") as f:
        f.write(octets(4 * MIB, 8))
    sortie = banc.chemin("morceaux")
    os.mkdir(sortie)
    d.decouper_fichier(img, MIB, sortie)
    with open(os.path.join(sortie, "disque.img.003"), "r+b") as f:
        f.seek(1000)
        f.write(b"\xff\xff")
    cible = banc.chemin("recolle")
    os.mkdir(cible)
    _, conforme = d.recoller_fichier(os.path.join(sortie, "disque.img.001"), cible)
    assert not conforme


def test_morceau_fat32_sous_la_limite():
    """« 4 Go » de l'écran = 4 000 000 000 octets : sous la limite FAT32 (4 Gio - 1 octet)."""
    assert int(4 * d.GO) < 2 ** 32 - 1
