"""Copier depuis un téléphone ou une tablette (Android en MTP, iPhone/iPad via le protocole Apple).

Limite (dite dans l'interface) : seuls les fichiers que l'appareil EXPOSE sont copiés. Ce n'est ni la mémoire
brute ni les fichiers supprimés.

Sécurité : lecture seule sur l'appareil (copie, jamais déplacement ni suppression), sortie refusée si elle
se trouve sur l'appareil, tous les noms venant de l'appareil sont nettoyés avant de devenir un chemin local.
Windows : PowerShell (Shell.Application) sans fenêtre, aucun texte de l'appareil n'est injecté dans un script
(identifiants passés par variables d'environnement). Linux : gio/gvfs, jmtpfs, ifuse si installés, sinon une
phrase dit quoi installer. Reprise : un fichier déjà copié et identique (taille et SHA-256) n'est pas recopié.
"""
import csv
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from .stockage import ecriture_atomique

WINDOWS = sys.platform == "win32"
BLOC = 1 << 20
MANIFESTE = ".mosaik_telephone.json"
RAPPORT = "rapport_telephone.csv"
TEMP = ".mosaik_tmp"
MAX_NOM = 120
RESERVES = {"con", "prn", "aux", "nul", "clock$"} | {"com%d" % i for i in range(1, 10)} | {"lpt%d" % i for i in range(1, 10)}

ECRAN = {
    "titre": "Copier depuis un téléphone ou une tablette",
    "aide": "Copie vers votre ordinateur les photos, vidéos, documents et dossiers (DCIM, Pictures, Documents, WhatsApp…) "
            "que l'appareil laisse voir. Limite : seuls les fichiers exposés par l'appareil sont copiés, pas la mémoire "
            "brute ni les fichiers supprimés. L'appareil n'est jamais modifié. Déverrouillez-le et choisissez « Transfert "
            "de fichiers » (Android) ou « Faire confiance » (iPhone/iPad).",
    "champs": [
        {"id": "appareil", "label": "Appareil",
         "aide": "Numéro ou nom donné par « Lister les appareils ». Vide : le seul appareil détecté."},
        {"id": "dossier", "label": "Dossier de sortie",
         "aide": "Dossier existant sur l'ordinateur (jamais sur l'appareil). Un sous-dossier au nom de l'appareil y est créé."},
    ],
    "actions": [
        {"id": "lister", "label": "Lister les appareils", "aide": "Cherche les téléphones et tablettes branchés et déverrouillés."},
        {"id": "copier", "label": "Copier les fichiers", "aide": "Copie tout ce que l'appareil expose ; reprend où il s'était arrêté, vérifie par SHA-256 et écrit un rapport CSV."},
        {"id": "etat", "label": "Progression", "aide": "Affiche l'avancement de la copie."},
        {"id": "arreter", "label": "Arrêter", "aide": "Arrête la copie ; relancez-la plus tard, elle reprendra."},
    ],
}
ETAT = {"actif": False, "fait": 0, "total": 0, "octets": 0, "fichier": "", "message": ""}
_ARRET = threading.Event()


# ── Nettoyage des chemins ──
def nettoyer_nom(nom):
    """Un seul élément de chemin sûr (jamais vide, ni '..', ni séparateur, ni nom réservé Windows)."""
    s = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', "_", str(nom if nom is not None else ""))
    s = s.strip().rstrip(". ")
    if not s or set(s) <= {"."}:
        s = "_"
    if s.split(".")[0].lower() in RESERVES:
        s = "_" + s
    if len(s) > MAX_NOM:
        base, ext = os.path.splitext(s)
        s = base[:MAX_NOM - len(ext[:16])] + ext[:16]
    return s


def chemin_sur(sortie, morceaux):
    """Chemin local dans `sortie` pour un chemin d'appareil ; ValueError s'il en sortait."""
    racine = os.path.realpath(sortie)
    c = os.path.realpath(os.path.join(racine, *[nettoyer_nom(m) for m in morceaux]))
    if c == racine or os.path.commonpath([racine, c]) != racine:
        raise ValueError("chemin hors du dossier de sortie")
    return c


