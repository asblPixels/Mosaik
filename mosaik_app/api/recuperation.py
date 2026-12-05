# -*- coding: utf-8 -*-
"""Contrôleur « Récupération » : lancement, suivi, arrêt, aperçu des fichiers retrouvés, liste des disques."""

import os
import threading
import urllib.parse

from .. import etat
from ..disques import annoter_fs, list_devices, same_physical_device
from ..job import JOB
from ..plateforme import is_admin
from ..recuperation import run_scan
from .routes import route

PREVIEW_MIME = {"jpg": "image/jpeg", "png": "image/png", "gif": "image/gif", "bmp": "image/bmp",
                "webp": "image/webp", "avif": "image/avif", "pdf": "application/pdf", "mp3": "audio/mpeg",
                "wav": "audio/wav", "ogg": "audio/ogg", "opus": "audio/ogg", "flac": "audio/flac",
                "m4a": "audio/mp4", "mp4": "video/mp4", "m4v": "video/mp4", "webm": "video/webm",
                "mov": "video/quicktime", "txt": "text/plain; charset=utf-8"}


def start_job(cfg):
    if JOB.running:
        return 409, {"erreur": "Une tâche est déjà en cours : attendez la fin ou arrêtez-la."}
    src = (cfg.get("source") or "").strip()
    out = os.path.expanduser((cfg.get("out") or etat.DEFAULT_OUT).strip())
    try:
        fd = os.open(src, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
        os.close(fd)
    except FileNotFoundError:
        return 400, {"erreur": "Source introuvable : %s" % src}
    except PermissionError as e:
        message = "Accès en lecture refusé pour %s (%s)." % (src, e)
        if not is_admin():
            message += " Relancez Mosaïk avec les droits administrateur."
        return 400, {"erreur": message}
    except OSError as e:
        return 400, {"erreur": "Ouverture en lecture impossible pour %s (%s)." % (src, e)}
    try:
        os.makedirs(out, exist_ok=True)
    except OSError as e:
        return 400, {"erreur": "Dossier de sortie impossible : %s" % e}
    if same_physical_device(src, out):
        return 400, {"erreur": "Le dossier de sortie est sur le disque à récupérer ! "
                               "Choisissez un autre disque (clé USB, disque externe…) pour ne rien écraser."}
    if os.path.realpath(out).startswith(os.path.realpath(src) + os.sep):
        return 400, {"erreur": "Dossier de sortie invalide."}
    JOB.reset()
    JOB.running = True
    JOB.source = src
    cfg = dict(cfg, source=src, out=out, owner=etat.OWNER)
    if etat.OWNER and hasattr(os, "chown"):
        try:
            os.chown(out, *etat.OWNER)
        except OSError:
            pass
    threading.Thread(target=run_scan, args=(cfg, JOB), daemon=True).start()
    return 200, {"ok": True}




@route("POST", "/api/start", outil="recuperation")
def _start(body):
    return start_job(body)


@route("POST", "/api/stop", outil="recuperation")
def _stop(body):
    JOB.stop_flag = True
    JOB.say("Arrêt demandé…")
    return 200, {"ok": True}


@route("GET", "/api/devices")
def _devices(q):
    return 200, annoter_fs(list_devices())


@route("GET", "/api/status")
def _status(q):
    return 200, JOB.status(int((q.get("since") or ["0"])[0]))


@route("GET", "/api/file", outil="recuperation")
def _file(q):
    try:
        fid = int((q.get("id") or ["-1"])[0])
        rec = JOB.files[fid]
        with open(rec["path"], "rb") as f:
            data = f.read(30 * 1024 * 1024)
        mime = PREVIEW_MIME.get(rec["ext"], "application/octet-stream")
        extra = {"Content-Disposition": "inline"} if rec["ext"] in PREVIEW_MIME else \
            {"Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(rec["name"])}
        return 200, data, mime, extra
    except Exception:
        return 404, b""
