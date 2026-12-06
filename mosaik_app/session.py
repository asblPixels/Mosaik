# -*- coding: utf-8 -*-
"""Session d'analyse `.mosaik` : enregistre les résultats d'une analyse (source, réglages, fichiers trouvés avec
leurs positions, carte des secteurs) pour les rouvrir plus tard sans relancer l'analyse.

Format : JSON compressé (gzip), champ `controle` = SHA-256 du contenu. Un fichier de session venu d'ailleurs
n'est PAS fiable : à la lecture tout est vérifié (taille bornée, types, statuts, empreintes, chemins des fichiers
obligatoirement DANS le dossier de résultats). L'ouverture est refusée si la source a changé (taille ou numéros
de série différents) : les positions enregistrées ne vaudraient plus rien. La source n'est que lue.
"""
import datetime
import gzip
import hashlib
import json
import math
import os
import re
import zlib

from .config import MAP_CELLS, VERSION

FORMAT = "mosaik-session"
VERSION_SESSION = 1
EXTENSION = ".mosaik"
MAX_FICHIER = 64 << 20            # fichier compressé
MAX_BRUT = 512 << 20              # JSON décompressé (protection contre les « bombes » de compression)
MAX_FICHIERS = 2000000
STATUTS = ("complet", "reconstruit", "partiel", "intact", "probable", "écrasé ?", "vide")
CHAMPS_DATE = ("mtime", "crtime", "atime")
REGLAGES = {"types": list, "tsk": bool, "carve": bool, "aligned": bool, "dedup": bool, "include_live": bool,
            "clone": bool, "retries": int, "chunk": int, "scrape": int, "reverse": bool, "cluster": int,
            "max_gap": int, "min_size": int, "zone_debut": int, "zone_taille": int, "native": bool}
_HEX = re.compile(r"^[0-9a-f]*$")
_EXT = re.compile(r"^[a-z0-9_+-]{0,16}$")
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


class SessionInvalide(ValueError):
    """Session refusée (message clair, en français)."""


# ── Identité de la source ──

def identite(chemin):
    """Taille et « numéros de série » d'une source (lecture seule) : identifiant du disque (GUID GPT ou
    signature MBR) et numéros de série / UUID des volumes. Change si le disque est remplacé, repartitionné
    ou reformaté."""
    from turbo import fs_detect, partitions
    from .source import Source
    src = Source(chemin)
    try:
        an = partitions.analyze(src, probe=False)
        parts = [an["scheme"]]
        g = an.get("gpt") or an.get("gpt_backup")
        if g and g.get("disk_guid"):
            parts.append("gpt:" + str(g["disk_guid"]))
        s0 = src.read(0, 512)
        if an["scheme"] == "MBR" and len(s0) >= 512:
            parts.append("mbr:%s" % s0[440:444].hex())
        vols = [(p["start"], p["size"]) for p in an["partitions"][:32]] or [(0, src.size)]
        for debut, taille in vols:
            d = fs_detect.detect(src, debut, taille)
            det, cle = d.get("details") or {}, d.get("cle") or "?"
            serie = det.get("serie") or det.get("uuid") or ""
            if cle in ("fat12", "fat16", "fat32", "exfat"):                  # numéro de série du secteur de démarrage
                b = src.read(debut, 512)
                pos = {"fat32": 67, "exfat": 100}.get(cle, 39)
                serie = b[pos:pos + 4][::-1].hex().upper() if len(b) >= pos + 4 else ""
            parts.append("%d:%s:%s" % (debut, cle, serie))
        return {"taille": int(src.size), "serie": "|".join(parts)}
    finally:
        src.close()


# ── Écriture ──

def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _controle(payload):
    return hashlib.sha256(_canon(payload).encode("utf-8")).hexdigest()


def _dans(dossier, chemin):
    """Chemin relatif de `chemin` dans `dossier` (séparateur « / »), ou None s'il est en dehors."""
    if not chemin or not dossier:
        return None
    racine, abs_ = os.path.realpath(dossier), os.path.realpath(chemin)
    if not abs_.startswith(racine + os.sep):
        return None
    return os.path.relpath(abs_, racine).replace(os.sep, "/")


