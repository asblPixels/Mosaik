"""Déverrouillage de volumes chiffrés avec une clé CONNUE (jamais de force brute).

Windows : BitLocker (Get-BitLockerVolume / Unlock-BitLocker). Linux : LUKS (cryptsetup, en lecture seule).
Recherche des clés de récupération BitLocker (48 chiffres) dans les fichiers d'un dossier.
La clé ne passe que par l'entrée standard de la commande : jamais en argument, jamais dans un journal.
"""
import json
import os
import re
import subprocess
import sys

WINDOWS = sys.platform == "win32"
CLE_RECUP = re.compile(r"\b\d{6}(?:-\d{6}){7}\b")
GUID = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
EXTS = (".txt", ".bek", ".log", ".md", ".csv", ".json", ".xml", ".htm", ".html")

ECRAN = {
    "titre": "Déverrouillage BitLocker / LUKS / VeraCrypt",
    "aide": "Ouvre un volume chiffré dont vous connaissez le mot de passe ou la clé de récupération, "
            "pour en récupérer les fichiers. Mosaïk ne devine jamais une clé : sans elle, les données restent illisibles.",
    "champs": [
        {"id": "volume", "label": "Volume", "aide": "Windows : lettre du lecteur (ex. E:). Linux : partition LUKS (ex. /dev/sdb2)."},
        {"id": "cle", "label": "Mot de passe ou clé de récupération", "type": "password",
         "aide": "Clé BitLocker : 48 chiffres en 8 groupes (123456-123456-…). Elle n'est ni enregistrée ni journalisée."},
        {"id": "dossier", "label": "Dossier où chercher une clé", "aide": "Ex. une clé USB ou une sauvegarde : Mosaïk y cherche les fichiers de clé de récupération BitLocker."},
    ],
    "actions": [
        {"id": "lister", "label": "Lister les volumes chiffrés", "aide": "Affiche les volumes chiffrés et leur état (verrouillé ou non)."},
        {"id": "deverrouiller", "label": "Déverrouiller", "aide": "Ouvre le volume avec la clé saisie (lecture seule sous Linux)."},
        {"id": "veracrypt", "label": "Ouvrir avec VeraCrypt", "aide": "Volume ou conteneur VeraCrypt, monté en lecture seule (VeraCrypt doit être installé)."},
        {"id": "chercher", "label": "Chercher une clé", "aide": "Cherche des clés de récupération BitLocker dans le dossier indiqué."},
    ],
}


def _run(cmd, secret=None, env=None, timeout=60):
    r = subprocess.run(cmd, input=secret, capture_output=True, text=True, timeout=timeout, env=env,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def _ps(script, secret=None, env=None):
    return _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], secret, env)


def lister():
    if WINDOWS:
        code, out, err = _ps("Get-BitLockerVolume | Select-Object MountPoint,LockStatus,VolumeStatus,"
                             "EncryptionPercentage | ConvertTo-Json -Compress")
        if code:
            return {"ok": False, "message": "BitLocker indisponible sur ce PC (édition Famille ou droits insuffisants)."}
        vols = json.loads(out or "[]")
        vols = vols if isinstance(vols, list) else [vols]
        lignes = ["%s — %s, %s %% chiffré" % (v.get("MountPoint"), "verrouillé" if str(v.get("LockStatus")) in ("1", "Locked") else "ouvert",
                                             v.get("EncryptionPercentage")) for v in vols]
    else:
        code, out, err = _run(["lsblk", "-J", "-o", "PATH,FSTYPE,SIZE,MOUNTPOINT"])
        devs = json.loads(out or "{}").get("blockdevices", []) if not code else []
        flat, todo = [], list(devs)
        while todo:
            d = todo.pop()
            flat.append(d)
            todo += d.get("children") or []
        lignes = ["%s — %s, %s" % (d["path"], "LUKS" if d.get("fstype") == "crypto_LUKS" else "BitLocker (à ouvrir sous Windows)",
                                     d.get("size"))
                  for d in flat if d.get("fstype") in ("crypto_LUKS", "BitLocker")]
    return {"ok": True, "message": "%d volume(s) chiffré(s)." % len(lignes), "lignes": lignes}


