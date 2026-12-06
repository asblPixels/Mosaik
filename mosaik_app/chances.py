# -*- coding: utf-8 -*-
"""« Chances de récupération » : diagnostic rapide (moins de 10 s), en lecture seule, AVANT toute analyse longue.

Combine quatre indices, chacun recueilli dans son propre fil avec une échéance commune :
  - la santé S.M.A.R.T. (turbo.health) ;
  - le type de support : SSD avec TRIM actif (les fichiers supprimés y sont souvent remis à zéro par le disque) ;
  - l'état du système de fichiers (turbo.fs_detect) ;
  - une sonde de lecture : 1 Mio au début, au milieu et à la fin (zones illisibles, lenteur).
Un indice qui n'arrive pas à temps vaut « inconnu » : le verdict reste donné, sans attendre.

`evaluer()` est pure (testable sans matériel) : verdict « bonnes » / « moyennes » / « faibles », une raison et un
conseil sous forme de codes, traduits par l'interface (ui/js/guidage.js), et les réglages à imposer (image d'abord,
lecture inversée). Rien n'est jamais écrit sur la source.
"""

import os
import re
import subprocess
import threading
import time

WINDOWS = os.name == "nt"
SCENARIOS = ("supprimes", "formate", "illisible", "partition", "bruit", "carte")
NIVEAUX = ("faibles", "moyennes", "bonnes")
DELAI = 8.0                     # secondes : la réponse arrive toujours avant 10 s
SONDE = 1 << 20                 # 1 Mio lu à chaque point de la sonde
LENT = 2.0                      # secondes pour 1 Mio : au-delà, le disque est jugé « très lent »

# Point de départ selon la situation décrite par l'utilisateur (avant les indices matériels).
BASE = {"supprimes": ("bonnes", "supprimes"), "formate": ("moyennes", "formate"),
        "illisible": ("moyennes", "illisible"), "partition": ("bonnes", "partition"),
        "bruit": ("moyennes", "bruit"), "carte": ("bonnes", "carte")}


def _baisser(niveau, crans=1):
    return NIVEAUX[max(0, NIVEAUX.index(niveau) - crans)]


def evaluer(scenario, sante=None, support=None, fs=None, lecture=None):
    """Verdict à partir des indices (chacun peut être None = inconnu).

    sante   : {"verdict": "bon" | "surveiller" | "critique" | "inconnu"}
    support : {"ssd": bool|None, "trim": bool|None, "usb": bool}
    fs      : résultat de turbo.fs_detect.detect ({"cle", "lecture_noms", "erreur"})
    lecture : {"debut_ok": bool, "illisibles": int, "lent": bool}
    Renvoie {"niveau", "raison", "conseil", "image", "inverse", "facteurs"}.
    """
    if scenario not in BASE:
        scenario = "supprimes"
    niveau, raison = BASE[scenario]
    sante, support, fs, lecture = sante or {}, support or {}, fs or {}, lecture or {}
    image = scenario == "bruit"
    inverse = False
    facteurs = []
    v = sante.get("verdict") or "inconnu"
    facteurs.append(["sante", v])
    ssd, trim, usb = support.get("ssd"), support.get("trim"), bool(support.get("usb"))
    facteurs.append(["support", "ssd_trim" if ssd and trim and not usb else "ssd" if ssd
                     else "hdd" if ssd is False else "inconnu"])
    cle = fs.get("cle")
    facteurs.append(["fs", "erreur" if fs.get("erreur") else "noms" if cle and fs.get("lecture_noms")
                     else "reconnu" if cle else "inconnu" if not fs else "absent"])
    illisible = lecture.get("debut_ok") is False or (lecture.get("illisibles") or 0) > 0
    facteurs.append(["lecture", "illisible" if illisible else "lent" if lecture.get("lent")
                     else "ok" if lecture else "inconnu"])

    # Situation x système de fichiers.
    if scenario == "illisible" and cle and fs.get("lecture_noms") and cle not in ("gpt", "mbr"):
        niveau, raison = "bonnes", "structure_lisible"
    elif scenario in ("supprimes", "carte") and fs and not cle and not fs.get("erreur"):
        niveau, raison = "moyennes", "fs_absent"

    # SSD avec TRIM actif (pas derrière un adaptateur USB, qui ne transmet presque jamais TRIM) : dit honnêtement.
    trim_actif = bool(ssd and trim and not usb)
    if trim_actif and scenario in ("supprimes", "formate"):
        niveau, raison = "faibles", "trim"
    elif trim_actif and scenario == "partition":
        niveau, raison = _baisser(niveau), "trim_partition"

    # Matériel : chaque signe de faiblesse impose l'image d'abord.
    if illisible:
        image = True
        inverse = lecture.get("debut_ok") is False
        niveau = _baisser(niveau)
        if raison != "trim":
            raison = "debut_illisible" if inverse else "zones_illisibles"
    if v == "critique":
        image = True
        niveau = _baisser(niveau) if not illisible else niveau
        if raison not in ("trim", "debut_illisible", "zones_illisibles"):
            raison = "sante_critique"
    elif v == "surveiller":
        image = True
        if raison in BASE.get(scenario, ()) or raison in ("structure_lisible", "fs_absent"):
            raison = "sante_surveiller"
    if lecture.get("lent"):
        image = True
        if raison in (BASE[scenario][1], "structure_lisible", "fs_absent"):
            raison = "lent"

    conseil = "image" if image else "trim" if raison == "trim" else "direct"
    return {"niveau": niveau, "raison": raison, "conseil": conseil, "image": image, "inverse": inverse,
            "facteurs": facteurs}


