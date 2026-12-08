"""« Mon atelier » : nom, adresse, TVA, signataire et logo imprimés sur les certificats de destruction.
Le logo est copié dans le dossier de Mosaïk Pro : le certificat ne dépend plus du fichier d'origine."""
import os
import shutil

from . import stockage, pdf

CHAMPS = ("nom", "adresse", "tva", "signataire", "email", "telephone")
LOGO_MAX = 2 * 1024 * 1024

ECRAN = {
    "titre": "Mon atelier — certificats à votre logo",
    "aide": "Ces informations et votre logo apparaissent sur chaque certificat de destruction et en tête des rapports clients. "
            "Laissez vide pour garder Pixel's ASBL comme émetteur.",
    "champs": [
        {"id": "nom", "label": "Nom de l'atelier", "aide": "Tel qu'il doit apparaître sur le certificat."},
        {"id": "adresse", "label": "Adresse", "aide": "Rue, numéro, code postal, ville, pays."},
        {"id": "tva", "label": "N° d'entreprise / TVA", "aide": "Ex. BE0123456789."},
        {"id": "signataire", "label": "Signataire", "aide": "Personne responsable qui signe les certificats."},
        {"id": "email", "label": "E-mail (facultatif)", "aide": "Affiché dans l'en-tête des rapports clients."},
        {"id": "telephone", "label": "Téléphone (facultatif)", "aide": "Affiché dans l'en-tête des rapports clients."},
        {"id": "logo", "label": "Logo (fichier PNG ou JPEG)", "aide": "Chemin complet du fichier, 2 Mo au plus. Ex. C:\\Users\\moi\\Images\\logo.png"},
    ],
    "actions": [
        {"id": "voir", "label": "Voir les réglages", "aide": "Affiche l'émetteur actuel des certificats."},
        {"id": "enregistrer", "label": "Enregistrer", "aide": "Enregistre l'atelier et copie le logo."},
        {"id": "effacer", "label": "Revenir à Pixel's ASBL", "aide": "Supprime vos réglages d'atelier."},
    ],
}


def _dir():
    return os.path.join(stockage._data_dir(), "atelier")


def charger():
    """Réglages enregistrés, ou {} (alors l'émetteur reste Pixel's ASBL)."""
    d = stockage._read(os.path.join(_dir(), "atelier.json")) or {}
    logo = os.path.join(_dir(), d.get("logo_fichier", "")) if d.get("logo_fichier") else ""
    out = {k: str(d.get(k) or "") for k in CHAMPS}
    out["logo"] = logo if logo and os.path.isfile(logo) else ""
    return out if out["nom"] else {}


def enregistrer(v):
    nom = (v.get("nom") or "").strip()
    if not nom:
        return {"ok": False, "message": "Le nom de l'atelier est obligatoire."}
    d = {k: (v.get(k) or "").strip()[:200] for k in CHAMPS}
    os.makedirs(_dir(), exist_ok=True)
    src = (v.get("logo") or "").strip().strip('"')
    if src:
        if not os.path.isfile(src) or os.path.getsize(src) > LOGO_MAX:
            return {"ok": False, "message": "Logo introuvable ou trop lourd (2 Mo au plus)."}
        try:
            with open(src, "rb") as f:
                data = f.read(LOGO_MAX + 1)
            if len(data) > LOGO_MAX:
                raise ValueError("Logo trop lourd")
            ext = ".png" if data.startswith(b"\x89PNG") else ".jpg"
            (pdf.png if ext == ".png" else pdf.jpeg)(data)
        except Exception:
            return {"ok": False, "message": "Le logo doit être une image PNG ou JPEG."}
        with stockage.ecriture_atomique(os.path.join(_dir(), "logo" + ext)) as f:
            f.write(data)
        d["logo_fichier"] = "logo" + ext
    else:
        d["logo_fichier"] = (stockage._read(os.path.join(_dir(), "atelier.json")) or {}).get("logo_fichier", "")
    stockage._write(os.path.join(_dir(), "atelier.json"), d)
    return {"ok": True, "message": "Enregistré : vos certificats porteront le nom et le logo de %s." % nom}


def action(nom, v):
    try:
        if nom == "voir":
            a = charger()
            if not a:
                return {"ok": True, "message": "Émetteur actuel : Pixel's ASBL (réglage par défaut)."}
            return {"ok": True, "message": "Émetteur actuel : %s" % a["nom"],
                    "lignes": [a["adresse"], a["tva"], a["email"], a["telephone"], "Signataire : " + a["signataire"], "Logo : " + (a["logo"] or "aucun")]}
        if nom == "enregistrer":
            return enregistrer(v)
        if nom == "effacer":
            shutil.rmtree(_dir(), ignore_errors=True)
            return {"ok": True, "message": "Réglages supprimés : Pixel's ASBL redevient l'émetteur."}
    except OSError:
        return {"ok": False, "message": "Impossible d'écrire les réglages de l'atelier."}
    return {"ok": False, "message": "Action inconnue."}
