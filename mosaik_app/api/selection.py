"""Parcours en lecture seule des dossiers locaux, via le serveur authentifié."""
import os
from itertools import islice

from .routes import route


@route("GET", "/api/selection")
def selection(q):
    chemin = (q.get("path") or [""])[0] or os.path.expanduser("~")
    dossier_seul = (q.get("kind") or [""])[0] == "folder"
    try:
        if os.name == "nt" and chemin.startswith(("\\", "//")):
            raise ValueError
        chemin = os.path.realpath(chemin)
        if os.name == "nt" and chemin.startswith(("\\", "//")):
            raise ValueError
        if os.path.isfile(chemin):
            chemin = os.path.dirname(chemin)
        with os.scandir(chemin) as fichiers:
            entrees = []
            for fichier in islice(fichiers, 2048):
                if fichier.is_dir(follow_symlinks=False):
                    entrees.append({"nom": fichier.name, "chemin": fichier.path, "dossier": True})
                elif not dossier_seul and fichier.is_file(follow_symlinks=False):
                    entrees.append({"nom": fichier.name, "chemin": fichier.path, "dossier": False})
    except (OSError, ValueError):
        return 400, {"erreur": "Ce dossier n’est pas accessible."}
    entrees.sort(key=lambda e: (not e["dossier"], e["nom"].casefold()))
    racines = os.listdrives() if hasattr(os, "listdrives") else [os.path.splitdrive(chemin)[0] + os.sep]
    return 200, {"dossier": chemin, "parent": os.path.dirname(chemin), "entrees": entrees, "racines": racines}