def sortie_valide(dossier, interdits=()):
    """Dossier de sortie existant, local, hors de l'appareil. Renvoie (chemin_réel, erreur)."""
    d = str(dossier or "").strip()
    if not d or d.startswith(("::", "\\\\?\\")) or re.match(r"^(mtp|gphoto2|afc|file):", d, re.I):
        return None, "Choisissez un dossier de sortie sur l'ordinateur."
    r = os.path.realpath(d)
    if not os.path.isdir(r):
        return None, "Choisissez un dossier de sortie existant."
    for i in list(interdits) + _gvfs_racines():
        i = os.path.realpath(i)
        if r == i or r.startswith(i.rstrip(os.sep) + os.sep):
            return None, "La sortie ne peut pas être sur l'appareil : choisissez un dossier de l'ordinateur."
    return r, None


# ── Analyse des sorties d'outils (testées sans matériel) ──
def _json_lignes(texte):
    for l in str(texte or "").lstrip("\ufeff").splitlines():
        l = l.strip().lstrip("\ufeff")
        if l.startswith("{"):
            try:
                o = json.loads(l)
            except ValueError:
                continue
            if isinstance(o, dict):
                yield o


def parser_appareils_windows(texte):
    """Lignes JSON {nom, id} de PowerShell -> [{'nom','id'}] sans doublon ni entrée incomplète."""
    vus, res = set(), []
    for o in _json_lignes(texte):
        nom, ident = o.get("nom"), o.get("id")
        if isinstance(nom, str) and isinstance(ident, str) and nom.strip() and ident.strip() and ident not in vus:
            vus.add(ident)
            res.append({"nom": nom.strip(), "id": ident.strip()})
    return res


def parser_arbre(texte):
    """Lignes JSON {c:[morceaux], d:bool, t:taille} -> [(tuple_morceaux, taille, est_dossier)]."""
    res = []
    for o in _json_lignes(texte):
        c = o.get("c")
        if isinstance(c, str):
            c = [c]
        if not isinstance(c, list) or not c or not all(isinstance(x, str) for x in c):
            continue
        t = o.get("t")
        t = t if isinstance(t, int) and not isinstance(t, bool) and t >= 0 else None
        res.append((tuple(c), t, bool(o.get("d"))))
    return res


def parser_evenement(ligne):
    """'OK\\t<n>' ou 'ERR\\t<n>\\t<message>' -> (n, None) / (n, message) ; None si ce n'est pas un évènement."""
    p = str(ligne or "").strip().lstrip("\ufeff").split("\t", 2)
    if len(p) >= 2 and p[0] in ("OK", "ERR") and p[1].isdigit():
        return int(p[1]), (None if p[0] == "OK" else (p[2] if len(p) > 2 else "erreur"))
    return None


def parser_gio(texte):
    """Sortie de `gio mount -li` -> URI (mtp://, gphoto2://, afc://) à monter, sans doublon."""
    res = []
    for m in re.finditer(r"activation_root=((?:mtp|gphoto2|afc)://[^\s]+)", str(texte or "")):
        u = m.group(1)
        if u not in res:
            res.append(u)
    return res


def parser_jmtpfs(texte):
    """Sortie de `jmtpfs -l` -> [{'nom','bus','dev'}]."""
    res = []
    for l in str(texte or "").splitlines():
        m = re.match(r"\s*(\d+),\s*(\d+),\s*(0x[0-9a-fA-F]+),\s*(0x[0-9a-fA-F]+),\s*([^,]*),\s*(.*)$", l)
        if m:
            res.append({"bus": int(m.group(1)), "dev": int(m.group(2)),
                        "nom": ((m.group(6) + " " + m.group(5)).strip() or "Appareil MTP")})
    return res


