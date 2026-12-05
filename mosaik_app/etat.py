# -*- coding: utf-8 -*-
"""État partagé de l'application installée (serveur local, fenêtre, tâches).

Les valeurs réaffectées en cours d'exécution (OWNER, DEFAULT_OUT, TURBO) se lisent toujours
par `etat.NOM` (jamais `from .etat import NOM`, qui figerait la valeur au moment de l'import).
"""

import os
import secrets

TOKEN = secrets.token_urlsafe(24)                       # jeton de la session (URL ?t=… ou en-tête X-Mosaik-Token)
DEFAULT_OUT = os.path.expanduser("~/Mosaik-recuperation")
OWNER = None                                            # (uid, gid) de l'utilisateur quand Mosaïk tourne en root
TURBO = None                                            # exécution « Organiser & rechercher » en cours ou terminée
LAST = {"health": None, "partitions": None, "image": None}   # pour le rapport client
AVANT = {"health": None, "partitions": None}        # premier constat de la session : (support, résultat)
REPORT = {"path": None}                                 # dernier rapport client écrit


def noter_avant(kind, res, support):
    """Garde le premier constat d'un support (santé, partitions) : c'est l'état « avant » du rapport.
    Un constat sur un autre support remplace le précédent."""
    cur = AVANT.get(kind)
    if res and (cur is None or cur[0] != support):
        AVANT[kind] = (support, res)


def avant_pour(support):
    """État « avant » {health, partitions} pour ce support (vide si aucun constat ne le concerne)."""
    return {k: v[1] for k, v in AVANT.items() if v and v[0] == support}


LIFE = {"window": None, "ping": 0.0, "url": ""}          # fenêtre native, dernier signe de vie de l'onglet, URL
