"""Écran « Fichiers supprimés récemment » : lecture seule du journal des modifications NTFS (turbo.fs_usn).

Le disque, la partition ou l'image est ouvert en lecture seule ; chaque volume NTFS trouvé est lu.
"""
import datetime
import re

ECRAN = {
    "titre": "Fichiers supprimés récemment",
    "aide": "Lit le journal des modifications de Windows (NTFS) pour lister les fichiers supprimés ou renommés "
            "récemment : nom, dossier d'origine, date et raison. Rien n'est écrit sur le disque. Utile pour savoir "
            "quoi chercher, même quand Windows a déjà réutilisé la place du fichier.",
    "champs": [
        {"id": "source", "label": "Disque, partition ou image",
         "aide": "Ex. E: ou \\\\.\\PhysicalDrive2 sous Windows, /dev/sdb sous Linux, ou le chemin d'une image .img."},
        {"id": "filtre", "label": "Filtrer (facultatif)",
         "aide": "Ne montre que les noms ou dossiers contenant ce texte (ex. .docx, Photos)."},
    ],
    "actions": [
        {"id": "lister", "label": "Lister les suppressions",
         "aide": "Lit le journal (les 64 derniers Mo au plus) et affiche les suppressions, renommages et mises à la "
                 "corbeille, du plus récent au plus ancien."},
    ],
}

LIGNES_MAX = 1000


def _chemin_source(s):
    s = (s or "").strip().strip('"')
    if re.match(r"^[A-Za-z]:\\?$", s):                 # lettre de lecteur : volume brut Windows
        return "\\\\.\\" + s[:2].upper()
    return s


def _date(t):
    try:
        return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError, TypeError):
        return "?"


def volumes_ntfs(src):
    """Volumes NTFS du support : [(octet, étiquette, volume)]."""
    from turbo import fs_undelete, partitions
    offs = []
    try:
        an = partitions.analyze(src)
        offs = [(p["start"], "partition %d" % p["index"] if p["index"] else "volume") for p in an["partitions"]]
    except Exception:   # noqa: BLE001 — table illisible : on tente le volume entier
        offs = []
    if not offs:
        offs = [(0, "volume")]
    out = []
    for off, lab in offs:
        v = fs_undelete.open_volume(src, off)
        if v is not None and v.kind == "NTFS":
            out.append((off, lab, v))
    return out


def lister(source, filtre="", ouvrir=None):
    chemin = _chemin_source(source)
    if not chemin:
        return {"ok": False, "message": "Indiquez un disque, une partition ou une image."}
    if ouvrir is None:
        from mosaik_app.source import Source as ouvrir
    try:
        src = ouvrir(chemin)
    except (OSError, ValueError) as e:
        return {"ok": False, "message": "Impossible d'ouvrir %s en lecture : %s" % (chemin, e)}
    from turbo.fs_usn import Journal
    try:
        vols = volumes_ntfs(src)
        if not vols:
            return {"ok": False, "message": "Aucun volume NTFS trouvé : le journal des modifications n'existe que sous NTFS."}
        f = (filtre or "").strip().lower()
        lignes, total, sans = [], 0, 0
        for _off, lab, v in vols:
            j = Journal(v)
            if not j.trouve:
                sans += 1
                lignes.append("%s : pas de journal des modifications (désactivé ou effacé)." % lab)
                continue
            rec = j.recents()
            if f:
                rec = [x for x in rec if f in x["chemin"].lower()]
            total += len(rec)
            lignes.append("%s : %d événement(s) lus, %d suppression(s) ou renommage(s)%s." % (
                lab, len(j.evenements), len(rec), " (filtrés)" if f else ""))
            for x in rec:
                if len(lignes) >= LIGNES_MAX:
                    break
                etat = {"présente": " — récupérable avec son nom (Récupérer les fichiers supprimés)",
                        "réutilisée": " — place réutilisée : chercher le contenu par la recherche profonde"}.get(x["mft"], "")
                lignes.append("%s  %-18s %s%s%s" % (_date(x["date"]), x["action"], x["chemin"],
                                                   " (dossier)" if x["est_dossier"] else "", etat))
                if x["note"] and x["action"] != "supprimé":
                    lignes.append("      " + x["note"])
        if len(lignes) >= LIGNES_MAX:
            lignes.append("… liste limitée à %d lignes : utilisez le filtre." % LIGNES_MAX)
        if not total and sans == len(vols):
            return {"ok": False, "message": "Le journal des modifications est absent sur ce support.", "lignes": lignes}
        return {"ok": True, "message": "%d fichier(s) supprimé(s) ou renommé(s) trouvé(s) dans le journal." % total,
                "lignes": lignes}
    finally:
        try:
            src.close()
        except Exception:   # noqa: BLE001
            pass


def action(nom, v):
    """Point d'entrée de l'écran générique. Ne lève jamais."""
    try:
        if nom == "lister":
            return lister((v or {}).get("source"), (v or {}).get("filtre"))
    except Exception:   # noqa: BLE001
        return {"ok": False, "message": "Lecture du journal impossible pour le moment."}
    return {"ok": False, "message": "Action inconnue."}
