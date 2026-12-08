"""Clonage de disque, découpage/recollage d'image et formatage de volume (écran générique).

Le clonage réutilise le moteur de Mosaïk Basic (turbo.imager.RescueReader : zones saines d'abord,
grattage, carte .map pour reprendre) et les garde-fous de l'effacement (turbo.sanitize).
Aucun shell : les commandes reçoivent une liste d'arguments validés ; sous Windows, les valeurs
passent au script PowerShell par variables d'environnement du processus enfant.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import threading

from . import stockage

WINDOWS = sys.platform == "win32"
GO = 1000 ** 3                                   # « Go » décimal : 4 Go < limite FAT32 (4 Gio - 1)
BLOC = 4 << 20
FS = {"ntfs": ("NTFS", ["mkfs.ntfs", "-Q", "-L"]), "exfat": ("exFAT", ["mkfs.exfat", "-L"]),
      "fat32": ("FAT32", ["mkfs.vfat", "-F", "32", "-n"])}

ECRAN = {
    "titre": "Disques : clonage, découpage et formatage",
    "aide": "Clone un disque secteur par secteur (zones saines d'abord, reprise possible), découpe une image "
            "en morceaux (clé FAT32) ou formate un volume. Toute écriture exige une phrase de confirmation.",
    "champs": [
        {"id": "source", "label": "Disque source", "aide": "Chemin affiché par « Lister » (ex. /dev/sdb ou \\\\.\\PhysicalDrive1)."},
        {"id": "destination", "label": "Disque destination", "aide": "Disque qui sera ENTIÈREMENT écrasé, au moins aussi grand que la source."},
        {"id": "fichier", "label": "Fichier image", "aide": "Découper : l'image. Recoller : le premier morceau (nom.001)."},
        {"id": "taille", "label": "Taille des morceaux (Go)", "aide": "Ex. 4 pour une clé FAT32 (4 Go = 4 000 000 000 octets)."},
        {"id": "dossier", "label": "Dossier de sortie", "aide": "Facultatif : par défaut, le dossier du fichier."},
        {"id": "volume", "label": "Volume à formater", "aide": "Windows : lettre (ex. E:). Linux : partition (ex. /dev/sdb1). Jamais un disque entier."},
        {"id": "systeme", "label": "Système de fichiers", "aide": "ntfs, exfat ou fat32."},
        {"id": "nom", "label": "Nom du volume", "aide": "Lettres, chiffres, espace, - et _ (11 caractères au plus en FAT32)."},
        {"id": "confirmation", "label": "Phrase de confirmation",
         "aide": "Recopiez exactement la phrase demandée (ex. CLONER VERS <modèle>, FORMATER <volume>)."},
    ],
    "actions": [
        {"id": "lister", "label": "Lister les disques", "aide": "Disques, taille, modèle et raisons de refus éventuelles."},
        {"id": "cloner", "label": "Cloner", "aide": "Copie secteur par secteur source → destination, en arrière-plan."},
        {"id": "etat", "label": "État", "aide": "Progression du clonage ou du découpage en cours."},
        {"id": "arreter", "label": "Arrêter", "aide": "Arrête la tâche ; un clonage relancé reprend où il s'était arrêté."},
        {"id": "decouper", "label": "Découper", "aide": "Découpe l'image en nom.001, nom.002… + nom.sha256."},
        {"id": "recoller", "label": "Recoller", "aide": "Recolle les morceaux et vérifie l'empreinte SHA-256."},
        {"id": "formater", "label": "Formater", "aide": "Formatage rapide du volume (NTFS, exFAT ou FAT32)."},
    ],
}

_ETAT = {"actif": False, "tache": "", "fait": 0, "total": 0, "ok": None, "message": "Aucune tâche."}
_VERROU = threading.Lock()
_STOP = threading.Event()


def _basic():
    """Modules de Mosaïk Basic (remplacés dans les tests) : (sanitize, RescueReader)."""
    from turbo import sanitize
    from turbo.imager import RescueReader
    return sanitize, RescueReader


def _protected():
    try:
        from mosaik_app.api.effacement import _sanitize_protected
        return list(_sanitize_protected())
    except Exception as exc:
        raise ValueError("Impossible de vérifier les dossiers protégés.") from exc


def _job():
    try:
        from mosaik_app.job import JOB
        return JOB
    except Exception:
        return None


def _arret():
    """Arrêt demandé ? Attend pendant la pause de Mosaïk Basic (JOB.should_stop)."""
    job = _job()
    if job is not None and getattr(job, "paused", False) and job.should_stop():
        return True
    return _STOP.is_set()


def _run(cmd, env=None, timeout=600):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def _go(n):
    return "%.1f Go" % (n / GO)


# --- Tâche de fond ------------------------------------------------------------

def _lancer(tache, fn, total):
    with _VERROU:
        if _ETAT["actif"]:
            return {"ok": False, "message": "Une tâche est déjà en cours (%s)." % _ETAT["tache"]}
        _STOP.clear()
        _ETAT.update(actif=True, tache=tache, fait=0, total=total, ok=None, message=tache + " en cours…")

    def corps():
        try:
            ok, msg = fn()
        except Exception as e:                   # jamais de trace brute : message lisible
            ok, msg = False, "Échec : %s" % (e.__class__.__name__ if not str(e) else e)
        with _VERROU:
            _ETAT.update(actif=False, ok=ok, message=msg)
    threading.Thread(target=corps, daemon=True).start()
    return {"ok": True, "message": tache + " lancé(e) : suivez la progression avec « État »."}


def _avance(fait, total=None):
    _ETAT["fait"] = fait
    if total is not None:
        _ETAT["total"] = total


def etat():
    e = dict(_ETAT)
    pct = 100.0 * e["fait"] / e["total"] if e["total"] else 0.0
    lignes = ["%s : %.1f %% (%s / %s)" % (e["tache"], pct, _go(e["fait"]), _go(e["total"]))] if e["tache"] else []
    return {"ok": e["ok"] is not False, "message": e["message"], "lignes": lignes}


def arreter():
    _STOP.set()
    return {"ok": True, "message": "Arrêt demandé."}


# --- Lister / cloner ----------------------------------------------------------

def lister():
    sanitize, _ = _basic()
    ds = sanitize.candidates()
    lignes = ["%s — %s — %s%s" % (d["path"], d.get("model") or "?", _go(d.get("size") or 0),
                                   (" — refusé en destination : " + "; ".join(d["problems"])) if d.get("problems") else "")
              for d in ds]
    return {"ok": True, "message": "%d disque(s)." % len(ds), "lignes": lignes}


def phrase_clonage(d):
    return "CLONER VERS %s" % (d.get("model") or d.get("serial") or d["path"])


def verifier_clonage(source, destination):
    """(src, dst, problèmes) — les disques viennent de la liste de Basic, jamais d'une saisie libre."""
    sanitize, _ = _basic()
    ds = {d["path"]: d for d in sanitize.candidates()}
    src, dst = ds.get((source or "").strip()), ds.get((destination or "").strip())
    if not src or not dst:
        return src, dst, ["source et destination doivent être des disques affichés par « Lister »"]
    probs = []
    if src["path"] == dst["path"] or os.path.realpath(src["path"]) == os.path.realpath(dst["path"]):
        probs.append("la source et la destination sont le même disque")
    if int(dst.get("size") or 0) < int(src.get("size") or 0):
        probs.append("destination plus petite que la source (%s < %s)" % (_go(dst.get("size") or 0), _go(src.get("size") or 0)))
    job = _job()
    if job is not None and getattr(job, "running", False):
        probs.append("une récupération ou un tri est en cours dans Mosaïk")
    probs += list(sanitize.safety_problems(dst["path"], _protected()))
    return src, dst, sorted(set(probs))


