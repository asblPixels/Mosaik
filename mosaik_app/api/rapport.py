# -*- coding: utf-8 -*-
"""Contrôleur « Rapport client » : page HTML à imprimer (support, état avant/après, résultat, empreintes, devis)."""

import datetime
import os
import time

from .. import etat
from ..config import VERSION
from ..job import JOB
from ..plateforme import chown_tree
from .routes import route


OUTILS_LIBELLE = {"recup": "Récupération de fichiers", "image": "Image disque", "partitions": "Partitions"}


@route("POST", "/api/report/client", outil="rapport")
def report_api(body):
    from turbo import client_report, historique
    files = [{k: f.get(k) for k in ("name", "cat", "status", "size", "origin", "ext", "sha256")} for f in JOB.files]
    try:
        devis = client_report.devis_calcul(body.get("devis")) if body.get("devis") else None
    except ValueError as e:
        return 400, {"erreur": str(e)}
    health = etat.LAST["health"] if body.get("health", True) else None
    parts = etat.LAST["partitions"] if body.get("partitions", True) else None
    support = (health or {}).get("device") or JOB.source
    fin = JOB.ended or time.time()
    now = datetime.datetime.now()
    data = {"client": (body.get("client") or "")[:200], "technicien": (body.get("technicien") or "")[:200],
            "notes": (body.get("notes") or "")[:4000], "version": VERSION, "date": now.strftime("%Y-%m-%dT%H:%M:%S"),
            "outil": OUTILS_LIBELLE.get(JOB.kind, ""), "duree": (fin - JOB.started) if JOB.started else 0,
            "atelier": client_report.atelier_info(),
            "support": {"model": (health or {}).get("model"), "serial": (health or {}).get("serial"),
                        "capacity": (health or {}).get("capacity"), "size": JOB.map_size or JOB.size,
                        "source": JOB.source},
            "avant": etat.avant_pour(support) if health or parts else {},
            "apres": {"health": health, "partitions": parts},
            "job": {"source": JOB.source, "size": JOB.map_size or JOB.size, "files": files, "dups": JOB.dups},
            "health": health, "partitions": parts,
            "image": etat.LAST["image"] if body.get("image", True) else None,
            "devis": devis}
    out = JOB.out_dir if JOB.kind == "recup" and JOB.out_dir else os.path.join(etat.DEFAULT_OUT, "Rapports")
    try:
        path = client_report.write(data, out, "rapport-client-%s.html" % now.strftime("%Y%m%d-%H%M%S"))
    except OSError as e:
        return 400, {"erreur": str(e)}
    chown_tree(out, etat.OWNER)
    etat.REPORT["path"] = path
    fiche = None
    if body.get("historique", True):
        rs = client_report.resume_fichiers(files)
        try:
            fiche = historique.ajouter({
                "client": data["client"], "outil": data["outil"], "duree": data["duree"], "rapport": path,
                "support": {"modele": data["support"]["model"], "serie": data["support"]["serial"],
                            "taille": data["support"]["capacity"] or data["support"]["size"] or 0,
                            "source": JOB.source},
                "resultat": {"statut": rs["statut"], "fichiers": rs["total"],
                             "resume": "%d fichier(s), %s" % (rs["total"], client_report.human(rs["volume"]))}}, maintenant=now)
        except OSError:
            fiche = None                    # l'historique est un confort : le rapport reste créé
    return 200, {"ok": True, "path": path, "historique": fiche}


@route("GET", "/api/report/client", outil="rapport")
def _report_page(q):
    p = etat.REPORT["path"]
    if p and os.path.exists(p):
        with open(p, "rb") as f:
            return 200, f.read(), "text/html; charset=utf-8"
    return 404, "Aucun rapport", "text/plain; charset=utf-8"