def contenu(job, ident):
    """Dictionnaire de session (sans le champ de contrôle) à partir de la tâche terminée."""
    dossier = job.out_dir
    fichiers = []
    for f in job.files:
        x = {k: f.get(k) for k in ("name", "cat", "ext", "size", "status", "frags", "offset", "note", "cell", "md5",
                                    "sha256", "known", "origin") + CHAMPS_DATE}
        x["path"] = _dans(dossier, f.get("path")) or ""
        fichiers.append(x)
    cfg = getattr(job, "cfg", None) or {}
    return {"format": FORMAT, "version": VERSION_SESSION, "application": VERSION,
            "cree": datetime.datetime.now().replace(microsecond=0).isoformat(),
            "source": {"chemin": job.source, "taille": ident["taille"], "serie": ident["serie"]},
            "reglages": {k: cfg[k] for k in REGLAGES if k in cfg and isinstance(cfg[k], REGLAGES[k])},
            "resultats": {"dossier": dossier, "taille": int(job.size), "carte": "".join(job.cells),
                          "compteurs": dict(job.counts), "doublons": int(job.dups), "illisibles": int(job.bad),
                          "fichiers": fichiers}}


def enregistrer(job, chemin="", ident=None, meme_disque=None):
    """Écrit la session de la tâche terminée. Renvoie le chemin du fichier créé (jamais d'écrasement)."""
    if job.running:
        raise SessionInvalide("Une analyse est en cours : attendez la fin ou arrêtez-la.")
    if job.kind != "recup" or not job.source or job.phase not in ("termine", "arrete") or not job.out_dir:
        raise SessionInvalide("Aucune analyse terminée à enregistrer.")
    chemin = os.path.expanduser((chemin or "").strip())
    if not chemin:
        chemin = os.path.join(job.out_dir, "analyse-%s%s" % (datetime.datetime.now().strftime("%Y%m%d-%H%M%S"), EXTENSION))
    if not chemin.lower().endswith(EXTENSION):
        chemin += EXTENSION
    parent = os.path.dirname(os.path.abspath(chemin))
    if not os.path.isdir(parent):
        raise SessionInvalide("Dossier introuvable : %s" % parent)
    if meme_disque and meme_disque(job.source, parent):
        raise SessionInvalide("Ce dossier est sur le disque analysé : choisissez un autre disque.")
    try:
        ident = ident or identite(job.source)
    except OSError as e:
        raise SessionInvalide("Source illisible (%s) : branchez le disque analysé pour enregistrer." % e)
    payload = contenu(job, ident)
    data = gzip.compress(json.dumps(dict(payload, controle=_controle(payload)), ensure_ascii=False,
                                    allow_nan=False).encode("utf-8"), 6)
    try:
        with open(chemin, "xb") as fh:
            fh.write(data)
    except FileExistsError:
        raise SessionInvalide("Ce fichier existe déjà : choisissez un autre nom.")
    return chemin


# ── Lecture (fichier non fiable) ──

def _ent(v, mini=0, maxi=1 << 62, quoi="nombre"):
    if isinstance(v, bool) or not isinstance(v, int) or not mini <= v <= maxi:
        raise SessionInvalide("Session invalide : %s incorrect." % quoi)
    return v


def _txt(v, maxi, quoi, ctrl=False):
    if not isinstance(v, str) or len(v) > maxi or "\x00" in v or (not ctrl and _CTRL.search(v)):
        raise SessionInvalide("Session invalide : %s incorrect." % quoi)
    return v


def _date(v):
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not -1e10 < v < 1e11:
        raise SessionInvalide("Session invalide : date incorrecte.")
    return v


def _relatif(rel, racine):
    """Chemin absolu d'un fichier de résultats, garanti à l'intérieur de `racine` ; '' si vide."""
    rel = _txt(rel, 4096, "chemin de fichier")
    if not rel:
        return ""
    morceaux = rel.replace("\\", "/").split("/")
    if rel.startswith(("/", "\\")) or ":" in rel or any(m in ("", ".", "..") for m in morceaux):
        raise SessionInvalide("Session refusée : chemin de fichier hors du dossier de résultats (%s)." % rel[:80])
    abs_ = os.path.realpath(os.path.join(racine, *morceaux))
    if not abs_.startswith(racine + os.sep):
        raise SessionInvalide("Session refusée : chemin de fichier hors du dossier de résultats (%s)." % rel[:80])
    return abs_