def _vers_disque(base):
    class VersDisque(base):
        """RescueReader qui écrit sur un disque existant (ni création ni troncature)."""
        def _open_out(self):
            if self.out_image and self.out_fd is None:
                self.out_fd = os.open(self.out_image, os.O_RDWR | getattr(os, "O_BINARY", 0))
    return VersDisque


def _verrouiller(dst):
    """Windows : verrouille et démonte les volumes de la destination. Renvoie une fonction de libération."""
    if not WINDOWS:
        return lambda: None
    from turbo import sanitize_win as sw
    be = sw.backend()
    held = sw.lock_disk_volumes(be, sw.disk_number(dst))

    def liberer():
        for h in held:
            be.unlock_volume(h)
    return liberer


def cloner(source, destination, confirmation):
    src, dst, probs = verifier_clonage(source, destination)
    if probs:
        return {"ok": False, "message": "Clonage refusé.", "lignes": probs}
    phrase = phrase_clonage(dst)
    if (confirmation or "").strip() != phrase:
        return {"ok": False, "message": "Tapez exactement : %s" % phrase}
    _, rescue = _basic()
    def identite(disque):
        return tuple(disque.get(champ) for champ in ("path", "serial", "model", "size"))

    identites = identite(src), identite(dst)
    carte = None
    if all(str(disque.get("serial") or "").strip() for disque in (src, dst)):
        empreinte = hashlib.sha256(json.dumps(identites, ensure_ascii=True).encode("ascii")).hexdigest()
        carte = os.path.join(stockage._data_dir(), "clonage-v2-%s.map" % empreinte)

    def travail():
        source_actuelle, destination_actuelle, problemes = verifier_clonage(source, destination)
        if problemes:
            return False, "Clonage refusé : " + " ; ".join(problemes)
        if (identite(source_actuelle), identite(destination_actuelle)) != identites:
            return False, "Clonage annulé : la source ou la destination a changé."
        if carte is not None:
            os.makedirs(os.path.dirname(carte), exist_ok=True)
        liberer = _verrouiller(dst["path"])
        try:
            rd = _vers_disque(rescue)(src["path"], out_image=dst["path"], map_path=carte, retries=2, stop=_arret)
            rd.progress = _avance
            st = rd.run()
        finally:
            liberer()
        if st.get("interrompu"):
            if carte is None:
                return False, "Clonage interrompu : la prochaine copie repartira du début (identité des disques incomplète)."
            return False, "Clonage interrompu : relancez-le pour reprendre."
        if st.get("hs"):
            return True, "Clonage terminé : %d octet(s) illisible(s) laissés tels quels." % st["hs"]
        return True, "Clonage terminé sans erreur."
    return _lancer("Clonage", travail, int(src.get("size") or 0))


