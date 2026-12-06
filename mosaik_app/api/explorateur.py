# -*- coding: utf-8 -*-
"""Contrôleur « Explorateur » : détection légère des supports branchés, aperçu texte / hexadécimal
d'un fichier retrouvé, récupération sélective (copie des fichiers cochés vers un dossier choisi).

La récupération sélective ne lit que les fichiers déjà extraits dans le dossier de sortie : le disque
analysé n'est jamais ouvert ici, et donc jamais écrit. Le dossier choisi doit être sur un autre disque."""

import os
import shutil

from ..config import WINDOWS
from ..disques import same_physical_device
from ..job import JOB
from .routes import route

APERCU_TEXTE = 64 * 1024       # octets lus pour un aperçu texte
APERCU_HEXA = 1024             # octets lus pour un aperçu hexadécimal
TEXTE = {"txt", "csv", "tsv", "log", "ini", "cfg", "conf", "json", "xml", "html", "htm", "md", "eml", "mbox",
         "rtf", "svg", "srt", "vcf", "ics", "py", "js", "css", "sh", "bat", "ps1", "sql", "yaml", "yml"}


# ── Détection d'un support branché ──

def _empreinte_windows(ouvrir=None, lecteurs=None):
    """Disques physiques présents (\\\\.\\PhysicalDriveN ouverts sans aucun droit d'accès : rien n'est lu)
    et masque des lettres de lecteur. Sans PowerShell : quelques microsecondes."""
    if ouvrir is None or lecteurs is None:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.CreateFileW.restype = ctypes.c_void_p
        invalide = ctypes.c_void_p(-1).value

        def ouvrir(chemin):
            h = k32.CreateFileW(chemin, 0, 3, None, 3, 0, None)     # accès 0, partage lecture+écriture, OPEN_EXISTING
            if h in (None, invalide):
                return False
            k32.CloseHandle(ctypes.c_void_p(h))
            return True
        lecteurs = k32.GetLogicalDrives
    presents = [i for i in range(32) if ouvrir("\\\\.\\PhysicalDrive%d" % i)]
    return "w:%s:%x" % (",".join(map(str, presents)), lecteurs() & 0xFFFFFFFF)


def _empreinte_linux(racine="/sys/block"):
    parts = []
    try:
        noms = sorted(os.listdir(racine))
    except OSError:
        return "l:"
    for n in noms:
        if n.startswith(("loop", "ram", "zram")):
            continue
        try:
            with open(os.path.join(racine, n, "size")) as fh:
                parts.append("%s=%s" % (n, fh.read().strip()))
        except OSError:
            parts.append(n)
    return "l:" + ",".join(parts)


def empreinte():
    """Signature bon marché de l'ensemble des supports branchés : change quand on en branche ou retire un."""
    try:
        return _empreinte_windows() if WINDOWS else _empreinte_linux()
    except Exception:
        return ""


@route("GET", "/api/devices/empreinte")
def _empreinte(q):
    return 200, {"empreinte": empreinte()}


# ── Aperçu texte / hexadécimal ──

def _fiche(fid):
    try:
        fid = int(fid)
        if fid < 0:
            return None
        return JOB.files[fid]
    except (ValueError, IndexError, TypeError):
        return None


def apercu(rec):
    """Aperçu d'un fichier retrouvé : texte lisible si c'en est un, sinon les premiers octets en hexadécimal."""
    with open(rec["path"], "rb") as f:
        data = f.read(APERCU_TEXTE)
    taille = os.path.getsize(rec["path"])
    if rec.get("ext") in TEXTE or (data and b"\x00" not in data[:4096]):
        try:
            txt = data.decode("utf-8")
        except UnicodeDecodeError as e:
            # coupure au milieu d'un caractère en fin de bloc : on garde le début ; sinon Windows-1252
            txt = data[:e.start].decode("utf-8") if e.start > len(data) - 4 else (
                data.decode("cp1252", "replace") if rec.get("ext") in TEXTE else None)
        if txt is not None:
            debut = txt[:4096]
            lisible = sum(1 for c in debut if c.isprintable() or c in "\r\n\t") / max(1, len(debut))
            if lisible > 0.9:
                return {"mode": "texte", "texte": txt, "taille": taille, "tronque": taille > len(data)}
    b = data[:APERCU_HEXA]
    lignes = ["%08X  %-47s  %s" % (i, " ".join("%02X" % x for x in b[i:i + 16]),
                                   "".join(chr(x) if 32 <= x < 127 else "." for x in b[i:i + 16]))
              for i in range(0, len(b), 16)]
    return {"mode": "hexa", "lignes": lignes, "taille": taille, "tronque": taille > len(b)}


