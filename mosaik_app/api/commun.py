# -*- coding: utf-8 -*-
"""Contrôles communs aux contrôleurs : source lisible, tâche déjà en cours."""

import os

from ..job import JOB
from ..plateforme import is_admin


def _check_readable(src):
    try:
        if src.lower().endswith(".gz") and os.path.exists(src + ".idx"):
            return None
        fd = os.open(src, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
        os.close(fd)
    except FileNotFoundError:
        return "Source introuvable : %s" % src
    except PermissionError as e:
        return "Accès en lecture refusé pour %s (%s).%s" % (
            src, e, "" if is_admin() else " Relancez Mosaïk avec les droits administrateur.")
    except OSError as e:
        return "Ouverture en lecture impossible pour %s (%s)." % (src, e)
    return None


def _busy():
    if JOB.running:
        return 409, {"erreur": "Une tâche est déjà en cours : attendez la fin ou arrêtez-la.", "code": "busy"}
    return None