# ── Recueil des indices (chacun lit seulement) ──

def _run(args, timeout):
    """Commande sans shell ni fenêtre ; sortie texte ou "" en cas d'échec."""
    try:
        p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout,
                           universal_newlines=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return p.stdout or ""
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return ""


def trim_windows(sortie):
    """`fsutil behavior query DisableDeleteNotify` : 0 = TRIM actif. None si illisible."""
    m = re.search(r"NTFS\s+DisableDeleteNotify\s*=\s*(\d)", sortie or "", re.I) \
        or re.search(r"DisableDeleteNotify\s*=\s*(\d)", sortie or "", re.I)
    return None if not m else m.group(1) == "0"


def media_windows(sortie):
    """`Get-PhysicalDisk … MediaType,BusType` en JSON : (ssd, usb)."""
    import json
    try:
        d = json.loads(sortie or "null")
    except ValueError:
        return None, False
    if isinstance(d, list):
        d = d[0] if d else None
    if not isinstance(d, dict):
        return None, False
    mt, bus = str(d.get("MediaType", "")).lower(), str(d.get("BusType", "")).lower()
    ssd = True if mt in ("ssd", "4") else False if mt in ("hdd", "3") else None
    usb = bus in ("usb", "7", "sd", "12", "mmc", "13")
    return ssd, usb


def support_linux(nom, sysfs="/sys/block"):
    """SSD et TRIM d'après sysfs (rotational, discard_max_bytes)."""
    def lire(*p):
        try:
            with open(os.path.join(sysfs, nom, *p)) as fh:
                return fh.read().strip()
        except (OSError, ValueError):
            return None
    rot, disc = lire("queue", "rotational"), lire("queue", "discard_max_bytes")
    lien = ""
    try:
        lien = os.path.realpath(os.path.join(sysfs, nom))
    except OSError:
        pass
    return {"ssd": None if rot is None else rot == "0",
            "trim": None if disc is None else disc.isdigit() and int(disc) > 0,
            "usb": "/usb" in lien}


