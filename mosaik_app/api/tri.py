# -*- coding: utf-8 -*-
"""Contrôleur « Organiser & rechercher » (moteur turbo/) : tri, recherche dans l'index, rapport."""

import os
import threading

from .. import etat
from ..disques import same_physical_device
from ..plateforme import chown_tree
from .routes import route


@route("POST", "/api/turbo/start", outil="tri")
def turbo_start(cfg):
    if etat.TURBO and etat.TURBO.running:
        return 409, {"erreur": "Un tri est déjà en cours."}
    src = (cfg.get("source") or "").strip()
    dest = os.path.expanduser((cfg.get("dest") or "").strip() or os.path.join(etat.DEFAULT_OUT, "Tri"))
    if not src or not (os.path.exists(src) or "://" in src or src.startswith("//")):
        return 400, {"erreur": "Source introuvable : %s" % src}
    if os.path.exists(src) and not os.path.isdir(src) and same_physical_device(src, dest):
        return 400, {"erreur": "La destination est sur le support à traiter : choisissez un autre disque."}
    try:
        os.makedirs(dest, exist_ok=True)
    except OSError as e:
        return 400, {"erreur": "Destination impossible : %s" % e}
    from turbo.pipeline import TurboRun
    from turbo.sector_reader import parse_offset
    from turbo.dense_logger import DenseLogger
    c = {"source": src, "dest": dest, "move": bool(cfg.get("move")) and os.path.isdir(src),
         "key": cfg.get("key") or None, "include_deleted": cfg.get("include_deleted", True),
         "check": bool(cfg.get("check")), "repair": bool(cfg.get("repair")),
         "force_sectors": bool(cfg.get("force_sectors")), "sector_size": int(cfg.get("sector_size") or 512),
         "offset_start": parse_offset(str(cfg.get("offset_start") or "0")) or 0,
         "offset_end": parse_offset(str(cfg["offset_end"])) if cfg.get("offset_end") else None,
         "retries": int(cfg.get("retries") or 1), "map_path": cfg.get("map_path") or None,
         "retry_bad_only": bool(cfg.get("retry_bad_only")), "carve": cfg.get("carve", True),
         "workers": int(cfg["workers"]) if cfg.get("workers") else None}
    log = DenseLogger("TURBO", file=os.path.join(dest, "mosaik.log"))
    etat.TURBO = TurboRun(c, logger=log)

    def go():
        try:
            etat.TURBO.run()
        finally:
            chown_tree(dest, etat.OWNER)
    threading.Thread(target=go, daemon=True).start()
    return 200, {"ok": True, "dest": dest}


@route("GET", "/api/turbo/search", outil="tri")
def turbo_search(q):
    from turbo.index_locator import Index
    from turbo.pipeline import INDEX_NAME
    dest = (q.get("dest") or [""])[0] or (etat.TURBO.cfg["dest"] if etat.TURBO else "")
    db = os.path.join(dest, INDEX_NAME)
    if not dest or not os.path.exists(db):
        return 404, {"erreur": "Aucun index dans ce dossier. Lancez d'abord un tri."}
    idx = Index(db)
    try:
        res = idx.search((q.get("q") or [""])[0], limit=200)
    finally:
        idx.close()
    return 200, {"results": res, "dest": dest}


@route("POST", "/api/turbo/stop", outil="tri")
def _stop(body):
    if etat.TURBO:
        etat.TURBO.stop()
    return 200, {"ok": True}


@route("POST", "/api/turbo/open", outil="tri")
def _open(body):
    from turbo.index_locator import locate_and_open
    return 200, {"ok": bool(locate_and_open(body.get("path") or ""))}


@route("GET", "/api/turbo/status", outil="tri")
def _status(q):
    return 200, etat.TURBO.status() if etat.TURBO else {"phase": "attente", "running": False, "log": []}


@route("GET", "/api/turbo/report", outil="tri")
def _report(q):
    p = (etat.TURBO.reports or {}).get("html") if etat.TURBO else None
    if p and os.path.exists(p):
        with open(p, "rb") as f:
            return 200, f.read(), "text/html; charset=utf-8"
    return 404, "Aucun rapport", "text/plain; charset=utf-8"
