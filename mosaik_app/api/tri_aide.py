# -*- coding: utf-8 -*-
"""Contrôleur « Aide au tri des photos » : doublons visuels, photos floues, date et appareil, rangement en copie.

Deux sources de photos, toutes deux produites par Mosaïk (jamais un chemin envoyé par le navigateur) :
« job » = fichiers de la galerie « Fichiers retrouvés » ; « index » = dossier trié par « Organiser & rechercher ».
Le navigateur ne fait que choisir une source, un filtre et un dossier de destination : les chemins restent
côté serveur. L'analyse et le rangement sont en lecture seule sur les originaux (copie uniquement).
"""

import os
import threading

from .. import etat
from ..job import JOB
from ..plateforme import chown_tree
from .routes import route

SOURCES = ("job", "index")
_LOCK = threading.Lock()
_ETAT = {}                      # source -> état de l'analyse et du rangement


def _neuf():
    return {"running": False, "phase": "attente", "done": 0, "total": 0, "items": [], "infos": {}, "chemins": {},
            "final": False, "erreur": "", "stop": False, "rangement": None, "dest": ""}


def _etat(source):
    with _LOCK:
        return _ETAT.setdefault(source, _neuf())


def _dossier_index(cfg_dest=""):
    from turbo.pipeline import INDEX_NAME
    dest = (cfg_dest or "").strip() or (etat.TURBO.cfg["dest"] if etat.TURBO else "")
    dest = os.path.abspath(os.path.expanduser(dest)) if dest else ""
    db = os.path.join(dest, INDEX_NAME) if dest else ""
    return dest, db


def _elements(source, dest=""):
    """([(clé, chemin)], dossier de sortie par défaut, message d'erreur)."""
    from turbo.tri_aide import EXTENSIONS
    if source == "job":
        out = []
        for f in list(JOB.files):
            p = f.get("path") or ""
            if (f.get("ext") or "").lower() in EXTENSIONS and os.path.isfile(p):
                out.append((str(f["id"]), p))
        return out, JOB.out_dir, ("" if out else "Aucune photo JPEG ou PNG dans les fichiers retrouvés.")
    from turbo.index_locator import Index
    dest, db = _dossier_index(dest)
    if not dest or not os.path.exists(db):
        return [], "", "Aucun index dans ce dossier. Lancez d'abord un tri."
    idx = Index(db)
    try:
        vus, out = set(), []
        for e in EXTENSIONS:
            for r in idx.search(ext=e, limit=1000000):
                if r.get("exists") and r["current_path"] not in vus:
                    vus.add(r["current_path"])
                    out.append((r["current_path"], r["current_path"]))
    finally:
        idx.close()
    return out, dest, ("" if out else "Aucune photo JPEG ou PNG dans l'index.")


def _compact(cle, chemin, info):
    return {"k": cle, "nom": os.path.basename(chemin), "ok": info["ok"], "raison": info["raison"],
            "fmt": info["format"], "date": info["date"], "appareil": info["appareil"], "flou": info["flou"],
            "nettete": info["nettete"], "src": info["nettete_source"]}


def _valide(body):
    source = body.get("source")
    return source if source in SOURCES else None


@route("POST", "/api/tri/analyse", outil="tri")
def _analyse(body):
    source = _valide(body)
    if not source:
        return 400, {"erreur": "Source inconnue."}
    with _LOCK:
        if any(e["running"] for e in _ETAT.values()):
            return 409, {"erreur": "Une analyse ou un rangement est déjà en cours."}
    elements, defaut, err = _elements(source, str(body.get("dest") or ""))
    if err:
        return 400, {"erreur": err}
    from turbo import tri_aide
    st = _neuf()
    st.update(running=True, phase="analyse", total=len(elements), dest=defaut,
              chemins={k: p for k, p in elements})
    with _LOCK:
        _ETAT[source] = st

    def prog(fait, total, cle, info):
        st["done"] = fait
        st["infos"][cle] = info
        st["items"].append(_compact(cle, st["chemins"][cle], info))

    def go():
        try:
            res = tri_aide.analyser_lot(elements, progression=prog, arret=lambda: st["stop"])
            st["infos"] = res
            st["groupes"] = {k: v["groupe"] for k, v in res.items() if v.get("groupe")}
            st["regroupement"] = tri_aide.regrouper(res)
            st["final"] = True
        except Exception as e:                       # le tri ne doit jamais faire tomber le serveur
            st["erreur"] = "Analyse interrompue : %s" % e.__class__.__name__
        finally:
            st["running"], st["phase"] = False, "termine"
    threading.Thread(target=go, daemon=True).start()
    return 200, {"ok": True, "total": len(elements)}