@route("GET", "/api/apercu", outil="recuperation")
def _apercu(q):
    rec = _fiche((q.get("id") or ["-1"])[0])
    if not rec or not rec.get("path"):
        return 404, {"erreur": "Fichier introuvable.", "code": "not_found"}
    try:
        return 200, apercu(rec)
    except OSError as e:
        return 400, {"erreur": "Lecture impossible : %s" % e}


# ── Récupération sélective ──

def _relatif(rec):
    """Chemin relatif dans le dossier choisi : arborescence d'origine si connue, sinon Type/EXT/nom."""
    from turbo.fs_undelete import safe_component
    if rec.get("origin"):
        parts = [p for p in rec["origin"].replace("\\", "/").split("/") if p]
    else:
        parts = [rec.get("cat") or "Autres", (rec.get("ext") or "").upper() or "_", rec.get("name") or "fichier"]
    return [safe_component(p) for p in parts] or ["_"]


def recuperer_selection(ids, dest, source=None, fichiers=None, meme_disque=same_physical_device):
    """Copie les fichiers retrouvés choisis (identifiants) vers `dest`. Lit uniquement les fichiers déjà
    extraits ; refuse un dossier situé sur le disque analysé. Renvoie (code, corps)."""
    fichiers = JOB.files if fichiers is None else fichiers
    source = JOB.source if source is None else source
    dest = os.path.expanduser((dest or "").strip())
    if not dest:
        return 400, {"erreur": "Choisissez un dossier de destination.", "code": "bad_request"}
    if not isinstance(ids, list) or not ids:
        return 400, {"erreur": "Aucun fichier sélectionné.", "code": "bad_request"}
    if source and meme_disque(source, dest):
        return 400, {"erreur": "Le dossier choisi est sur le disque analysé ! Choisissez un autre disque "
                               "(clé USB, disque externe…) pour ne rien écraser."}
    try:
        os.makedirs(dest, exist_ok=True)
    except OSError as e:
        return 400, {"erreur": "Dossier de destination impossible : %s" % e}
    racine = os.path.realpath(dest)
    copies, octets, manquants, utilises = 0, 0, [], set()
    for i in ids:
        try:
            i = int(i)
            rec = fichiers[i] if i >= 0 else None
        except (ValueError, IndexError, TypeError):
            rec = None
        if not rec or not rec.get("path") or not os.path.isfile(rec["path"]):
            manquants.append(i)
            continue
        cible = os.path.join(racine, *_relatif(rec))
        if not os.path.realpath(cible).startswith(racine + os.sep):
            manquants.append(i)
            continue
        base, ext = os.path.splitext(cible)
        k = 2
        while cible.lower() in utilises or os.path.exists(cible):
            if os.path.exists(cible) and os.path.realpath(cible) == os.path.realpath(rec["path"]):
                break                                       # déjà à cet endroit (dossier de sortie choisi)
            cible = "%s (%d)%s" % (base, k, ext)
            k += 1
        utilises.add(cible.lower())
        if os.path.exists(cible):
            copies += 1
            octets += os.path.getsize(cible)
            continue
        try:
            os.makedirs(os.path.dirname(cible), exist_ok=True)
            shutil.copy2(rec["path"], cible)
        except OSError:
            manquants.append(i)
            continue
        copies += 1
        octets += os.path.getsize(cible)
    if copies:
        JOB.say("Sélection : %d fichier(s) copié(s) vers %s" % (copies, racine), "OK", "SELECT")
    return 200, {"ok": True, "copies": copies, "octets": octets, "manquants": manquants, "dest": racine}


@route("POST", "/api/selection/recuperer", outil="recuperation")
def _recuperer(body):
    return recuperer_selection(body.get("ids"), body.get("dest"))