def parser_idevice(texte):
    """Sortie de `idevice_id -l` -> identifiants (UDID) valides."""
    return [l.strip() for l in str(texte or "").splitlines() if re.fullmatch(r"[0-9A-Fa-f-]{8,64}", l.strip())]


# ── Appareils ──
class AppareilDossier:
    """Appareil dont les fichiers sont visibles comme un dossier (gvfs, jmtpfs, ifuse, ou faux appareil de test)."""

    def __init__(self, racine, nom="Appareil"):
        self.racine, self.nom = os.path.realpath(racine), nom

    def lister(self):
        for rac, dossiers, fichiers in os.walk(self.racine, followlinks=False):
            dossiers.sort()
            rel = os.path.relpath(rac, self.racine)
            base = () if rel == "." else tuple(rel.split(os.sep))
            for d in dossiers:
                yield base + (d,), None, True
            for f in sorted(fichiers):
                p = os.path.join(rac, f)
                try:
                    t = os.stat(p).st_size
                except OSError:
                    t = None
                yield base + (f,), t, False

    def lire(self, morceaux, dossier, arret):
        """Copie un fichier de l'appareil (ouvert en lecture seule) dans `dossier` ; renvoie le chemin copié."""
        src = os.path.join(self.racine, *morceaux)
        if os.path.commonpath([self.racine, os.path.realpath(src)]) != self.racine:
            raise OSError("chemin hors de l'appareil")
        dest = os.path.join(dossier, "f")
        fd = os.open(src, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as a, open(dest, "wb") as b:
            while True:
                if arret.is_set():
                    raise InterruptedError
                bloc = a.read(BLOC)
                if not bloc:
                    break
                b.write(bloc)
        return dest

    def fermer(self):
        pass


_PS_ENTETE = "$ErrorActionPreference='Stop';[Console]::OutputEncoding=[Text.Encoding]::UTF8;$sh=New-Object -ComObject Shell.Application;"
PS_APPAREILS = _PS_ENTETE + (
    "foreach($i in $sh.NameSpace(17).Items()){if($i.Path -match '\\\\\\\\\\?\\\\' -or $i.Path -match 'usb#vid'){"
    "[Console]::Out.WriteLine((@{nom=[string]$i.Name;id=[string]$i.Path}|ConvertTo-Json -Compress))}}")
PS_ARBRE = _PS_ENTETE + (
    "function Walk($f,$p){foreach($i in $f.Items()){$c=@($p)+@([string]$i.Name);"
    "if($i.IsFolder){[Console]::Out.WriteLine((@{c=@($c);d=$true;t=0}|ConvertTo-Json -Compress));Walk $i.GetFolder $c}"
    "else{$t=$i.ExtendedProperty('System.Size');if($t -eq $null){$t=-1};"
    "[Console]::Out.WriteLine((@{c=@($c);d=$false;t=[int64]$t}|ConvertTo-Json -Compress))}}};"
    "$r=$sh.NameSpace($env:MOSAIK_ID);if($r -eq $null){throw 'appareil illisible'};Walk $r @()")
# Protocole : une ligne JSON (tableau de morceaux) sur stdin -> « OK\tn » ou « ERR\tn\tmessage » sur stdout.
# CopyHere copie (flags 4+16+512+1024 : sans boîte de dialogue, sans déplacement) vers un dossier d'attente local.
PS_COPIE = _PS_ENTETE + (
    "$r=$sh.NameSpace($env:MOSAIK_ID);$n=0;"
    "while(($l=[Console]::In.ReadLine()) -ne $null){$n++;"
    "try{$it=$r;$f=$r;foreach($m in (ConvertFrom-Json $l)){$it=$null;foreach($x in $f.Items()){if($x.Name -eq $m){$it=$x;break}};"
    "if($it -eq $null){throw 'introuvable'};if($it.IsFolder){$f=$it.GetFolder}};"
    "$d=Join-Path $env:MOSAIK_STAGE ([string]$n);New-Item -ItemType Directory -Force -Path $d|Out-Null;"
    "$sh.NameSpace($d).CopyHere($it,1556);$t=[int64]$it.ExtendedProperty('System.Size');$p=Join-Path $d $it.Name;$w=0;"
    "while($w -lt 1800){if((Test-Path -LiteralPath $p) -and ((Get-Item -LiteralPath $p).Length -ge $t)){break};Start-Sleep -Milliseconds 200;$w++};"
    "if(-not (Test-Path -LiteralPath $p)){throw 'copie non terminée'};"
    "[Console]::Out.WriteLine('OK'+[char]9+[string]$n)}"
    "catch{[Console]::Out.WriteLine('ERR'+[char]9+[string]$n+[char]9+($_.Exception.Message -replace '[\\r\\n\\t]',' '))}}")


def _dossier_systeme():
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.kernel32.GetSystemDirectoryW(buf, 260)
        return buf.value or r"C:\Windows\System32"
    except (ImportError, AttributeError, OSError):
        return r"C:\Windows\System32"


def _commande_ps(script):
    exe = os.path.join(_dossier_systeme(), "WindowsPowerShell", "v1.0", "powershell.exe")
    return [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script]


def _sans_fenetre():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def lister_appareils_windows(lancer=subprocess.run):
    r = lancer(_commande_ps(PS_APPAREILS), capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
               creationflags=_sans_fenetre())
    return parser_appareils_windows((r.stdout or b"").decode("utf-8", "replace"))


class AppareilWindows:
    """Appareil portable Windows via Shell.Application (PowerShell caché). Un seul processus PowerShell de copie."""

    def __init__(self, ident, nom, popen=subprocess.Popen, lancer=subprocess.run):
        self.ident, self.nom, self._popen, self._lancer = ident, nom, popen, lancer
        self._proc = None
        self._index = {}

    def lister(self):
        r = self._lancer(_commande_ps(PS_ARBRE), capture_output=True, timeout=3600, stdin=subprocess.DEVNULL,
                         creationflags=_sans_fenetre(), env=dict(os.environ, MOSAIK_ID=self.ident))
        if r.returncode != 0:
            raise OSError("Appareil illisible : déverrouillez-le et choisissez « Transfert de fichiers ».")
        return iter(parser_arbre((r.stdout or b"").decode("utf-8", "replace")))

    def _demarrer(self, attente):
        self._proc = self._popen(_commande_ps(PS_COPIE), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 creationflags=_sans_fenetre(), env=dict(os.environ, MOSAIK_ID=self.ident, MOSAIK_STAGE=attente))
        self._attente, self._n = attente, 0

    def lire(self, morceaux, dossier, arret):
        if arret.is_set():
            raise InterruptedError
        if self._proc is None:
            self._demarrer(os.path.join(os.path.dirname(dossier), "ps"))
        self._n += 1
        self._proc.stdin.write((json.dumps(list(morceaux), ensure_ascii=True) + "\n").encode("ascii"))
        self._proc.stdin.flush()
        while True:
            l = self._proc.stdout.readline()
            if not l:
                self._proc = None
                raise OSError("PowerShell s'est arrêté.")
            ev = parser_evenement(l.decode("utf-8", "replace"))
            if ev and ev[0] == self._n:
                break
        if ev[1] is not None:
            raise OSError(ev[1])
        d = os.path.join(self._attente, str(self._n))
        fichiers = [f for f in os.listdir(d) if os.path.isfile(os.path.join(d, f))]
        if len(fichiers) != 1:
            raise OSError("copie incomplète")
        dest = os.path.join(dossier, "f")
        shutil.move(os.path.join(d, fichiers[0]), dest)
        shutil.rmtree(d, ignore_errors=True)
        return dest

    def fermer(self):
        p, self._proc = self._proc, None
        if p is not None:
            try:
                p.stdin.close()
                p.wait(timeout=10)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        shutil.rmtree(getattr(self, "_attente", "") or "", ignore_errors=True)


# ── Copie reprenable (indépendante de la plateforme) ──
def sha256_fichier(chemin):
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for b in iter(lambda: f.read(BLOC), b""):
            h.update(b)
    return h.hexdigest()


def _charger(chemin):
    try:
        with open(chemin, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _ecrire_atomique(chemin, texte):
    with ecriture_atomique(chemin, "w", encoding="utf-8") as f:
        f.write(texte)


def copier(appareil, sortie, etat=None, arret=None):
    """Copie tout ce que `appareil` expose dans sortie/<nom de l'appareil>. Reprenable. Renvoie un résumé."""
    etat = ETAT if etat is None else etat
    arret = arret or _ARRET
    racine = chemin_sur(sortie, [appareil.nom])
    os.makedirs(racine, exist_ok=True)
    attente = tempfile.mkdtemp(dir=racine, prefix=TEMP)
    fichier_m = os.path.join(racine, MANIFESTE)
    manifeste = _charger(fichier_m)
    entrees = [e for e in appareil.lister() if not e[2]]
    etat.update(actif=True, fait=0, total=len(entrees), octets=0, message="Copie en cours…")
    res = {"copies": 0, "deja": 0, "erreurs": 0, "octets": 0, "arret": False}
    lignes, dernier = [], time.time()
    vus = set()
    for morceaux, taille, _ in entrees:
        if arret.is_set():
            res["arret"] = True
            break
        rel = "/".join(nettoyer_nom(m) for m in morceaux)
        etat["fichier"] = rel
        try:
            dest = chemin_sur(racine, morceaux)
            origine = list(morceaux)
            prec = manifeste.get(rel) if isinstance(manifeste.get(rel), dict) else None
            ident = os.path.normcase(dest)
            if ident in vus or rel.split("/")[0].casefold() in {TEMP.casefold(), MANIFESTE.casefold(), RAPPORT.casefold()}:
                raise ValueError("Collision de noms dans la sauvegarde")
            if prec and "origine" in prec and prec["origine"] != origine:
                raise ValueError("Ce nom local correspond déjà à un autre chemin du téléphone")
            vus.add(ident)
            if os.path.lexists(dest) and not prec:
                raise ValueError("Fichier local déjà présent hors manifeste")
            if os.path.isfile(dest) and taille is not None and os.path.getsize(dest) == taille and prec \
                    and prec.get("origine") == origine and prec.get("taille") == taille and sha256_fichier(dest) == prec.get("sha256"):
                res["deja"] += 1
                lignes.append((rel, taille, prec["sha256"], "deja_present", ""))
            else:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                tmp = tempfile.mkdtemp(dir=attente)
                try:
                    src = appareil.lire(morceaux, tmp, arret)
                    n = os.path.getsize(src)
                    if taille is not None and n != taille:
                        raise OSError("taille reçue %d, attendue %d" % (n, taille))
                    h = sha256_fichier(src)
                    if prec and "origine" not in prec and h != prec.get("sha256"):
                        raise ValueError("Ancienne sauvegarde : origine du fichier ambiguë")
                    os.replace(src, dest)
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
                manifeste[rel] = {"taille": n, "sha256": h, "origine": origine}
                res["copies"] += 1
                res["octets"] += n
                etat["octets"] = res["octets"]
                lignes.append((rel, n, h, "copie", ""))
        except InterruptedError:
            res["arret"] = True
            break
        except (OSError, ValueError) as e:
            res["erreurs"] += 1
            lignes.append((rel, taille if taille is not None else "", "", "erreur", str(e)[:200]))
        etat["fait"] += 1
        if time.time() - dernier > 5:
            _ecrire_atomique(fichier_m, json.dumps(manifeste))
            dernier = time.time()
    _ecrire_atomique(fichier_m, json.dumps(manifeste))
    with ecriture_atomique(os.path.join(racine, RAPPORT), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["chemin", "taille", "sha256", "etat", "message"])
        w.writerows(lignes)
    shutil.rmtree(attente, ignore_errors=True)
    res["dossier"] = racine
    etat.update(actif=False, message=("Copie arrêtée : " if res["arret"] else "Copie terminée : ")
                + "%d copiés, %d déjà présents, %d en erreur. Rapport : %s" % (res["copies"], res["deja"], res["erreurs"], RAPPORT))
    return res


# ── Linux ──
def _gvfs_racines():
    try:
        return [d for d in glob.glob("/run/user/%d/gvfs" % os.getuid())] if hasattr(os, "getuid") else []
    except OSError:
        return []


def _lancer_texte(cmd, timeout=30):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def conseil_linux(outils):
    """Une phrase : quoi installer, selon ce qui manque (outils = noms trouvés)."""
    manque = []
    if not ({"gio", "jmtpfs"} & set(outils)):
        manque.append("pour un Android : gvfs-mtp (ou jmtpfs)")
    if not ({"ifuse", "idevicepair"} <= set(outils)):
        manque.append("pour un iPhone/iPad : ifuse et libimobiledevice-utils")
    return ("Installez " + " ; ".join(manque) + ".") if manque else ""


def lister_appareils_linux():
    """([appareils], conseil). Un appareil : {'nom', 'type', ...}."""
    outils = [o for o in ("gio", "jmtpfs", "ifuse", "idevicepair", "idevice_id") if shutil.which(o)]
    res = []
    for r in _gvfs_racines():
        for d in sorted(glob.glob(os.path.join(r, "*"))):
            if re.match(r"(mtp|gphoto2|afc):", os.path.basename(d)) and os.path.isdir(d):
                res.append({"nom": os.path.basename(d), "type": "dossier", "chemin": d})
    if "gio" in outils:
        try:
            for u in parser_gio(_lancer_texte(["gio", "mount", "-li"])[1]):
                if not any(u.split("://", 1)[1].strip("/") in a["nom"] for a in res):
                    res.append({"nom": u, "type": "gio", "uri": u})
        except (OSError, subprocess.SubprocessError):
            pass
    if "jmtpfs" in outils and not any(a["type"] == "dossier" for a in res):
        try:
            for a in parser_jmtpfs(_lancer_texte(["jmtpfs", "-l"])[1]):
                res.append(dict(a, type="jmtpfs"))
        except (OSError, subprocess.SubprocessError):
            pass
    if "idevice_id" in outils:
        try:
            for u in parser_idevice(_lancer_texte(["idevice_id", "-l"])[1]):
                res.append({"nom": "iPhone/iPad " + u[:8], "type": "ifuse", "udid": u})
        except (OSError, subprocess.SubprocessError):
            pass
    return res, ("" if res else conseil_linux(outils))


def _monter_linux(a):
    """Prépare l'appareil ; renvoie (AppareilDossier, démontage()). Lecture seule partout."""
    if a["type"] == "dossier":
        return AppareilDossier(a["chemin"], a["nom"]), (lambda: None)
    if a["type"] == "gio":
        code, sortie = _lancer_texte(["gio", "mount", a["uri"]], 60)
        for d in glob.glob(os.path.join(_gvfs_racines()[0], "*")) if _gvfs_racines() else []:
            if os.path.isdir(d) and a["uri"].split("://", 1)[1].strip("/") in os.path.basename(d):
                return AppareilDossier(d, os.path.basename(d)), (lambda: None)
        raise OSError("Montage impossible : déverrouillez l'appareil et choisissez « Transfert de fichiers ».")
    point = tempfile.mkdtemp(prefix="mosaik-tel-")
    if a["type"] == "jmtpfs":
        cmd, nom = ["jmtpfs", "-o", "ro", "-device=%d,%d" % (a["bus"], a["dev"]), point], a["nom"]
    else:
        if shutil.which("idevicepair"):
            _lancer_texte(["idevicepair", "-u", a["udid"], "pair"], 60)
        cmd, nom = ["ifuse", "-u", a["udid"], "-o", "ro", point], a["nom"]
    code, sortie = _lancer_texte(cmd, 60)
    if code != 0:
        os.rmdir(point)
        raise OSError("Montage impossible : appareil verrouillé ou non approuvé.")

    def demonter():
        for c in (["fusermount", "-u", point], ["fusermount3", "-u", point]):
            if shutil.which(c[0]) and _lancer_texte(c)[0] == 0:
                break
        try:
            os.rmdir(point)
        except OSError:
            pass
    return AppareilDossier(point, nom), demonter


# ── Écran générique ──
def _choisir(liste, v):
    voulu = str(v.get("appareil") or "").strip()
    if not liste:
        raise ValueError("Aucun appareil détecté. Branchez-le, déverrouillez-le et choisissez « Transfert de fichiers ».")
    if not voulu:
        if len(liste) > 1:
            raise ValueError("Plusieurs appareils : indiquez le numéro (voir « Lister les appareils »).")
        return liste[0]
    if voulu.isdigit() and 1 <= int(voulu) <= len(liste):
        return liste[int(voulu) - 1]
    for a in liste:
        if voulu.lower() in a["nom"].lower():
            return a
    raise ValueError("Appareil introuvable : relancez « Lister les appareils ».")


def _detecter():
    if WINDOWS:
        return [dict(a, type="windows") for a in lister_appareils_windows()], "Aucun appareil : branchez-le et déverrouillez-le."
    if sys.platform.startswith("linux"):
        return lister_appareils_linux()
    return [], "Système non pris en charge."


def action(nom, v):
    """Point d'entrée de l'écran générique. Ne lève jamais."""
    v = v or {}
    try:
        if nom == "etat":
            pct = 100 * ETAT["fait"] // ETAT["total"] if ETAT["total"] else 0
            return {"ok": True, "message": ETAT["message"] or "Aucune copie lancée.",
                    "lignes": (["%d %% — %d/%d fichiers, %.1f Mo copiés" % (pct, ETAT["fait"], ETAT["total"], ETAT["octets"] / 1e6)]
                               + ([ETAT["fichier"]] if ETAT["actif"] else [])) if ETAT["total"] else []}
        if nom == "arreter":
            _ARRET.set()
            return {"ok": True, "message": "Arrêt demandé."}
        if nom not in ("lister", "copier"):
            return {"ok": False, "message": "Action inconnue."}
        liste, conseil = _detecter()
        if nom == "lister":
            if not liste:
                return {"ok": False, "message": conseil or "Aucun appareil détecté."}
            return {"ok": True, "message": "%d appareil(s) trouvé(s). Seuls les fichiers exposés par l'appareil seront copiés." % len(liste),
                    "lignes": ["%d. %s" % (i + 1, a["nom"]) for i, a in enumerate(liste)]}
        if ETAT["actif"]:
            return {"ok": False, "message": "Une copie est déjà en cours."}
        a = _choisir(liste, v)
        sortie, err = sortie_valide(v.get("dossier"))
        if err:
            return {"ok": False, "message": err}
        if a["type"] == "windows":
            appareil, demonter = AppareilWindows(a["id"], a["nom"]), (lambda: None)
        else:
            appareil, demonter = _monter_linux(a)
        _ARRET.clear()
        ETAT.update(actif=True, fait=0, total=0, octets=0, fichier="", message="Lecture de l'appareil…")

        def tache():
            try:
                copier(appareil, sortie)
            except (OSError, ValueError) as e:
                ETAT.update(actif=False, message="Erreur : %s" % str(e)[:200])
            except Exception:
                ETAT.update(actif=False, message="Erreur inattendue.")
            finally:
                ETAT["actif"] = False
                appareil.fermer()
                demonter()
        threading.Thread(target=tache, daemon=True).start()
        return {"ok": True, "message": "Copie lancée depuis « %s » (lecture seule sur l'appareil). Suivez-la avec « Progression »." % a["nom"]}
    except ValueError as e:
        return {"ok": False, "message": str(e)}
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "message": str(e) if isinstance(e, OSError) and e.args and isinstance(e.args[0], str) else "Appareil illisible."}
    except Exception:
        return {"ok": False, "message": "Erreur inattendue."}
