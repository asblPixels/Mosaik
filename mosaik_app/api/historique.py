# -*- coding: utf-8 -*-
"""Contrôleur « Historique » : fiches des interventions (une par rapport client), recherche, ouverture
du rapport et export CSV. Tout reste dans le dossier de données de l'application."""

import datetime

from .routes import route


def _q(q, nom):
    return ((q.get(nom) or [""])[0] or "")[:200]


@route("GET", "/api/historique", outil="historique")
def _liste(q):
    from turbo import historique
    return 200, {"fiches": historique.lister(_q(q, "q")), "dossier": historique.dossier()}


@route("GET", "/api/historique/rapport", outil="historique")
def _rapport(q):
    from turbo import historique
    p = historique.chemin_rapport(_q(q, "id"))
    if not p:
        return 404, "Rapport introuvable (déplacé ou supprimé ?)", "text/plain; charset=utf-8"
    try:
        with open(p, "rb") as f:
            return 200, f.read(), "text/html; charset=utf-8"
    except OSError:
        return 404, "Rapport illisible", "text/plain; charset=utf-8"


@route("GET", "/api/historique/csv", outil="historique")
def _csv(q):
    from turbo import historique
    data = historique.export_csv(historique.lister(_q(q, "q"))).encode("utf-8")
    nom = "historique-mosaik-%s.csv" % datetime.datetime.now().strftime("%Y%m%d")
    return 200, data, "text/csv; charset=utf-8", {"Content-Disposition": 'attachment; filename="%s"' % nom}
