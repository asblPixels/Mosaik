# -*- coding: utf-8 -*-
"""Analyse hexadécimale en lecture seule : 512 octets d'un disque de la liste ou d'un fichier image."""
import os

from ..disques import list_devices
from ..source import Source
from .routes import route

PAGE = 512


def dump(path, offset):
    """Lignes « décalage  hexadécimal  texte » d'un secteur (16 octets par ligne)."""
    src = Source(path)
    try:
        size = src.size
        offset = max(0, min(int(offset) // PAGE * PAGE, max(0, size - 1) // PAGE * PAGE))
        data = src.read(offset, PAGE) or b""
    finally:
        src.close()
    lines = []
    for i in range(0, len(data), 16):
        b = data[i:i + 16]
        lines.append("%012X  %-47s  %s" % (offset + i, " ".join("%02X" % x for x in b),
                                           "".join(chr(x) if 32 <= x < 127 else "." for x in b)))
    return {"offset": offset, "size": size, "lines": lines}


@route("GET", "/api/hex", outil="recuperation")
def _hex(q):
    path = (q.get("src") or [""])[0]
    # Seulement un disque de la liste ou un fichier existant : jamais un chemin arbitraire de périphérique.
    if not (any(d["path"] == path for d in list_devices()) or os.path.isfile(path)):
        return 400, {"erreur": "Choisissez un disque de la liste ou un fichier image existant."}
    try:
        return 200, dump(path, int((q.get("off") or ["0"])[0] or 0))
    except (OSError, ValueError) as e:
        return 400, {"erreur": "Lecture impossible : %s" % e}
