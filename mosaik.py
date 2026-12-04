#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Mosaïk — récupérateur visuel de fichiers pour disques endommagés ou fragmentés.
Pixel's ASBL — https://www.asblpixels.be

Aucune dépendance : uniquement la bibliothèque standard de Python 3 (>= 3.8).
Fonctionne sur toutes les distributions Linux et sur Windows 10/11.
L'interface s'ouvre dans une fenêtre d'application ou dans le navigateur web
(serveur local accessible uniquement depuis cette machine).

Principe de sécurité : le disque source n'est JAMAIS écrit. Il est ouvert en
lecture seule ; les fichiers retrouvés sont enregistrés ailleurs.

Ce fichier est le point d'entrée : le code est dans le paquet mosaik_app/
(carte du code dans CONTRIBUTING.md). `import mosaik` donne accès aux mêmes noms
qu'avant le découpage (Source, Job, JOB, run_scan, FAMILIES, VERSION…).
"""

import os
import sys

_HERE = os.path.dirname(os.path.realpath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from mosaik_app import (config, plateforme, source, carving, sleuthkit, disques, job,  # noqa: E402
                        clonage, recuperation)

# Compatibilité : les noms publics des modules du moteur restent accessibles par `mosaik.NOM`
# (tests, version en ligne : mosaik.JOB, mosaik.run_scan…). L'état du serveur se lit dans
# mosaik_app.etat ; l'interface installée dans mosaik_app.api, mosaik_app.vie, mosaik_app.lanceur.
for _m in (config, plateforme, source, carving, sleuthkit, disques, job, clonage, recuperation):
    for _k, _v in vars(_m).items():
        if not _k.startswith("__") and not isinstance(_v, type(sys)):
            globals().setdefault(_k, _v)
del _m, _k, _v
VERSION = config.VERSION


def main():
    from mosaik_app.lanceur import main as _main
    return _main()


if __name__ == "__main__":
    main()
