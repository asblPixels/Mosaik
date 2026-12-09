# -*- coding: utf-8 -*-
"""Fichiers statiques de l'interface.

- Publics (sans jeton) : logo, polices, feuilles de style et scripts de ui/. Ils ne contiennent
  aucune donnée personnelle ni le jeton : ce sont les mêmes fichiers que sur GitHub. Les servir
  sans jeton évite de recopier le jeton dans chaque URL (journaux, en-têtes Referer, cache).
  Seule une liste blanche de noms est servie (aucun chemin arbitraire, pas de « .. »).
- Protégée (jeton) : la page ui.html, dans laquelle le jeton et la version sont injectés.
"""

import html
import json
import os
import re

from .. import etat
from ..config import HERE, VERSION

FONTS = re.compile(r"^/fonts/((?:Poppins-(?:Light|Regular|Medium|Bold)|InstrumentSans-(?:Regular|SemiBold)|"
                   r"PlusJakartaSans-(?:Regular|Medium|SemiBold)|JetBrainsMono-(?:Regular|SemiBold))\.woff2)$")
UI = re.compile(r"^/ui/((?:js/)?[a-z0-9][a-z0-9-]*\.(css|js)|lang/(?:fr|en|nl)\.(json))$")
UI_MIME = {"css": "text/css; charset=utf-8", "js": "text/javascript; charset=utf-8", "json": "application/json; charset=utf-8"}

# Aucun script en ligne : tout le JavaScript vient de ui/ (script-src 'self').
CSP = ("default-src 'self'; img-src 'self' blob:; font-src 'self'; "
       "style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def public(path):
    """Réponse pour un fichier public, ou None si le chemin n'en est pas un."""
    if path == "/pixels-logo.png":
        return 200, _read(os.path.join(HERE, "assets", "pixels-logo.png")), "image/png"
    if path in ("/licence.txt", "/licences-tiers.txt"):
        nom = "LICENSE" if path == "/licence.txt" else "LICENCES-TIERS.md"
        return 200, _read(os.path.join(HERE, nom)), "text/plain; charset=utf-8"
    if path in ("/logo.svg", "/favicon.svg"):
        try:
            return 200, _read(os.path.join(HERE, "assets", "mosaik-icon.svg")), "image/svg+xml"
        except OSError:
            return 404, b""
    m = FONTS.match(path)
    if m:
        try:
            return 200, _read(os.path.join(HERE, "assets", "fonts", m.group(1))), "font/woff2", \
                {"Cache-Control": "max-age=86400"}
        except OSError:
            return 404, b""
    m = UI.match(path)
    if m:
        try:
            return 200, _read(os.path.join(HERE, "ui", *m.group(1).split("/"))), UI_MIME[m.group(1).rsplit(".", 1)[1]], \
                {"Cache-Control": "no-cache"}
        except OSError:
            return 404, b""
    return None


def page():
    """ui.html avec le jeton de la session et la version (servie seulement avec le jeton)."""
    langues = {}
    for langue in ("fr", "en", "nl"):
        chemin = os.path.join(HERE, "ui", "lang", langue + ".json")
        with open(chemin, encoding="utf-8") as f:
            langues[langue] = json.load(f)
    dictionnaires = html.escape(json.dumps(langues, ensure_ascii=False), quote=True)
    with open(os.path.join(HERE, "ui.html"), "r", encoding="utf-8") as f:
        page_html = (f.read().replace("__TOKEN__", etat.TOKEN).replace("__VERSION__", VERSION)
                     .replace("__MOSAIK_LANGS__", dictionnaires))
    return 200, page_html, "text/html; charset=utf-8", {"Content-Security-Policy": CSP}
