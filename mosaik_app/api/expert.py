# -*- coding: utf-8 -*-
"""Contrôleur « Mode avancé » : sessions d'analyse .mosaik (enregistrer / rouvrir) et propriétés d'un disque
ou d'un volume (lecture seule)."""
import os

from .. import session
from ..disques import list_devices, same_physical_device
from ..job import JOB
from ..source import Source
from .routes import route


@route("POST", "/api/session/enregistrer", outil="recuperation")
def _enregistrer(body):
    try:
        chemin = session.enregistrer(JOB, str((body or {}).get("chemin") or ""), meme_disque=same_physical_device)
    except session.SessionInvalide as e:
        return 400, {"erreur": str(e)}
    except OSError as e:
        return 400, {"erreur": "Écriture impossible : %s" % (e.strerror or e)}
    JOB.say("Analyse enregistrée : %s" % chemin, "OK", "SESSION")
    return 200, {"ok": True, "chemin": chemin}


@route("POST", "/api/session/ouvrir", outil="recuperation")
def _ouvrir(body):
    try:
        return 200, session.ouvrir(str((body or {}).get("chemin") or ""), JOB)
    except session.SessionInvalide as e:
        return 400, {"erreur": str(e)}
    except OSError as e:
        return 400, {"erreur": "Lecture impossible : %s" % (e.strerror or e)}


@route("GET", "/api/proprietes", outil="recuperation")
def _proprietes(q):
    from turbo import proprietes
    path = (q.get("src") or [""])[0]
    # Seulement un disque de la liste ou un fichier existant : jamais un chemin arbitraire de périphérique.
    if not (any(d["path"] == path for d in list_devices()) or os.path.isfile(path)):
        return 400, {"erreur": "Choisissez un disque de la liste ou un fichier image existant."}
    try:
        src = Source(path)
    except OSError as e:
        return 400, {"erreur": "Lecture impossible : %s" % (e.strerror or e)}
    try:
        return 200, proprietes.proprietes(src)
    except (OSError, ValueError) as e:
        return 400, {"erreur": "Lecture impossible : %s" % e}
    finally:
        src.close()