# --- Découper / recoller ------------------------------------------------------

def _copier(f_in, f_out, n, h, fait):
    while n:
        b = f_in.read(min(BLOC, n))
        if not b:
            raise OSError("Le fichier source est plus court que prévu.")
        if _arret():
            raise InterruptedError("arrêt demandé")
        f_out.write(b)
        h.update(b)
        n -= len(b)
        fait += len(b)
        _avance(fait)
    return fait


def decouper_fichier(fichier, taille, dossier=None):
    """Synchrone : nom.001… + nom.sha256 (format sha256sum, empreinte de l'image entière)."""
    total = os.path.getsize(fichier)
    nom = os.path.basename(fichier)
    sortie = dossier or os.path.dirname(os.path.abspath(fichier))
    nb = max(1, -(-total // taille))
    if nb > 999:
        raise ValueError("plus de 999 morceaux : augmentez la taille")
    cibles = [os.path.join(sortie, "%s.%03d" % (nom, i + 1)) for i in range(nb)] + [os.path.join(sortie, nom + ".sha256")]
    if any(os.path.exists(c) for c in cibles):
        raise ValueError("des morceaux existent déjà dans %s" % sortie)
    _avance(0, total)
    h, fait = hashlib.sha256(), 0
    crees = []
    try:
        with open(fichier, "rb") as f:
            for c in cibles[:-1]:
                with open(c, "xb") as o:
                    crees.append(c)
                    fait = _copier(f, o, min(taille, total - fait), h, fait)
        with open(cibles[-1], "x", encoding="utf-8", newline="\n") as o:
            crees.append(cibles[-1])
            o.write("%s  %s\n" % (h.hexdigest(), nom))
    except BaseException:
        for c in crees:                          # pas de morceaux partiels laissés derrière
            if os.path.exists(c):
                os.remove(c)
        raise
    return nb, h.hexdigest()


def recoller_fichier(premier, dossier=None):
    """Synchrone : recolle nom.001, nom.002… et vérifie nom.sha256. Renvoie (chemin, conforme)."""
    m = re.fullmatch(r"(.+)\.(\d{3}|sha256)", premier)
    base = m.group(1) if m else premier
    with open(base + ".sha256", "rb") as f:
        debut = f.read(65)
    if not re.fullmatch(rb"[0-9a-fA-F]{64}(?:\s)?", debut):
        raise ValueError("Empreinte SHA-256 absente ou invalide.")
    attendu = debut[:64].decode("ascii").lower()
    parts, i = [], 1
    while os.path.isfile("%s.%03d" % (base, i)):
        parts.append("%s.%03d" % (base, i))
        i += 1
    if not parts:
        raise ValueError("aucun morceau %s.001 trouvé" % os.path.basename(base))
    cible = os.path.join(dossier or os.path.dirname(os.path.abspath(base)), os.path.basename(base))
    morceaux = [(p, os.path.getsize(p)) for p in parts]
    _avance(0, sum(taille for _, taille in morceaux))
    h, fait = hashlib.sha256(), 0
    cree = False
    try:
        with open(cible, "xb") as o:
            cree = True
            for p, taille in morceaux:
                with open(p, "rb") as f:
                    fait = _copier(f, o, taille, h, fait)
    except BaseException:
        if cree:
            os.remove(cible)
        raise
    return cible, h.hexdigest() == attendu


def _fichier(v):
    f = (v.get("fichier") or "").strip()
    d = (v.get("dossier") or "").strip() or None
    if not f or not os.path.isfile(f):
        raise ValueError("fichier introuvable")
    if d and not os.path.isdir(d):
        raise ValueError("dossier de sortie introuvable")
    return f, d


def decouper(v):
    f, d = _fichier(v)
    try:
        go = float(str(v.get("taille") or "").replace(",", "."))
    except ValueError:
        go = 0
    if not 0.001 <= go <= 10000:
        return {"ok": False, "message": "Taille des morceaux : un nombre de Go, par exemple 4."}

    def travail():
        nb, sha = decouper_fichier(f, int(go * GO), d)
        return True, "%d morceau(x) créé(s), SHA-256 %s…" % (nb, sha[:16])
    return _lancer("Découpage", travail, os.path.getsize(f))


def recoller(v):
    f, d = _fichier(v)

    def travail():
        cible, ok = recoller_fichier(f, d)
        return ok, ("Image recollée et vérifiée : %s" % cible) if ok else \
            "EMPREINTE DIFFÉRENTE : %s est corrompu, ne l'utilisez pas." % cible
    return _lancer("Recollage", travail, 0)


# --- Formater -----------------------------------------------------------------

_PS_FORMAT = (
    "$ErrorActionPreference='Stop'; $l=$env:MOSAIK_LETTRE;"
    " $p=Get-Partition -DriveLetter $l; $d=Get-Disk -Number $p.DiskNumber;"
    " if ($p.IsBoot -or $p.IsSystem -or $d.IsBoot -or $d.IsSystem) { exit 3 }"
    " Format-Volume -DriveLetter $l -FileSystem $env:MOSAIK_FS -NewFileSystemLabel $env:MOSAIK_NOM"
    " -Confirm:$false -Force | Out-Null")


def phrase_formatage(volume):
    return "FORMATER %s" % volume


def formater(volume, systeme, nom, confirmation):
    volume, systeme, nom = (volume or "").strip(), (systeme or "").strip().lower(), (nom or "").strip()
    if systeme not in FS:
        return {"ok": False, "message": "Système de fichiers : ntfs, exfat ou fat32."}
    if not re.fullmatch(r"[A-Za-z0-9 _-]{0,%d}" % (11 if systeme == "fat32" else 32), nom):
        return {"ok": False, "message": "Nom du volume : lettres, chiffres, espace, - et _ (11 caractères au plus en FAT32)."}
    if WINDOWS:
        if not re.fullmatch(r"[A-Za-z]:", volume):
            return {"ok": False, "message": "Volume attendu : une lettre de lecteur, par exemple E:"}
        volume = volume.upper()
        probs = ["le dossier %s est sur ce volume" % p for p in _protected()
                 if os.path.abspath(p).upper().startswith(volume)]
    else:
        if not re.fullmatch(r"/dev/[A-Za-z0-9_-]+", volume):
            return {"ok": False, "message": "Volume attendu : une partition, par exemple /dev/sdb1"}
        if not os.path.exists("/sys/class/block/%s/partition" % volume[5:]):
            return {"ok": False, "message": "%s n'est pas une partition : un disque entier n'est jamais formaté ici." % volume}
        sanitize, _ = _basic()
        from turbo.sanitize import PARTITION_PROBLEM
        probs = [p for p in sanitize.safety_problems(volume, _protected()) if p != PARTITION_PROBLEM]
    if probs:
        return {"ok": False, "message": "Formatage refusé.", "lignes": sorted(set(probs))}
    if (confirmation or "").strip() != phrase_formatage(volume):
        return {"ok": False, "message": "Tapez exactement : %s" % phrase_formatage(volume)}
    if WINDOWS:
        code, out, err = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_FORMAT],
                              env=dict(os.environ, MOSAIK_LETTRE=volume[0], MOSAIK_FS=FS[systeme][0], MOSAIK_NOM=nom))
        if code == 3:
            return {"ok": False, "message": "Formatage refusé : volume sur le disque système."}
    else:
        code, out, err = _run(FS[systeme][1] + [nom or "MOSAIK", volume])
    if code:
        return {"ok": False, "message": "Échec du formatage (volume utilisé, taille non prise en charge ou outil absent)."}
    return {"ok": True, "message": "%s formaté en %s." % (volume, FS[systeme][0])}


def action(nom, v):
    """Point d'entrée de l'écran générique. Ne lève jamais."""
    try:
        if nom == "lister":
            return lister()
        if nom == "cloner":
            return cloner(v.get("source"), v.get("destination"), v.get("confirmation"))
        if nom == "etat":
            return etat()
        if nom == "arreter":
            return arreter()
        if nom == "decouper":
            return decouper(v)
        if nom == "recoller":
            return recoller(v)
        if nom == "formater":
            return formater(v.get("volume"), v.get("systeme"), v.get("nom"), v.get("confirmation"))
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return {"ok": False, "message": "Échec : %s" % e}
    except Exception:
        return {"ok": False, "message": "Erreur inattendue."}
    return {"ok": False, "message": "Action inconnue."}
