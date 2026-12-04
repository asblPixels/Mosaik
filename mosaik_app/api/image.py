# -*- coding: utf-8 -*-
"""Contrôleur « Image disque » : copie secteur par secteur (zones saines d'abord, carte .map,
reprise, empreintes, vérification)."""

import datetime
import json
import os
import re
import shutil
import threading
import time

from .. import etat
from ..clonage import clone_image
from ..config import human
from ..disques import same_physical_device
from ..job import JOB
from ..plateforme import chown_tree
from ..source import Source
from .commun import _busy, _check_readable
from .routes import route


@route("POST", "/api/image/start", outil="image")
def start_image(cfg):
    """Image disque secteur par secteur (zones saines d'abord, carte .map, reprise, empreintes)."""
    b = _busy()
    if b:
        return b
    src = (cfg.get("source") or "").strip()
    err = _check_readable(src)
    if err:
        return 400, {"erreur": err}
    dest_dir = os.path.expanduser((cfg.get("dest") or os.path.join(etat.DEFAULT_OUT, "Images")).strip())
    try:
        os.makedirs(dest_dir, exist_ok=True)
    except OSError as e:
        return 400, {"erreur": "Dossier de destination impossible : %s" % e}
    if same_physical_device(src, dest_dir):
        return 400, {"erreur": "La destination est sur le disque à copier ! Choisissez un autre disque."}
    s = Source(src)
    size = s.size
    s.close()
    base = re.sub(r"[^A-Za-z0-9_.-]+", "_", re.split(r"[\\/]", src.rstrip("\\/:"))[-1]).strip("._") or "disque"
    base = re.sub(r"(\.(img|dd|raw|iso|bin|gz|e01|vhdx?|vmdk))+$", "", base, flags=re.I) or "disque"
    img = os.path.join(dest_dir, "image-%s.img" % base)
    if os.path.exists(img) and not os.path.exists(img + ".map"):
        img = os.path.join(dest_dir, "image-%s-%s.img" % (base, datetime.datetime.now().strftime("%Y%m%d-%H%M%S")))
    resume = os.path.exists(img + ".map")
    if os.path.exists(img + ".json") and resume:
        try:
            with open(img + ".json", encoding="utf-8") as f:
                if not json.load(f).get("interrupted"):
                    img = os.path.join(dest_dir, "image-%s-%s.img" % (base, datetime.datetime.now().strftime("%Y%m%d-%H%M%S")))
                    resume = False
        except (OSError, ValueError):
            pass
    free = shutil.disk_usage(dest_dir).free
    need = size + (size // 2 if cfg.get("compress") else 0) - (os.path.getsize(img) if resume and os.path.exists(img) else 0)
    if free < need:
        return 400, {"erreur": "Pas assez de place : il faut environ %s, il reste %s." % (human(need), human(free))}
    JOB.reset()
    JOB.running, JOB.kind, JOB.source, JOB.out_dir = True, "image", src, dest_dir
    JOB.phase, JOB.size, JOB.map_size, JOB.started = "clonage", size, size, time.time()

    def go():
        try:
            if resume:
                JOB.say("Reprise de la copie interrompue (%s)" % os.path.basename(img), "INFO", "IMAGE")
            clone_image(src, img, JOB, compress=bool(cfg.get("compress")), verify=cfg.get("verify", True),
                        builtin=True)     # moteur intégré : carte .map, empreintes et vérification
            res = JOB.result or {}
            etat.LAST["image"] = res
            if JOB.stop_flag or res.get("interrupted"):
                JOB.phase = "arrete"
                JOB.say("Copie interrompue : relancez « Image disque » avec la même source et la même "
                        "destination pour reprendre où elle s'est arrêtée.", "WARN", "IMAGE")
            elif res.get("verified") is False:
                JOB.phase = "erreur"
                JOB.message = "La vérification de l'image a échoué."
            else:
                JOB.phase = "termine"
                JOB.say("Image terminée : %s" % (res.get("final") or img), "OK", "IMAGE")
        except Exception as e:
            JOB.phase, JOB.message = "erreur", str(e)
            JOB.say("Erreur : %s" % e, "ERR", "IMAGE")
        finally:
            chown_tree(dest_dir, etat.OWNER)
            JOB.running = False
    threading.Thread(target=go, daemon=True).start()
    return 200, {"ok": True, "image": img, "resume": resume}