def _fichier(x, i, racine, taille):
    if not isinstance(x, dict):
        raise SessionInvalide("Session invalide : fichier n° %d." % i)
    nom = _txt(x.get("name"), 255, "nom de fichier")
    if not nom or "/" in nom or "\\" in nom or ":" in nom or nom in (".", ".."):
        raise SessionInvalide("Session invalide : nom de fichier incorrect.")
    ext = _txt(x.get("ext") or "", 16, "extension")
    if not _EXT.match(ext):
        raise SessionInvalide("Session invalide : extension incorrecte.")
    statut = x.get("status")
    if statut not in STATUTS:
        raise SessionInvalide("Session invalide : état de fichier inconnu.")
    md5, sha = _txt(x.get("md5") or "", 32, "empreinte"), _txt(x.get("sha256") or "", 64, "empreinte")
    if len(md5) not in (0, 32) or len(sha) not in (0, 64) or not _HEX.match(md5 + sha):
        raise SessionInvalide("Session invalide : empreinte incorrecte.")
    if not isinstance(x.get("known", False), bool):
        raise SessionInvalide("Session invalide : indicateur « connu » incorrect.")
    f = {"id": i, "name": nom, "cat": _txt(x.get("cat") or "Autres", 64, "catégorie"), "ext": ext,
         "size": _ent(x.get("size"), 0, 1 << 50, "taille de fichier"), "status": statut,
         "frags": _ent(x.get("frags", 0), 0, 10 ** 6, "nombre de fragments"),
         "offset": _ent(x.get("offset", -1), -1, max(taille, 0), "position sur le disque"),
         "note": _txt(x.get("note") or "", 2000, "note", ctrl=True), "cell": _ent(x.get("cell", -1), -1, MAP_CELLS - 1, "case"),
         "md5": md5, "sha256": sha, "known": bool(x.get("known", False)),
         "origin": _txt(x.get("origin") or "", 4096, "chemin d'origine")}
    for k in CHAMPS_DATE:
        f[k] = _date(x.get(k))
    f["path"] = _relatif(x.get("path") or "", racine)
    if f["path"] and not os.path.isfile(f["path"]):
        f["note"] = (f["note"] + " ; " if f["note"] else "") + "fichier absent du dossier de résultats"
        f["path"] = ""
    return f


