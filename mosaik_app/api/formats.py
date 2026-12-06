# -*- coding: utf-8 -*-
"""Liste complète des formats retrouvés par signature, regroupés par catégorie (page À propos)."""
from ..config import CATEGORY
from .routes import route


def formats():
    groupes = {}
    for ext, (cat, _) in CATEGORY.items():
        groupes.setdefault(cat, []).append(ext)
    return {"total": len(CATEGORY),
            "groupes": [{"nom": c, "ext": sorted(e)} for c, e in sorted(groupes.items(), key=lambda g: -len(g[1]))]}


@route("GET", "/api/formats")
def _formats(q=None):
    return 200, formats()