@route("GET", "/api/tri/analyse/status", outil="tri")
def _status(q):
    source = (q.get("source") or [""])[0]
    if source not in SOURCES:
        return 400, {"erreur": "Source inconnue."}
    st = _etat(source)
    try:
        depuis = max(0, int((q.get("since") or ["0"])[0]))
    except ValueError:
        depuis = 0
    items = st["items"][depuis:depuis + 2000]
    rep = {"running": st["running"], "phase": st["phase"], "done": st["done"], "total": st["total"],
           "items": items, "n": depuis + len(items), "final": st["final"], "erreur": st["erreur"],
           "rangement": st["rangement"], "dossier": st["dest"]}
    if st["final"] and depuis + len(items) >= len(st["items"]):
        rep["groupes"] = st.get("groupes", {})
        rep["regroupement"] = st.get("regroupement", {})
    return 200, rep


@route("POST", "/api/tri/ranger", outil="tri")
def _ranger(body):
    source = _valide(body)
    if not source:
        return 400, {"erreur": "Source inconnue."}
    st = _etat(source)
    with _LOCK:
        if any(e["running"] for e in _ETAT.values()):
            return 409, {"erreur": "Une analyse ou un rangement est déjà en cours."}
    if not st["final"]:
        return 400, {"erreur": "Analysez d'abord les photos."}
    from turbo import tri_aide
    brut = str(body.get("dossier") or "").strip()
    if brut:
        dossier = os.path.abspath(os.path.expanduser(brut))
    elif st["dest"]:
        dossier = os.path.join(st["dest"], "Photos par date")
    else:
        return 400, {"erreur": "Indiquez un dossier de destination."}
    if os.path.exists(dossier) and not os.path.isdir(dossier):
        return 400, {"erreur": "La destination n'est pas un dossier : %s" % dossier}
    if os.path.islink(dossier):
        return 400, {"erreur": "La destination est un lien symbolique : choisissez un vrai dossier."}
    try:
        annee = str(body["annee"]) if body.get("annee") else None
        mois = int(body["mois"]) if body.get("mois") else None
        if (annee and not annee.isdigit()) or (mois and not 1 <= mois <= 12):
            raise ValueError
    except (ValueError, TypeError):
        return 400, {"erreur": "Année ou mois invalide."}
    filtre = body.get("filtre") if body.get("filtre") in ("toutes", "verifier", "floues", "doublons",
                                                           "non_analysees") else "toutes"
    cles = tri_aide.filtrer(st["infos"], filtre, annee, mois, body.get("appareil") or None)
    elements = [(st["chemins"][k], st["infos"][k]) for k in cles if k in st["chemins"]]
    if not elements:
        return 400, {"erreur": "Aucune photo ne correspond au filtre."}
    st.update(running=True, phase="rangement", stop=False, done=0, total=len(elements),
              rangement={"copies": 0, "erreurs": [], "ignores": 0, "dossier": dossier})

    def prog(fait, total):
        st["done"] = fait

    def go():
        try:
            st["rangement"] = tri_aide.ranger_par_date(elements, dossier, progression=prog, arret=lambda: st["stop"])
            chown_tree(dossier, etat.OWNER)
        except OSError as e:
            st["erreur"] = "Rangement interrompu : %s" % e.__class__.__name__
        except Exception as e:
            st["erreur"] = "Rangement interrompu : %s" % e.__class__.__name__
        finally:
            st["running"], st["phase"] = False, "termine"
    threading.Thread(target=go, daemon=True).start()
    return 200, {"ok": True, "total": len(elements), "dossier": dossier}


@route("POST", "/api/tri/aide/stop", outil="tri")
def _stop(body):
    for st in list(_ETAT.values()):
        st["stop"] = True
    return 200, {"ok": True}
