"""Destruction certifiée (NIST SP 800-88) : dossier en 4 étapes, un PDF par dossier.

1. identification : modèle, n° de série, capacité (turbo.sanitize.inspect) et SMART (turbo.health.check) ;
2. purge : zones cachées HPA/DCO (Linux, hdparm), puis effacement de Basic (make_plan / execute / status),
   son résultat (le contenu de son certificat JSON) est repris tel quel ;
3. destruction physique déclarée ;
4. certificat PDF au modèle de l'annexe G de NIST SP 800-88 Rev. 1, numéro unique, empreinte SHA-256,
   inscrit au registre (destructions.json dans le dossier de données).

Seuls le PDF et le registre sont écrits : effacement lancé sans journal ni certificat Basic,
dossiers en cours gardés en mémoire.
"""
import base64
import datetime
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess

from . import stockage, pdf
from .textes import T

METHODES = ("perçage", "broyage", "démagnétisation", "désintégration", "autre")
EMETTEUR = {"nom": "Pixel's ASBL", "adresse": "Rue Alfred Dendal 56, 7300 Boussu, Belgique",
            "tva": "BE1013334947", "logo": "", "signataire": "Pixel's ASBL"}
_DOSSIERS = {}
_APP = None


class Erreur(Exception):
    pass


def _basic():
    """Modules de Mosaïk Basic (remplacés dans les tests)."""
    from turbo import health, sanitize
    return sanitize, health


def _run(cmd, timeout=60):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                           universal_newlines=True)
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.SubprocessError) as e:
        return 127, "", str(e)


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _registre():
    return os.path.join(stockage._data_dir(), "destructions.json")


def _lire_registre():
    return stockage._read(_registre()) or {}


def _protected():
    """Dossiers à ne jamais effacer : ceux de Mosaïk Basic (sortie, certificats, journal)."""
    try:
        if _APP and hasattr(_APP, "protected_paths"):
            return list(_APP.protected_paths())
        from mosaik_app.api.effacement import _sanitize_protected
        return list(_sanitize_protected())
    except Exception as exc:
        raise Erreur("Impossible de vérifier les dossiers protégés.") from exc


def _dossier(body):
    d = _DOSSIERS.get(body.get("dossier") or "")
    if not d:
        raise Erreur("Dossier inconnu : recommencez à l'étape 1.")
    return d


def _photo(path):
    if not path:
        return ""
    if not os.path.isfile(path):
        raise Erreur("Photo introuvable : %s" % path)
    pdf.image(path)                                   # format vérifié dès maintenant
    return path


# --- Étapes -----------------------------------------------------------------

def identification(body):
    sanitize, health = _basic()
    dev = body.get("device") or ""
    info = sanitize.inspect(dev)
    sante = health.check(dev)
    d = {"id": secrets.token_hex(8), "device": info.get("device") or dev,
         "identification": {"modele": info.get("model") or "", "serie": info.get("serial") or "",
                            "capacite": int(info.get("size") or 0), "transport": info.get("transport") or "",
                            "ssd": not info.get("rotational"),
                            "smart": {k: sante.get(k) for k in ("verdict", "title", "source")},
                            "inventaire": body.get("inventaire") or "", "origine": body.get("origine") or "",
                            "photo": _photo(body.get("photo"))}}
    _DOSSIERS[d["id"]] = d
    return {"dossier": d["id"], "identification": d["identification"]}


ZONES_PHRASE = "RETIRER LES ZONES CACHÉES"