def lire(chemin):
    """Lit et vérifie une session. Renvoie un dict propre ; lève SessionInvalide sinon."""
    chemin = os.path.expanduser((chemin or "").strip())
    if not chemin.lower().endswith(EXTENSION) or not os.path.isfile(chemin):
        raise SessionInvalide("Choisissez un fichier de session %s existant." % EXTENSION)
    if os.path.getsize(chemin) > MAX_FICHIER:
        raise SessionInvalide("Fichier de session trop gros.")
    with open(chemin, "rb") as fh:
        brut = fh.read(MAX_FICHIER + 1)
    try:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        texte = d.decompress(brut, MAX_BRUT + 1)
        if len(texte) > MAX_BRUT or not d.eof or d.unused_data:
            raise SessionInvalide("Fichier de session trop gros ou mal formé.")
        obj = json.loads(texte.decode("utf-8"), parse_constant=lambda c: None)
    except (zlib.error, UnicodeDecodeError, ValueError) as e:
        if isinstance(e, SessionInvalide):
            raise
        raise SessionInvalide("Ce fichier n'est pas une session Mosaïk lisible.")
    if not isinstance(obj, dict) or obj.get("format") != FORMAT:
        raise SessionInvalide("Ce fichier n'est pas une session Mosaïk.")
    if obj.get("version") != VERSION_SESSION:
        raise SessionInvalide("Version de session non prise en charge.")
    controle = obj.pop("controle", None)
    try:
        attendu = _controle(obj)
    except (TypeError, ValueError):
        raise SessionInvalide("Session invalide.")
    if not isinstance(controle, str) or controle != attendu:
        raise SessionInvalide("Session refusée : le contenu a été modifié (contrôle d'intégrité incorrect).")
    src, res, reg = obj.get("source"), obj.get("resultats"), obj.get("reglages")
    if not isinstance(src, dict) or not isinstance(res, dict) or not isinstance(reg, dict):
        raise SessionInvalide("Session incomplète.")
    source = {"chemin": _txt(src.get("chemin"), 1024, "source"), "taille": _ent(src.get("taille"), 1, quoi="taille"),
              "serie": _txt(src.get("serie"), 8192, "numéro de série")}
    if not source["chemin"]:
        raise SessionInvalide("Session incomplète : source absente.")
    reglages = {}
    for k, v in reg.items():
        typ = REGLAGES.get(k)
        if typ is None or not isinstance(v, typ) or (typ is int and isinstance(v, bool)):
            raise SessionInvalide("Session invalide : réglage « %s » inconnu ou incorrect." % str(k)[:40])
        if typ is list and not all(isinstance(t, str) and len(t) <= 32 for t in v[:1000]) or (typ is list and len(v) > 1000):
            raise SessionInvalide("Session invalide : liste des types incorrecte.")
        reglages[k] = v
    dossier = _txt(res.get("dossier") or "", 1024, "dossier de résultats")
    if not dossier or not os.path.isdir(dossier):
        dossier = os.path.dirname(os.path.abspath(chemin))       # dossier déplacé : session rangée dedans
    racine = os.path.realpath(dossier)
    carte = _txt(res.get("carte"), MAP_CELLS, "carte des secteurs")
    if len(carte) != MAP_CELLS or not set(carte) <= set("0123456789"):
        raise SessionInvalide("Session invalide : carte des secteurs incorrecte.")
    cpt = res.get("compteurs")
    if not isinstance(cpt, dict) or len(cpt) > 200:
        raise SessionInvalide("Session invalide : compteurs incorrects.")
    compteurs = {_txt(k, 64, "catégorie"): _ent(v, 0, MAX_FICHIERS, "compteur") for k, v in cpt.items()}
    liste = res.get("fichiers")
    if not isinstance(liste, list) or len(liste) > MAX_FICHIERS:
        raise SessionInvalide("Session invalide : liste des fichiers incorrecte.")
    taille = _ent(res.get("taille"), 0, quoi="taille")
    fichiers = [_fichier(x, i, racine, taille) for i, x in enumerate(liste)]
    return {"source": source, "reglages": reglages, "dossier": racine, "taille": taille, "carte": carte,
            "compteurs": compteurs, "doublons": _ent(res.get("doublons", 0), quoi="doublons"),
            "illisibles": _ent(res.get("illisibles", 0), quoi="secteurs illisibles"), "fichiers": fichiers,
            "cree": _txt(obj.get("cree") or "", 40, "date")}


def ouvrir(chemin, job, ident=identite):
    """Rouvre une session dans la tâche `job` (résultats affichés sans relancer l'analyse). Renvoie un résumé."""
    if job.running:
        raise SessionInvalide("Une tâche est en cours : attendez la fin ou arrêtez-la.")
    s = lire(chemin)
    try:
        actuelle = ident(s["source"]["chemin"])
    except (OSError, ValueError):
        raise SessionInvalide("Source introuvable ou illisible : %s. Branchez le disque ou l'image d'origine."
                              % s["source"]["chemin"])
    if actuelle["taille"] != s["source"]["taille"] or actuelle["serie"] != s["source"]["serie"]:
        raise SessionInvalide("La source a changé depuis l'enregistrement (taille ou numéro de série différents) : "
                              "ouverture refusée, les positions enregistrées ne correspondraient plus.")
    job.reset()
    with job.lock:
        job.kind, job.source, job.size, job.pos = "recup", s["source"]["chemin"], s["taille"], s["taille"]
        job.out_dir, job.cells, job.files, job.counts = s["dossier"], list(s["carte"]), s["fichiers"], s["compteurs"]
        job.dups, job.bad, job.cfg = s["doublons"], s["illisibles"], dict(s["reglages"], source=s["source"]["chemin"])
        job.hashes = {f["sha256"]: f["name"] for f in s["fichiers"] if f["sha256"]}
    job.phase = "termine"
    job.say("Analyse rouverte : %s (%d fichier(s), enregistrée le %s)" % (os.path.basename(chemin), len(s["fichiers"]),
                                                                          s["cree"] or "?"), "OK", "SESSION")
    return {"ok": True, "source": job.source, "fichiers": len(job.files), "dossier": job.out_dir}
