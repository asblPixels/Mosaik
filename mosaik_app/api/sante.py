# -*- coding: utf-8 -*-
"""Contrôleur « Santé » : état SMART d'un disque branché (jamais d'une image)."""

from .. import etat
from ..disques import list_devices, smart_health
from .routes import route


def health_api(dev):
    from turbo import health
    devs = list_devices()
    if not any(d["path"] == dev for d in devs):
        return 200, health.unavailable("La santé SMART se lit sur un disque branché, pas sur une image.")
    disk = dev
    for d in devs:
        if d["path"] == dev and d.get("parent"):
            disk = next((x["path"] for x in devs if x["name"] == d["parent"]), dev)
    h = health.check(disk)
    h["device"] = disk
    etat.LAST["health"] = h
    etat.noter_avant("health", h, disk)
    return 200, h


@route("GET", "/api/health", outil="sante")
def _health(q):
    return health_api((q.get("dev") or [""])[0])


@route("GET", "/api/smart", outil="sante")
def _smart(q):
    dev = (q.get("dev") or [""])[0]
    ok = any(d["path"] == dev for d in list_devices())   # seulement un disque de la liste
    return 200, (smart_health(dev) if ok else None) or {}


@route("GET", "/api/chances", outil="sante")
def _chances(q):
    """Chances de récupération : diagnostic rapide (< 10 s, lecture seule) avant toute analyse longue."""
    import os
    import time
    from ..chances import diagnostiquer
    t0 = time.time()
    src = (q.get("src") or [""])[0]
    devs = list_devices()
    # Seulement un disque de la liste ou un fichier image existant : jamais un chemin arbitraire de périphérique.
    if not (any(d["path"] == src for d in devs) or os.path.isfile(src)):
        return 400, {"erreur": "Choisissez un disque de la liste ou un fichier image existant."}
    # Échéance commune : la réponse part avant 10 s, liste des disques comprise.
    return 200, diagnostiquer(src, (q.get("cas") or [""])[0], devs, delai=max(2.0, 9.0 - (time.time() - t0)))