def zones_cachees(device, run=None, retirer=False):
    """HPA puis DCO (Linux + hdparm). Lecture seule par défaut ; retirer=True seulement après confirmation."""
    if run is None and (os.name == "nt" or not shutil.which("hdparm")):
        why = "non traité (Windows)" if os.name == "nt" else "non traité (hdparm absent)"
        return {"hpa": why, "dco": why}
    run = run or _run
    rc, out, err = run(["hdparm", "-N", device])
    m = re.search(r"max sectors\s*=\s*(\d+)/(\d+)", out or "")
    if rc or not m:
        return {"hpa": "non traité (disque non ATA ou lecture impossible)", "dco": "non traité (disque non ATA)"}
    cur, nat = int(m.group(1)), int(m.group(2))
    res = {"hpa": "absente"}
    if cur < nat:
        res["hpa"] = "présente (%d → %d secteurs)" % (cur, nat)
        if retirer:
            rc, out, err = run(["hdparm", "--yes-i-know-what-i-am-doing", "-N", "p%d" % nat, device])
            res["hpa"] = "retirée (%d → %d secteurs)" % (cur, nat) if rc == 0 else \
                "échec du retrait : %s" % (err or out).strip()[-200:]
    rc, out, err = run(["hdparm", "--dco-identify", device])   # lecture seule
    m = re.search(r"Real max sectors:\s*(\d+)", out or "")
    if rc or not m:
        res["dco"] = "non traité (DCO non pris en charge par le disque)"
    elif int(m.group(1)) > nat:
        res["dco"] = "présente (%d → %s secteurs)" % (nat, m.group(1))
        if retirer:
            rc, out, err = run(["hdparm", "--yes-i-know-what-i-am-doing", "--dco-restore", device])
            res["dco"] = "retirée (%d → %s secteurs)" % (nat, m.group(1)) if rc == 0 else \
                "échec du retrait : %s" % (err or out).strip()[-200:]
    else:
        res["dco"] = "absente"
    if "présente" in res["hpa"] + res["dco"]:
        res["a_retirer"] = True
        res["note"] = "zones cachées détectées : tapez « %s » puis « Retirer les zones », puis refaites « Préparer »" % ZONES_PHRASE
    if "retirée" in res["hpa"] + res["dco"]:
        res["note"] = "capacité modifiée : si elle n'apparaît pas, débranchez le disque puis refaites l'étape 1"
    return res


def purge(body):
    """action = plan (lecture seule), zones (retrait confirmé), start (jeton + phrase), status, ignorer (motif)."""
    sanitize, _ = _basic()
    d = _dossier(body)
    action = body.get("action") or "status"
    if action == "ignorer":
        motif = (body.get("motif") or "").strip()
        if not motif:
            raise Erreur("Indiquez pourquoi la purge logicielle n'est pas possible (disque mort…).")
        d["purge"] = {"ignoree": motif}
        return {"purge": d["purge"]}
    if action == "zones":                             # seule voie qui modifie HPA / DCO : confirmée et contrôlée
        if (body.get("confirm") or "").strip() != ZONES_PHRASE:
            raise Erreur("Tapez exactement « %s » pour retirer les zones cachées." % ZONES_PHRASE)
        problems = sanitize.safety_problems(d["device"], _protected())
        if problems:
            raise Erreur("Retrait refusé : " + " ; ".join(problems))
        d["zones"] = zones_cachees(d["device"], retirer=True)
        return {"zones": d["zones"]}
    if action == "plan":
        d["zones"] = zones_cachees(d["device"])      # lecture seule : rien n'est modifié avant confirmation
        plan = sanitize.make_plan(d["device"], body.get("method") or None, _protected())
        if plan.get("hidden_text"):                   # Windows : HPA / DCO lues par IOCTL_ATA_PASS_THROUGH
            d["zones"] = dict(plan["hidden_text"], note="retirées pendant la purge")
        keep = ("method", "label", "guarantee", "choices", "problems", "notes", "confirm_phrase", "commands", "token")
        return dict({k: plan.get(k) for k in keep}, zones=d["zones"])
    if action == "start":
        sanitize.execute(body.get("token") or "", body.get("confirm") or "", logger=None, report_dir=None,
                         protected_paths=_protected())
    st = sanitize.status()
    res = st.get("result") or {}
    if st.get("state") in ("termine", "erreur") and res.get("serial") == d["identification"]["serie"]:
        d["purge"] = dict(res, certificate=None, certificate_pdf=None)
        if res.get("hidden_areas"):
            d["zones"] = res["hidden_areas"]
    return {"state": st.get("state"), "message": st.get("message"), "progress": st.get("progress"),
            "purge": d.get("purge")}


def physique(body):
    d = _dossier(body)
    methode = body.get("methode") or ""
    if methode not in METHODES:
        raise Erreur("Méthode inconnue : choisissez parmi %s." % ", ".join(METHODES))
    if not (body.get("operateur") or "").strip():
        raise Erreur("Indiquez le nom de l'opérateur.")
    d["physique"] = {"methode": methode, "precision": body.get("precision") or "",
                     "photo": _photo(body.get("photo")), "operateur": body["operateur"].strip(),
                     "temoin": (body.get("temoin") or "").strip(), "date": body.get("date") or _now()}
    return {"physique": d["physique"]}


