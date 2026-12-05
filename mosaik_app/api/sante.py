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