def support_de(disque, dev=None):
    """Type de support du disque physique `disque` (chemin), `dev` = entrée de la liste des disques."""
    dev = dev or {}
    usb = (dev.get("tran") or "").lower() in ("usb", "sd", "mmc") or bool(dev.get("removable"))
    if WINDOWS:
        m = re.match(r"^\\\\\.\\PhysicalDrive(\d+)$", disque or "", re.I)
        if not m:
            return {"ssd": None, "trim": None, "usb": usb}
        ssd, usb2 = media_windows(_run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                        "Get-PhysicalDisk | Where-Object DeviceId -eq '%s' | Select-Object "
                                        "MediaType,BusType | ConvertTo-Json -Compress" % m.group(1)], 6))
        trim = trim_windows(_run(["fsutil", "behavior", "query", "DisableDeleteNotify"], 4)) if ssd else None
        return {"ssd": ssd, "trim": trim, "usb": usb or usb2}
    s = support_linux(os.path.basename(disque or ""))
    s["usb"] = s["usb"] or usb
    return s


def sonde_lecture(chemin, source_cls=None):
    """Lit 1 Mio au début, au milieu et à la fin. Renvoie {"debut_ok", "illisibles", "lent", "fs"}."""
    if source_cls is None:
        from .source import Source as source_cls
    from turbo import fs_detect
    src = source_cls(chemin)
    try:
        taille = src.size
        res = {"debut_ok": True, "illisibles": 0, "lent": False}
        for i, off in enumerate((0, max(0, taille // 2 - SONDE // 2), max(0, taille - SONDE))):
            avant, t0 = src.bad_sectors, time.time()
            src.read(off, SONDE)
            if time.time() - t0 > LENT:
                res["lent"] = True
            if src.bad_sectors > avant:
                res["illisibles"] += src.bad_sectors - avant
                if i == 0:
                    res["debut_ok"] = False
        res["fs"] = fs_detect.detect(src)
        return res
    finally:
        src.close()


def diagnostiquer(source, scenario, devices, sante_fn=None, support_fn=None, sonde_fn=None, delai=DELAI):
    """Diagnostic complet de `source` (disque de `devices` ou fichier image), en moins de `delai` secondes.

    Les trois recueils tournent en parallèle ; ce qui n'est pas prêt à l'échéance est ignoré (« inconnu »).
    """
    if sante_fn is None:
        from turbo import health
        sante_fn = health.check
    support_fn = support_fn or support_de
    sonde_fn = sonde_fn or sonde_lecture
    dev = next((d for d in devices if d.get("path") == source), None)
    disque = dev
    if dev and dev.get("parent"):
        disque = next((d for d in devices if d.get("name") == dev["parent"]), dev)
    res = {}

    def tache(nom, fn, *a):
        try:
            res[nom] = fn(*a)
        except Exception:                          # un indice manquant ne bloque jamais le verdict
            res[nom] = None
    fils = [threading.Thread(target=tache, args=("lecture", sonde_fn, source), daemon=True)]
    if disque:
        fils.append(threading.Thread(target=tache, args=("sante", sante_fn, disque["path"]), daemon=True))
        fils.append(threading.Thread(target=tache, args=("support", support_fn, disque["path"], disque), daemon=True))
    fin = time.time() + delai
    for f in fils:
        f.start()
    for f in fils:
        f.join(max(0.0, fin - time.time()))
    lecture = res.get("lecture") or None
    fs = (lecture or {}).pop("fs", None) if lecture else None
    sante = res.get("sante")
    if sante and not sante.get("available", True):
        sante = None
    r = evaluer(scenario, sante, res.get("support"), fs, lecture)
    if not dev:                                    # fichier image : c'est déjà une copie, rien à imager d'abord
        r.update(image=False, inverse=False, conseil="trim" if r["conseil"] == "trim" else "direct")
    r["image_source"] = not bool(dev)
    r["fs_nom"] = (fs or {}).get("nom") or ""
    r["sante_titre"] = (sante or {}).get("title") or ""
    r["incomplet"] = [n for n in ("lecture", "sante", "support") if n not in res and (n == "lecture" or disque)]
    return r
