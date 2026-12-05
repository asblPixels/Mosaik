"""Outils avancés de Mosaïk (ex-Mosaïk Pro, intégrés et gratuits depuis la 6.0) : routes /api/pro/* et cartes d'outils."""
from . import atelier, destruction, deverrouillage, disques, gestionnaire, raid, surveillance, telephones, ultra_turbo
from .features import FEATURES, PRETS, allowed
from .textes import T


# Outils Pro à écran générique : Basic affiche le formulaire décrit par ECRAN et appelle action().
OUTILS = {"dechiffrement": deverrouillage, "outils": gestionnaire, "clonage": disques, "partitions": disques, "certificat_logo": atelier, "raid_nas": raid, "telephones": telephones}


def _ecran(q=None):
    fid = (q or {}).get("id")
    if fid not in OUTILS:
        return 404, {"erreur": "Outil inconnu."}
    if not allowed(fid):
        return 403, {"locked": True, "erreur": T["aide_cadenas"]}
    return 200, dict(OUTILS[fid].ECRAN, id=fid)


def _action(body=None):
    b = body or {}
    fid = b.get("id")
    if fid not in OUTILS:
        return 404, {"erreur": "Outil inconnu."}
    if not allowed(fid):
        return 403, {"locked": True, "erreur": T["aide_cadenas"]}
    v = b.get("valeurs") if isinstance(b.get("valeurs"), dict) else {}
    return 200, OUTILS[fid].action(str(b.get("action", "")), v)


def register(app):
    """Ajoute les routes /api/pro/* et les cartes d'outils Pro.

    `app` doit offrir add_route(method, path, handler) et add_tool(card).
    handler(body) -> (code_http, dict). Ne lève jamais.
    """
    try:
        app.add_route("GET", "/api/pro/surveillance", surveillance.Surveillance(app).route)
        destruction.register(app)
        ultra_turbo.register(app, allowed)
        app.add_route("GET", "/api/pro/outil/ecran", _ecran)
        app.add_route("POST", "/api/pro/outil/action", _action)
        for fid, name, cat, tier in FEATURES:
            card = {"id": fid, "name": name, "category": cat, "tier": tier,
                    "locked": False, "ready": fid in PRETS, "ecran": fid in OUTILS,
                    "tooltip": T["aide_cadenas"]}
            app.add_tool(card)
        return True
    except Exception:
        return False
