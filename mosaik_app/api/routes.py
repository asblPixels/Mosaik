# -*- coding: utf-8 -*-
"""Table des routes de l'API : chaque contrôleur déclare ses routes avec @route.

Une route GET reçoit la requête analysée `q` (dict de listes, comme urllib.parse.parse_qs) ;
une route POST reçoit le corps JSON `body` (dict). Une route « préfixe » reçoit aussi le
chemin : fn(path, body). Chaque fonction renvoie (code, corps[, type MIME[, en-têtes]]).
"""

from ..outils import OUTILS

ROUTES = {"GET": {}, "POST": {}}
PREFIXES = {"GET": [], "POST": []}
OUTIL_DE = {}                 # chemin -> identifiant d'outil (boîte à outils)


def route(method, path, prefix=False, outil=None):
    assert outil is None or outil in OUTILS, outil

    def deco(fn):
        if prefix:
            PREFIXES[method].append((path, fn))
        else:
            assert path not in ROUTES[method], "route en double : %s %s" % (method, path)
            ROUTES[method][path] = fn
        if outil:
            OUTIL_DE[path] = outil
        return fn
    return deco


def find(method, path):
    """Renvoie une fonction à un argument (q ou body), ou None."""
    fn = ROUTES[method].get(path)
    if fn:
        return fn
    for pre, pfn in PREFIXES[method]:
        if path.startswith(pre):
            return lambda arg, _fn=pfn: _fn(path, arg)
    return None
