# -*- coding: utf-8 -*-
"""Serveur web local de l'interface : authentification par jeton, fichiers statiques,
puis distribution vers les contrôleurs (un module par domaine dans ce paquet)."""

import json
import secrets
import urllib.parse
from http.server import BaseHTTPRequestHandler

from .. import etat
from ..config import VERSION
from . import statique
from .routes import find
# Les contrôleurs s'enregistrent dans la table des routes à l'import.
from . import recuperation, image, partitions, sante, effacement, rapport, historique, tri, tri_aide, systeme, hexa, explorateur, expert, formats, son

CONTROLEURS = (recuperation, image, partitions, sante, effacement, rapport, historique, tri, tri_aide, systeme, hexa, explorateur,
               expert, formats, son)


class Handler(BaseHTTPRequestHandler):
    server_version = "Mosaik/" + VERSION

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if "Cache-Control" not in (extra or {}):
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self, q):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False   # protection contre le « DNS rebinding »
        tok = self.headers.get("X-Mosaik-Token") or (q.get("t") or [""])[0]
        return secrets.compare_digest(tok, etat.TOKEN)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        res = statique.public(u.path)
        if res is not None:
            return self._send(*res)
        if not self._authorized(q):
            return self._send(403, "Accès refusé : ouvrez Mosaïk via le lien affiché au démarrage.",
                              "text/plain; charset=utf-8")
        if u.path == "/":
            return self._send(*statique.page())
        fn = find("GET", u.path)
        if fn:
            return self._send(*fn(q))
        return self._send(404, {"erreur": "inconnu", "code": "not_found"})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if not self._authorized({}):
            return self._send(403, {"erreur": "accès refusé", "code": "denied"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
        except ValueError:
            return self._send(400, {"erreur": "requête invalide", "code": "bad_request"})
        fn = find("POST", u.path)
        if fn:
            return self._send(*fn(body))
        return self._send(404, {"erreur": "inconnu", "code": "not_found"})