def emetteur(body):
    """Émetteur : celui envoyé, sinon « Mon atelier » (atelier.py) ; à défaut, Pixel's ASBL."""
    from . import atelier
    perso = body.get("emetteur") or atelier.charger()
    if not any(perso.get(k) for k in EMETTEUR):
        return dict(EMETTEUR)
    e = {k: str(perso.get(k) or "") for k in EMETTEUR}       # pas de mélange avec les coordonnées par défaut
    e["nom"] = e["nom"] or EMETTEUR["nom"]
    e["signataire"] = e["signataire"] or e["nom"]
    return e


def donnees(d, em, numero):
    """Contenu du certificat (ce que couvre l'empreinte)."""
    ident, p, phy = d["identification"], d.get("purge") or {}, d["physique"]
    v = p.get("verification") or {}
    txt = "%d/%d échantillons modifiés, %s" % (v.get("changed", 0), v.get("comparable", 0),
                                               "conforme" if v.get("ok") else "NON conforme") if v else \
        "pas de vérification logicielle"
    if v and "edges_zero" in v:
        txt += " ; premiers et derniers Mio %s" % ("à zéro" if v["edges_zero"] else "NON effacés")
    if v and v.get("full_read"):
        txt += " ; relecture intégrale : %d blocs non nuls" % v["full_read"].get("nonzero_blocks", 0)
    return {"numero": numero, "emetteur": em, "identification": ident, "zones": d.get("zones"),
            "purge": p, "physique": phy, "destination": d.get("destination") or "", "verification": txt}


def _etat(st):
    """État du disque avant/après la purge, en une ligne."""
    if not st:
        return ""
    if st.get("erreur"):
        return "illisible (%s)" % st["erreur"]
    tables = [lab for k, lab in (("mbr", "MBR"), ("gpt", "GPT principale"), ("gpt_backup", "GPT de secours"))
              if st.get(k)]
    return "style %s ; tables : %s ; volumes : %s" % (st.get("partition_style") or "inconnu",
                                                      ", ".join(tables) or "aucune",
                                                      ", ".join(st.get("volumes") or ()) or "aucun")


