"""Banc : reconstruction RAID 0/1/5. mdadm construit un vrai RAID sur des loop, on l'arrête, puis
mosaik_outils/raid.py relit les fichiers membres (superbloc détecté, un membre manquant en RAID 1/5)
et on compare octet par octet avec ce que le noyau md servait avant l'arrêt."""
import os

import pytest

from mosaik_outils import raid
from tests_bench.outils_bench import MIB, exiger_outils, exiger_root, lancer, lire, octets

pytestmark = pytest.mark.bench

CAS = [("0", 3), ("1", 2), ("5", 3), ("5", 4)]


def _fermer(membres):
    for m in membres:
        if m is not None and hasattr(m, "close"):
            m.close()
        elif m is not None and isinstance(getattr(m, "fd", None), int):
            os.close(m.fd)


def _construire(banc, niveau, n, taille_membre=40 * MIB):
    """Loop + RAID mdadm. Renvoie (md, [fichiers membres])."""
    exiger_root()
    exiger_outils("mdadm", "losetup")
    loops = [banc.loop("membre%d.img" % i, taille_membre) for i in range(n)]
    md = banc.md_creer(niveau, loops, chunk_ko=64)
    return md, [banc.autorises[l] for l in loops]


def _figer(banc, md, fichiers):
    """Arrête le RAID (le noyau écrit les superblocs) et garantit que les fichiers membres sont à jour."""
    lancer(["sync"], verifier=False)
    banc.md_arreter(md)
    lancer(["sync"], verifier=False)
    return fichiers


def _lecteur(fichiers, absent):
    membres = [None if i == absent else raid.ouvrir_membre(f) for i, f in enumerate(fichiers)]
    try:
        det = raid.detecter(membres)
        assert det["ok"], det
        return membres, det["params"], det
    except BaseException:
        _fermer(membres)
        raise


@pytest.mark.parametrize("niveau,n", CAS)
def test_raid_reconstruit_depuis_les_membres(banc, niveau, n, note):
    md, fichiers = _construire(banc, niveau, n)
    donnees = octets(12 * MIB, 21)
    banc.ecrire(md, donnees, 0)
    banc.ecrire(md, octets(4 * MIB, 22), 0)                      # écrasé en partie : mise à jour de parité
    banc.ecrire(md, octets(MIB, 23), 7 * MIB + 12345)            # écriture non alignée sur un bloc
    ref = lire(md)
    taille_md = len(ref)
    assert taille_md > 24 * MIB
    banc.ecrire(md, octets(4 * MIB, 24), taille_md - 4 * MIB)    # fin du volume
    ref = lire(md)
    _figer(banc, md, fichiers)

    absents = [None] if niveau == "0" else [None] + list(range(n))   # RAID 0 : aucun membre ne peut manquer
    for absent in absents:
        membres, params, det = _lecteur(fichiers, absent)
        try:
            assert params["niveau"] == int(niveau), params
            assert params["taille_bloc"] == 64 * 1024 or niveau == "1", params
            r = raid.RaidReader(*raid._args(membres, params))
            assert r.size >= taille_md, (r.size, taille_md)
            lu = r.read(0, taille_md)
            assert len(lu) == taille_md
            diff = next((i for i in range(0, taille_md, 4096) if lu[i:i + 4096] != ref[i:i + 4096]), None)
            assert diff is None, "premier écart à l'octet %s (membre absent : %s)" % (diff, absent)
        finally:
            _fermer(membres)
        note("RAID %s, %d membres, absent=%s" % (niveau, n, absent), "identique (%d Mio)" % (taille_md // MIB))
    note("parité détectée", params.get("parite"))


@pytest.mark.parametrize("niveau,n", [("0", 3), ("5", 3)])
def test_raid_deviner_sans_superbloc(banc, niveau, n, note):
    """« Deviner » : ext4 (blocs de 1 Kio, sauvegardes de superbloc réparties) sur le RAID ; la bonne
    combinaison taille de bloc / ordre / parité doit figurer parmi les meilleures et relire tout le volume."""
    exiger_outils("mkfs.ext4")
    md, fichiers = _construire(banc, niveau, n)
    lancer(["mkfs.ext4", "-q", "-F", "-b", "1024", banc.garde(md)])
    ref = lire(md)
    _figer(banc, md, fichiers)
    membres, params, _ = _lecteur(fichiers, None)
    try:
        top = raid.deviner(membres, niveau, decalage=params["decalage"])
        assert top, "aucune combinaison trouvée"
        bons = []
        for t in top:
            r = raid.RaidReader(membres, t["niveau"], t["taille_bloc"], t["ordre"], t["parite"], params["decalage"])
            n_oct = min(len(ref), r.size)
            if r.read(0, n_oct) == ref[:n_oct]:
                bons.append(t)
        note("combinaisons proposées / exactes", "%d / %d" % (len(top), len(bons)))
        note("meilleure", "note %d, bloc %d Ko, ordre %s, %s" % (top[0]["note"], top[0]["taille_bloc"] // 1024,
                                                                  top[0]["ordre"], top[0]["parite"]))
        assert bons, "aucune des %d meilleures combinaisons ne relit le volume : %s" % (len(top), top)
        assert bons[0] is top[0], "la meilleure note n'est pas la bonne combinaison : %s" % top[:2]
    finally:
        _fermer(membres)


def test_raid_image_assemblee(banc, tmp_path):
    """raid.assembler : l'image .img produite à partir du RAID 5 dégradé est identique au volume md."""
    md, fichiers = _construire(banc, "5", 3)
    banc.ecrire(md, octets(8 * MIB, 31), 0)
    ref = lire(md)
    _figer(banc, md, fichiers)
    membres, params, _ = _lecteur(fichiers, 1)
    try:
        r = raid.RaidReader(*raid._args(membres, params))
        res = raid.assembler(r, str(tmp_path), "recompose.img", membres_chemins=fichiers)
        assert res["ok"], res
    finally:
        _fermer(membres)
    with open(str(tmp_path / "recompose.img"), "rb") as f:
        assert f.read(len(ref)) == ref
