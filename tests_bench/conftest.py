"""Configuration du banc d'essai (pytest).

- marqueur `bench` ; les tests du banc sont ignorés (skip) sauf si MOSAIK_BENCH=1 ou GITHUB_ACTIONS=true ;
- fixture `banc` : dossier temporaire + périphériques créés (nettoyés dans tous les cas) ;
- fixture `note` : consigne une mesure ou une remarque pour le résumé ;
- si MOSAIK_BENCH_JSON est défini, écrit les résultats (voir resume.py) à la fin de la session.
"""
import json
import os
import platform
import sys
import time

import pytest

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.dirname(ICI)
for _p in (RACINE,):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tests_bench import outils_bench  # noqa: E402

_RESULTATS = []


def actif():
    return os.environ.get("MOSAIK_BENCH") == "1" or os.environ.get("GITHUB_ACTIONS") == "true"


def pytest_configure(config):
    config.addinivalue_line("markers", "bench: banc d'essai sur disques virtuels (désactivé hors CI, voir tests_bench/conftest.py)")


def pytest_collection_modifyitems(config, items):
    if actif():
        return
    marque = pytest.mark.skip(reason="banc désactivé : définir MOSAIK_BENCH=1 pour l'activer (activé d'office sur GitHub Actions)")
    for it in items:
        if it.get_closest_marker("bench"):
            it.add_marker(marque)


@pytest.fixture
def banc():
    b = outils_bench.Banc()
    try:
        yield b
    finally:
        b.fermer()


@pytest.fixture
def note(request):
    """note("clé", valeur) : ajoute une ligne « mesure » au résumé du scénario."""
    def _note(cle, valeur):
        request.node.user_properties.append((str(cle), str(valeur)))
    return _note


def pytest_runtest_logreport(report):
    if report.when == "call" or (report.when == "setup" and report.outcome != "passed"):
        detail = ""
        if report.outcome == "skipped" and isinstance(report.longrepr, tuple):
            detail = str(report.longrepr[2]).replace("Skipped: ", "")
        elif report.outcome == "failed":
            detail = (getattr(report.longrepr, "reprcrash", None) and report.longrepr.reprcrash.message) or str(report.longrepr)[-400:]
        _RESULTATS.append({"id": report.nodeid, "resultat": report.outcome, "duree": round(report.duration, 2),
                           "detail": detail[:600], "mesures": [list(p) for p in report.user_properties]})


def pytest_sessionfinish(session, exitstatus):
    sortie = os.environ.get("MOSAIK_BENCH_JSON")
    if not sortie:
        return
    outils = {}
    for nom, cmd in (("mdadm", ["mdadm", "--version"]), ("cryptsetup", ["cryptsetup", "--version"]),
                     ("mkfs.ext4", ["mkfs.ext4", "-V"]), ("mkfs.vfat", ["mkfs.vfat", "--help"]),
                     ("mkfs.exfat", ["mkfs.exfat", "-V"]), ("mkfs.ntfs", ["mkfs.ntfs", "--version"]),
                     ("ntfs-3g", ["ntfs-3g", "--version"]), ("losetup", ["losetup", "--version"]),
                     ("tsk (fls)", ["fls", "-V"])):
        outils[nom] = outils_bench.version_outil(cmd)
    with open(sortie, "w", encoding="utf-8") as f:
        json.dump({"date": time.strftime("%Y-%m-%d %H:%M:%S"), "noyau": platform.release(),
                   "python": platform.python_version(), "root": outils_bench.root(),
                   "outils": outils, "resultats": _RESULTATS}, f, ensure_ascii=False, indent=1)
