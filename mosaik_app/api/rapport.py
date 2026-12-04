# -*- coding: utf-8 -*-
"""Contrôleur « Rapport client » : page HTML à imprimer (santé, partitions, image, fichiers)."""

import datetime
import os

from .. import etat
from ..config import VERSION
from ..job import JOB
from ..plateforme import chown_tree
from .routes import route


@route("POST", "/api/report/client", outil="rapport")
def report_api(body):
    from turbo import client_report
    files = [{k: f.get(k) for k in ("name", "cat", "status", "size", "origin", "ext")} for f in JOB.files]
    data = {"client": (body.get("client") or "")[:200], "technicien": (body.get("technicien") or "")[:200],
            "notes": (body.get("notes") or "")[:4000], "version": VERSION,
            "job": {"source": JOB.source, "size": JOB.map_size or JOB.size, "files": files, "dups": JOB.dups},
            "health": etat.LAST["health"] if body.get("health", True) else None,
            "partitions": etat.LAST["partitions"] if body.get("partitions", True) else None,
            "image": etat.LAST["image"] if body.get("image", True) else None}
    out = JOB.out_dir if JOB.kind == "recup" and JOB.out_dir else os.path.join(etat.DEFAULT_OUT, "Rapports")
    try:
        path = client_report.write(data, out, "rapport-client-%s.html" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    except OSError as e:
        return 400, {"erreur": str(e)}
    chown_tree(out, etat.OWNER)
    etat.REPORT["path"] = path
    return 200, {"ok": True, "path": path}


@route("GET", "/api/report/client", outil="rapport")
def _report_page(q):
    p = etat.REPORT["path"]
    if p and os.path.exists(p):
        with open(p, "rb") as f:
            return 200, f.read(), "text/html; charset=utf-8"
    return 404, "Aucun rapport", "text/plain; charset=utf-8"