def empreinte(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def rendu(data, sha):
    """PDF du certificat, sections du modèle de l'annexe G de NIST SP 800-88 Rev. 1."""
    em, ident, p, phy, z = data["emetteur"], data["identification"], data["purge"], data["physique"], \
        data["zones"] or {}
    doc = pdf.Doc()
    if em.get("logo"):
        doc.img(pdf.image(em["logo"]), 140, 60)
    doc.title("Certificat de destruction de support de données", 15)
    doc.text("N° %s  -  Empreinte SHA-256 : %s" % (data["numero"], sha), 8)
    doc.text("Émetteur : %s, %s, TVA %s" % (em["nom"], em["adresse"], em["tva"]), 9)
    doc.title("Personne ayant réalisé l'assainissement (Person Performing Sanitization)")
    doc.table([("Nom", phy["operateur"]), ("Organisation", em["nom"]), ("Lieu", em["adresse"])])
    doc.title("Informations sur le support (Media Information)")
    doc.table([("Fabricant / modèle", ident["modele"]), ("N° de série", ident["serie"]),
               ("N° d'inventaire (Property Number)", ident["inventaire"]),
               ("Type de support (Media Type)", ("SSD / mémoire flash" if ident["ssd"] else "disque magnétique")
                + (" - " + ident["transport"] if ident["transport"] else "")),
               ("Capacité", "%d octets (%.1f Go)" % (ident["capacite"], ident["capacite"] / 1e9)),
               ("Origine (Media Source)", ident["origine"]),
               ("État SMART", "%s (%s)" % (ident["smart"].get("title") or "-", ident["smart"].get("verdict") or "-"))])
    doc.title("Détails de l'assainissement (Sanitization Details)")
    doc.table([("Type de méthode (Method Type)", "Purge puis destruction (Purge, Destroy)" if not p.get("ignoree")
                else "Destruction (Destroy)"),
               ("Purge logicielle (Method Used)", "non effectuée : " + p["ignoree"] if p.get("ignoree") else
                "%s, garantie %s" % (p.get("label"), p.get("guarantee"))),
               ("Méthode réellement exécutée", p.get("executed") or ""),
               ("Purge : début / fin", "%s / %s" % (p.get("started"), p.get("finished")) if p.get("started") else ""),
               ("État avant la purge", _etat(p.get("state_before"))),
               ("État après la purge", _etat(p.get("state_after"))),
               ("Étapes exécutées", " ; ".join("%s : %s" % (x.get("etape"), x.get("statut"))
                                                for x in p.get("steps") or ())),
               ("Zones cachées HPA / DCO", "HPA : %s ; DCO : %s" % (z.get("hpa", "non traité"),
                                                                   z.get("dco", "non traité"))),
               ("Destruction physique", phy["methode"] + (" - " + phy["precision"] if phy["precision"] else "")),
               ("Date et heure de destruction", phy["date"]),
               ("Outil utilisé (Tool Used)", "Mosaïk Pro (destruction certifiée) avec Mosaïk Basic"),
               ("Vérification (Verification Method)", "échantillonnage rapide (Quick Sampling) : "
                + data["verification"] + " ; destruction physique constatée visuellement"),
               ("Destination du support (Media Destination)", data["destination"] or "recyclage"),
               ("Compteurs S.M.A.R.T.", "non remis à zéro : tenus par le disque lui-même, aucun effacement ne "
                                        "peut les effacer (heures, données écrites)")])
    doc.title("Attestation et signature")
    doc.text("Je soussigné(e) atteste que les informations de ce certificat sont exactes à ma connaissance.", 9)
    doc.table([("Signataire pour l'émetteur", em["signataire"]), ("Opérateur", phy["operateur"]),
               ("Signature", "\n\n"), ("Date", phy["date"][:10])])
    doc.title("Validation (témoin)")
    doc.table([("Nom", phy["temoin"] or "aucun témoin déclaré"), ("Signature", "\n\n")])
    doc.text(T["dest_mention"], 8)
    for label, path in (("Photo du support (identification)", ident["photo"]),
                        ("Photo après destruction physique", phy["photo"])):
        if path:
            doc.title(label, 10)
            doc.img(pdf.image(path), 300, 220)
    return doc.bytes()


def certificat(body):
    d = _dossier(body)
    if "physique" not in d:
        raise Erreur("Terminez d'abord l'étape 3 (destruction physique).")
    if not d.get("purge"):
        raise Erreur("Terminez d'abord l'étape 2 (purge logicielle) ou indiquez pourquoi elle est impossible.")
    d["destination"] = body.get("destination") or ""
    reg = _lire_registre()
    numero = d.get("numero")
    while not numero or numero in reg:
        numero = "MP-%s-%s" % (datetime.date.today().strftime("%Y%m%d"), secrets.token_hex(4).upper())
    data = donnees(d, emetteur(body), numero)
    sha = empreinte(data)
    out = os.path.join(stockage._data_dir(), "certificats", numero + ".pdf")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with stockage.ecriture_atomique(out) as f:
        f.write(rendu(data, sha))
    reg[numero] = {"date": _now(), "sha256": sha, "serie": d["identification"]["serie"],
                   "modele": d["identification"]["modele"], "emetteur": data["emetteur"]["nom"], "pdf": out}
    stockage._write(_registre(), reg)
    d["numero"] = numero
    return {"numero": numero, "sha256": sha, "pdf": out}


def telecharger(body):
    e = _lire_registre().get((body or {}).get("numero") or "")
    if not e or not os.path.isfile(e["pdf"]):
        raise Erreur("Certificat introuvable.")
    with open(e["pdf"], "rb") as f:
        return {"nom": os.path.basename(e["pdf"]), "type": "application/pdf",
                "pdf_base64": base64.b64encode(f.read()).decode()}


def verifier(body):
    body = body or {}
    e = _lire_registre().get(body.get("numero") or "")
    ok = bool(e) and (not body.get("sha256") or body["sha256"].lower() == e["sha256"])
    return {"ok": ok, "certificat": e if ok else None}


def _route(fn):
    def handler(body=None):
        try:
            return 200, fn(body or {})
        except Erreur as e:
            return 400, {"erreur": str(e)}
        except Exception as e:  # noqa: BLE001 (erreurs de Basic : SanitizeError, ValueError…)
            return 400, {"erreur": str(e) or T["err_inconnue"]}
    return handler


def register(app):
    global _APP
    _APP = app
    for etape, fn in (("identification", identification), ("purge", purge), ("physique", physique),
                      ("certificat", certificat)):
        app.add_route("POST", "/api/pro/destruction/" + etape, _route(fn))
    app.add_route("GET", "/api/pro/destruction/pdf", _route(telecharger))
    app.add_route("GET", "/api/pro/destruction/verifier", _route(verifier))
    app.add_route("GET", "/api/pro/destruction/ecran", lambda body=None: (200, {"etapes": T["dest_etapes"]}))
