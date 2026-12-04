# -*- coding: utf-8 -*-
"""Contrôleur « Système » : informations, signe de vie de l'onglet, boîte à outils, quitter, premier plan."""

import sys
import threading
import time

from .. import etat
from ..config import VERSION, WINDOWS, FAMILIES, FAMILY_GROUPS
from ..disques import tools_inventory
from ..job import JOB
from ..outils import inventaire
from ..plateforme import is_admin
from ..sleuthkit import tsk_available, tsk_install_hint
from .routes import route


@route("GET", "/api/ping")
def _ping(q):                                    # l'interface signale qu'elle est toujours ouverte
    etat.LIFE["ping"] = time.time()
    return 200, {"ok": True}


@route("GET", "/api/info")
def _info(q):
    return 200, {"native": bool(etat.LIFE["window"]), "version": VERSION, "root": is_admin(), "windows": WINDOWS,
                 "out": etat.DEFAULT_OUT, "families": FAMILIES, "groups": FAMILY_GROUPS,
                 "tools": tools_inventory(), "platform": sys.platform,
                 "tsk": tsk_available(), "tsk_hint": tsk_install_hint()}


@route("GET", "/api/outils")
def _outils(q):
    from .. import pro
    return 200, {"categories": inventaire(), "pro": pro.TOOLS}


@route("POST", "/api/quit")
def _quit(body):
    from ..vie import bye, close_window
    JOB.stop_flag = True
    threading.Thread(target=lambda: (time.sleep(0.4), close_window(), time.sleep(0.4), bye()), daemon=True).start()
    return 200, {"ok": True}


@route("POST", "/api/focus")
def _focus(body):                                # un 2e lancement demande de remettre la fenêtre devant
    from ..vie import focus_window
    threading.Thread(target=focus_window, daemon=True).start()
    return 200, {"ok": True, "native": bool(etat.LIFE["window"])}
