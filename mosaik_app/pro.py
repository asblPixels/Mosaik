# -*- coding: utf-8 -*-
"""Branchement des outils avancés (paquet `mosaik_outils`, livré avec Mosaïk et gratuit depuis la 6.0) :
routes /api/pro/* seulement (aucune route de base remplacée) et cartes d'outils, sans HTML venu du paquet."""

from .api.routes import ROUTES
from .job import JOB

TOOLS = []          # cartes des outils avancés
LOADED = False
_CARD = ("id", "name", "category", "tier", "locked", "ready", "ecran", "tooltip")


def _adapt(method, handler):
    if method == "GET":             # paramètres de la requête à plat : {clé: première valeur}
        return lambda q: handler({k: v[0] for k, v in (q or {}).items() if v})
    return lambda body: handler(body if isinstance(body, dict) else {})


class App:
    """Ce que Basic offre à mosaik_pro.register()."""

    def add_route(self, method, path, handler):
        # Pro n'ajoute que sous /api/pro/ et ne remplace jamais une route de Basic.
        if method in ROUTES and path.startswith("/api/pro/") and path not in ROUTES[method]:
            ROUTES[method][path] = _adapt(method, handler)

    def add_tool(self, card):
        # Données seulement : aucun HTML ni script du module n'entre dans la page.
        if isinstance(card, dict):
            TOOLS.append({k: card[k] for k in _CARD if k in card})

    def set_turbo(self, name, fn):
        # Ultra Turbo : version parallèle d'une étape de l'imageur, au résultat identique (octet pour octet).
        if name in ("compress", "hash_file") and callable(fn):
            import turbo.imager
            setattr(turbo.imager, name, fn)

    def pause_job(self):
        JOB.paused = True

    def resume_job(self):
        JOB.paused = False

    def set_speed(self, v):
        JOB.speed = max(0.1, min(1.0, float(v)))

    def current_device(self):
        return JOB.source if JOB.running else None


def load():
    """Charge mosaik_pro s'il est présent. Ne lève jamais : en cas de problème, Basic continue."""
    global LOADED
    from turbo import imager
    routes = {m: dict(r) for m, r in ROUTES.items()}
    cartes = list(TOOLS)
    compression, empreintes = imager.compress, imager.hash_file
    try:
        import mosaik_outils
        LOADED = bool(mosaik_outils.register(App()))
    except ImportError as e:
        if getattr(e, "name", None) != "mosaik_outils":
            print("Outils avancés non chargés (%s)." % e, flush=True)
        LOADED = False
    except Exception as e:
        print("Outils avancés non chargés (%s)." % e, flush=True)
        LOADED = False
    if not LOADED:
        for methode, precedentes in routes.items():
            ROUTES[methode].clear()
            ROUTES[methode].update(precedentes)
        TOOLS[:] = cartes
        imager.compress, imager.hash_file = compression, empreintes
    return LOADED