def deverrouiller(volume, cle):
    volume, cle = (volume or "").strip(), (cle or "").strip()
    if not cle:
        return {"ok": False, "message": "Saisissez le mot de passe ou la clé de récupération."}
    if WINDOWS:
        if not re.fullmatch(r"[A-Za-z]:", volume):
            return {"ok": False, "message": "Volume attendu : une lettre de lecteur, par exemple E:"}
        script = ("$s=[Console]::In.ReadLine(); $m=$env:MOSAIK_VOLUME;"
                  " if ($s -match '^\\d{6}(-\\d{6}){7}$') { Unlock-BitLocker -MountPoint $m -RecoveryPassword $s -EA Stop | Out-Null }"
                  " else { Unlock-BitLocker -MountPoint $m -Password (ConvertTo-SecureString $s -AsPlainText -Force) -EA Stop | Out-Null }")
        code, out, err = _ps(script, cle + "\n", dict(os.environ, MOSAIK_VOLUME=volume.upper()))
        if code:
            return {"ok": False, "message": "Échec : clé incorrecte ou volume non BitLocker."}
        return {"ok": True, "message": "%s est ouvert : choisissez-le comme source dans Mosaïk." % volume.upper()}
    if not re.fullmatch(r"/dev/[A-Za-z0-9/_-]+", volume):
        return {"ok": False, "message": "Volume attendu : une partition, par exemple /dev/sdb2"}
    nom = "mosaik_" + re.sub(r"[^A-Za-z0-9]", "_", volume[5:])
    code, out, err = _run(["cryptsetup", "open", "--readonly", "--key-file=-", volume, nom], cle)
    if code:
        return {"ok": False, "message": "Échec : clé incorrecte, volume non LUKS ou cryptsetup absent."}
    return {"ok": True, "message": "Ouvert en lecture seule : /dev/mapper/%s (choisissez-le comme source)." % nom}


VC_WIN = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "VeraCrypt", "VeraCrypt.exe")


def veracrypt(volume, cle):
    """Monte un volume VeraCrypt en lecture seule. Linux : mot de passe par l'entrée standard."""
    volume, cle = (volume or "").strip(), (cle or "").strip()
    if not volume or not cle or volume.startswith("-") or any(c in volume for c in '"\n\r'):
        return {"ok": False, "message": "Indiquez le volume (ou le fichier conteneur) et le mot de passe."}
    if WINDOWS:
        if not os.path.isfile(VC_WIN):
            return {"ok": False, "message": "VeraCrypt n'est pas installé (veracrypt.fr)."}
        libres = [l for l in "MNOPQRSTUVWXYZ" if not os.path.exists(l + ":\\")]
        if not libres:
            return {"ok": False, "message": "Aucune lettre de lecteur libre."}
        # Sous Windows, VeraCrypt n'accepte le mot de passe qu'en argument (/p) : processus administrateur,
        # illisible par les programmes non élevés ; il n'est jamais journalisé.
        code, out, err = _run([VC_WIN, "/v", volume, "/l", libres[0], "/m", "ro", "/p", cle, "/q", "/s", "/b"], timeout=300)
        if code:
            return {"ok": False, "message": "Échec : mot de passe incorrect ou volume non VeraCrypt."}
        return {"ok": True, "message": "Ouvert en lecture seule sur %s: — choisissez-le comme source." % libres[0]}
    point = "/mnt/mosaik_vc_" + re.sub(r"[^A-Za-z0-9]", "_", volume)[-40:]
    try:
        os.makedirs(point, exist_ok=True)
        code, out, err = _run(["veracrypt", "--text", "--non-interactive", "--stdin", "-m=ro", "--pim=0",
                               "--keyfiles=", "--protect-hidden=no", volume, point], cle + "\n", timeout=300)
    except FileNotFoundError:
        return {"ok": False, "message": "VeraCrypt n'est pas installé (paquet veracrypt)."}
    if code:
        return {"ok": False, "message": "Échec : mot de passe incorrect ou volume non VeraCrypt."}
    return {"ok": True, "message": "Ouvert en lecture seule dans %s." % point}


def chercher(dossier, limite=20000):
    if not dossier or not os.path.isdir(dossier):
        return {"ok": False, "message": "Dossier introuvable."}
    trouves, vus = [], 0
    for racine, _, fichiers in os.walk(dossier):
        for f in fichiers:
            if vus >= limite:
                break
            if not f.lower().endswith(EXTS):
                continue
            vus += 1
            p = os.path.join(racine, f)
            try:
                if os.path.getsize(p) > 1 << 20:
                    continue
                with open(p, "rb") as fh:
                    raw = fh.read()
                txt = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8", "replace")
            except (OSError, UnicodeError):
                continue
            ids = GUID.findall(txt)
            for k in CLE_RECUP.findall(txt):
                trouves.append("%s — ID %s — %s" % (p, ids[0] if ids else "?", k))
    return {"ok": True, "message": "%d clé(s) trouvée(s) dans %d fichier(s) lu(s)." % (len(trouves), vus), "lignes": trouves[:200]}


def action(nom, v):
    """Point d'entrée de l'écran générique. Ne lève jamais."""
    try:
        if nom == "lister":
            return lister()
        if nom == "deverrouiller":
            return deverrouiller(v.get("volume"), v.get("cle"))
        if nom == "veracrypt":
            return veracrypt(v.get("volume"), v.get("cle"))
        if nom == "chercher":
            return chercher((v.get("dossier") or "").strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"ok": False, "message": "Commande système indisponible ou trop lente."}
    return {"ok": False, "message": "Action inconnue."}
