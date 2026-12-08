# -*- coding: utf-8 -*-
"""Contrôleur « Effacement sécurisé » : plan (aucune écriture), lancement confirmé, suivi, arrêt."""

import os

from .. import etat
from ..config import WEB, WINDOWS
from ..job import JOB
from ..plateforme import is_admin
from .routes import route


def _sanitize_protected():
    """Dossiers qui ne doivent jamais se trouver sur un disque à effacer."""
    from mosaik_outils.stockage import _data_dir

    paths = [etat.DEFAULT_OUT, JOB.out_dir, os.path.join(etat.DEFAULT_OUT, "Tri"),
             _sanitize_certs_dir(), _data_dir()]
    if WINDOWS:                                  # certificats et journal de l'exe
        paths.append(os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Mosaik"))
    if etat.TURBO:
        paths.append(etat.TURBO.cfg.get("dest"))
    return [p for p in paths if p]


def _sanitize_certs_dir():
    return os.path.join(os.path.dirname(etat.DEFAULT_OUT.rstrip("/\\")) or etat.DEFAULT_OUT, "Mosaik-effacements")


def sanitize_api(path, body):
    """Effacement sécurisé : plan (aucune écriture) puis lancement confirmé."""
    from turbo import sanitize
    if JOB.running or (etat.TURBO and etat.TURBO.running):
        return 409, {"erreur": "Une récupération ou un tri est en cours : attendez la fin avant d'effacer un disque."}
    try:
        if path == "/api/sanitize/plan":
            plan = sanitize.make_plan(body.get("device") or "", body.get("method") or None, _sanitize_protected(),
                                      init_gpt=bool(body.get("init_gpt")))
            keep = ("device", "model", "serial", "size", "rotational", "methods", "method", "label", "guarantee",
                    "problems", "notes", "confirm_phrase", "commands", "token", "frozen", "choices", "transport",
                    "sector_size", "volumes", "nvme_sanitize", "ssd", "ata", "hidden_text", "init_gpt")
            return 200, {k: plan.get(k) for k in keep}
        from turbo.dense_logger import DenseLogger
        certs = _sanitize_certs_dir()
        os.makedirs(certs, exist_ok=True)
        log = DenseLogger("SANITIZE", file=os.path.join(certs, "mosaik-effacements.log"))
        sanitize.execute(body.get("token") or "", body.get("confirm") or "", logger=log,
                         report_dir=certs,
                         protected_paths=_sanitize_protected())
        return 200, {"ok": True}
    except sanitize.SanitizeError as e:
        return 400, {"erreur": str(e)}


route("POST", "/api/sanitize/plan", outil="effacement")(lambda body: sanitize_api("/api/sanitize/plan", body))
route("POST", "/api/sanitize/start", outil="effacement")(lambda body: sanitize_api("/api/sanitize/start", body))


@route("POST", "/api/sanitize/stop", outil="effacement")
def _stop(body):
    from turbo import sanitize
    return 200, {"ok": sanitize.request_stop()}


@route("GET", "/api/sanitize/devices", outil="effacement")
def _devices(q):
    from turbo import sanitize
    return 200, {"devices": sanitize.candidates(), "status": sanitize.status(),
                 "supported": not WEB, "windows": WINDOWS, "root": is_admin()}


@route("GET", "/api/sanitize/status", outil="effacement")
def _status(q):
    from turbo import sanitize
    return 200, sanitize.status()
