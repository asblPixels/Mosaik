"""Historique des interventions : un fichier JSON par intervention, dans le dossier de données de Mosaïk.

Chaque fiche garde le client, le support, la date, l'outil, le résultat et le lien vers le rapport.
Tout reste sur l'ordinateur (aucun envoi sur internet). Les identifiants sont validés (jamais un
chemin venu de l'extérieur) et l'export CSV neutralise les formules de tableur.
"""
import csv
import datetime
import io
import json
import os
import re
import secrets

ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")
MAX_FICHES = 5000
CHAMPS_CSV = ("date", "client", "support", "numero_serie", "outil", "resultat", "fichiers", "duree_s", "rapport")


def dossier():
    """Dossier des fiches : <données de l'application>/mosaik-pro/historique (même racine que « Mon atelier »)."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "mosaik-pro", "historique")


def _txt(v, n=200):
    return "" if v is None else str(v).replace("\x00", "").strip()[:n]


def _entier(v):
    try:
        return max(0, int(float(v or 0)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _fiche_propre(e):
    """Ne garde que les champs attendus, avec des types sûrs."""
    sp = e.get("support") if isinstance(e.get("support"), dict) else {}
    rs = e.get("resultat") if isinstance(e.get("resultat"), dict) else {}
    fichiers, duree, taille = (_entier(rs.get("fichiers")), _entier(e.get("duree")), _entier(sp.get("taille")))
    return {"client": _txt(e.get("client")), "outil": _txt(e.get("outil"), 80),
            "support": {"modele": _txt(sp.get("modele")), "serie": _txt(sp.get("serie"), 80),
                        "taille": taille,
                        "source": _txt(sp.get("source"), 300)},
            "resultat": {"statut": _txt(rs.get("statut"), 40), "fichiers": fichiers, "resume": _txt(rs.get("resume"), 300)},
            "duree": duree, "rapport": _txt(e.get("rapport"), 600)}


def ajouter(entree, dossier_=None, maintenant=None):
    """Enregistre une fiche et renvoie son identifiant. Lève OSError si l'écriture échoue."""
    d = dossier_ or dossier()
    os.makedirs(d, exist_ok=True)
    now = maintenant or datetime.datetime.now()
    fiche = _fiche_propre(entree)
    fiche["date"] = now.strftime("%Y-%m-%dT%H:%M:%S")
    for _ in range(20):
        ident = "%s-%s" % (now.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(2))
        chemin = os.path.join(d, ident + ".json")
        if not os.path.exists(chemin):
            break
    fiche["id"] = ident
    tmp = chemin + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(fiche, f, ensure_ascii=False, indent=1)
    os.replace(tmp, chemin)
    return ident


def lire(ident, dossier_=None):
    """Une fiche par identifiant, ou None (identifiant invalide, absent ou fichier illisible)."""
    if not isinstance(ident, str) or not ID_RE.match(ident):
        return None
    try:
        with open(os.path.join(dossier_ or dossier(), ident + ".json"), encoding="utf-8") as f:
            e = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(e, dict):
        return None
    out = _fiche_propre(e)
    out["id"], out["date"] = ident, _txt(e.get("date"), 19)
    return out


def lister(recherche="", dossier_=None):
    """Fiches du plus récent au plus ancien ; `recherche` : tous les mots doivent figurer (casse ignorée)
    dans le client, le support, le numéro de série, l'outil, le résultat ou la date."""
    d = dossier_ or dossier()
    try:
        noms = sorted((n[:-5] for n in os.listdir(d) if n.endswith(".json") and ID_RE.match(n[:-5])), reverse=True)
    except OSError:
        return []
    mots = [m for m in _txt(recherche, 200).lower().split() if m]
    out = []
    for ident in noms[:MAX_FICHES]:
        e = lire(ident, d)
        if not e:
            continue
        if mots:
            foin = " ".join((e["date"], e["client"], e["outil"], e["support"]["modele"], e["support"]["serie"],
                             e["support"]["source"], e["resultat"]["statut"], e["resultat"]["resume"])).lower()
            if not all(m in foin for m in mots):
                continue
        out.append(e)
    return out


def chemin_rapport(ident, dossier_=None):
    """Chemin du rapport lié à une fiche, seulement si c'est un fichier .html existant ; sinon None."""
    e = lire(ident, dossier_)
    p = e["rapport"] if e else ""
    if p and p.lower().endswith(".html") and os.path.isfile(p):
        return p
    return None


def _cellule(v):
    """Neutralise l'injection de formules (=, +, -, @) à l'ouverture dans un tableur."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def export_csv(fiches):
    """CSV (séparateur « ; », UTF-8 avec BOM, ouvrable directement dans Excel en Belgique)."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(CHAMPS_CSV)
    for e in fiches:
        w.writerow([_cellule(x) for x in (e["date"].replace("T", " "), e["client"], e["support"]["modele"],
                                          e["support"]["serie"], e["outil"], e["resultat"]["statut"],
                                          e["resultat"]["fichiers"], e["duree"], e["rapport"])])
    return "﻿" + buf.getvalue()
