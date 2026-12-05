"""Banc : clonage disque-à-disque (mosaik_outils/disques.py) sur deux loop, vérification SHA-256."""
import os
import time
import types

import pytest

from mosaik_outils import disques as d
from tests_bench.outils_bench import MIB, exiger_root, sha256_fichier, taille_bloc

pytestmark = pytest.mark.bench


def _brancher(monkeypatch, banc, tmp_path, disques):
    """Fait voir à disques.py les loop du banc comme des disques (Basic les masque : ce ne sont pas de vrais disques).
    Les garde-fous réels (turbo.sanitize.safety_problems) restent ceux évalués."""
    from turbo import sanitize
    liste = [{"path": dev, "size": taille_bloc(dev), "model": modele} for dev, modele in disques]
    san = types.SimpleNamespace(candidates=lambda: liste, safety_problems=sanitize.safety_problems)
    monkeypatch.setattr(d, "_basic", lambda: (san, __import__("turbo.imager", fromlist=["RescueReader"]).RescueReader))
    monkeypatch.setattr(d, "_job", lambda: None)
    monkeypatch.setattr(d.licence, "_data_dir", lambda: str(tmp_path / "data"))
    return liste


def _attendre(delai=180):
    fin = time.time() + delai
    while time.time() < fin:
        if not d._ETAT["actif"]:
            return d.etat()
        time.sleep(0.2)
    raise AssertionError("clonage trop long")


def test_clonage_loop_vers_loop_sha256(banc, monkeypatch, tmp_path, note):
    exiger_root()
    src = banc.loop("src.img", 24 * MIB)
    dst = banc.loop("dst.img", 32 * MIB)
    banc.remplir(src, 1, 20 * MIB)                       # 20 Mio de données, 4 Mio de zéros (creux) à la fin
    banc.remplir(dst, 2)                                 # destination pleine d'autres données : tout doit être écrasé
    _brancher(monkeypatch, banc, tmp_path, [(src, "BENCH-SRC"), (dst, "BENCH-DST")])
    taille = taille_bloc(src)
    avant = sha256_fichier(src)
    assert sha256_fichier(dst, 0, taille) != avant

    r = d.cloner(src, dst, "CLONER VERS BENCH-DST")
    assert r["ok"], r
    e = _attendre()
    assert e["ok"], e
    assert "terminé" in e["message"].lower()

    assert sha256_fichier(src) == avant, "la source a été modifiée"
    apres = sha256_fichier(dst, 0, taille)
    note("SHA-256 source", avant[:16] + "…")
    note("SHA-256 clone", apres[:16] + "…")
    note("octets clonés", taille)
    assert apres == avant


def test_clonage_refus_ne_touche_a_rien(banc, monkeypatch, tmp_path):
    exiger_root()
    grand = banc.loop("grand.img", 24 * MIB)
    petit = banc.loop("petit.img", 8 * MIB)
    banc.remplir(grand, 3)
    banc.remplir(petit, 4)
    _brancher(monkeypatch, banc, tmp_path, [(grand, "GRAND"), (petit, "PETIT")])
    avant = sha256_fichier(petit)
    for src, dst, conf in ((grand, petit, "CLONER VERS PETIT"),      # destination trop petite
                           (grand, grand, "CLONER VERS GRAND"),      # même disque
                           (grand, petit, "oui")):                   # mauvaise phrase (et trop petite)
        r = d.cloner(src, dst, conf)
        assert not r["ok"], r
    assert sha256_fichier(petit) == avant
    r = d.cloner(grand, "/dev/loop-pas-a-moi", "CLONER VERS X")      # disque hors liste : refusé
    assert not r["ok"]


def test_clonage_reprise_apres_arret(banc, monkeypatch, tmp_path, note):
    """Un clonage relancé reprend avec la carte .map et aboutit au même SHA-256."""
    exiger_root()
    src = banc.loop("src.img", 16 * MIB)
    dst = banc.loop("dst.img", 16 * MIB)
    banc.remplir(src, 5)
    _brancher(monkeypatch, banc, tmp_path, [(src, "S"), (dst, "D")])
    for _ in range(2):                                   # deux passes consécutives : la 2e reprend la carte
        r = d.cloner(src, dst, "CLONER VERS D")
        assert r["ok"], r
        assert _attendre()["ok"]
    assert sha256_fichier(dst, 0, taille_bloc(src)) == sha256_fichier(src)
    note("cartes .map", len([f for f in os.listdir(str(tmp_path / "data")) if f.endswith(".map")]))
