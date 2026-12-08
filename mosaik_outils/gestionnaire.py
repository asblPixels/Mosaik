"""Gestionnaire des outils externes utilisés par Mosaïk (ddrescue, The Sleuth Kit, smartmontools, hdparm,
cryptsetup, VeraCrypt, TestDisk/PhotoRec) : détection, et installation sur clic explicite. Lanceur des outils
de récupération gratuits officiels (TestDisk, PhotoRec, Windows File Recovery, Recuva), chacun dans sa fenêtre :
Mosaïk ne les redistribue jamais (installation depuis le site de l'éditeur, ou page officielle ouverte).

Windows : téléchargement HTTPS depuis l'URL du catalogue uniquement (domaines de l'éditeur en liste blanche,
redirections comprises), empreinte SHA-256 de l'éditeur quand elle existe, signature Authenticode valide et
éditeur attendu pour un .exe/.msi, le tout AVANT toute exécution. Les fichiers vont dans
%ProgramData%\\Mosaik\\outils, dossier réservé aux administrateurs. Linux : la commande à lancer est affichée,
rien n'est exécuté.
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile

WINDOWS = sys.platform == "win32"
TAILLE_MAX = 300 << 20          # 300 Mo par téléchargement
DEPLIE_MAX = 1 << 30            # 1 Go une fois l'archive extraite
GITHUB = ("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com")

# win : None = pas de version Windows officielle. sha256 : None = l'éditeur n'en publie pas.
# editeur : nom attendu dans le certificat Authenticode (None = signature inconnue : installation automatique refusée).
CATALOGUE = {
    "ddrescue": {
        "nom": "GNU ddrescue", "exes": ("ddrescue",), "version_arg": "--version",
        "role": "Clone un disque abîmé en lisant d'abord les zones saines, pour récupérer sans l'achever.",
        "win": None,
        "linux": {"apt": "gddrescue", "dnf": "ddrescue"},
    },
    "sleuthkit": {
        "nom": "The Sleuth Kit", "exes": ("fls", "icat", "mmls"), "version_arg": "-V",
        "role": "Lit partitions et systèmes de fichiers pour retrouver les fichiers supprimés avec leur nom d'origine.",
        "win": {"url": "https://github.com/sleuthkit/sleuthkit/releases/download/sleuthkit-4.14.0/sleuthkit-4.14.0-win32.zip",
                # Empreinte calculée sur le ZIP de la publication officielle GitHub.
                "version": "4.14.0", "sha256": "76a803a0dbbe203cf19c79e583413a2aa470aaf1f6349488f35d3ef7cb779a2a", "editeur": None, "domaines": GITHUB,
                "page": "https://sleuthkit.org/sleuthkit/download.php"},
        "linux": {"apt": "sleuthkit", "dnf": "sleuthkit"},
    },
    "smartmontools": {
        "nom": "smartmontools", "exes": ("smartctl",), "version_arg": "--version",
        "role": "Lit la santé S.M.A.R.T. du disque avant récupération (secteurs réalloués, température, usure).",
        "win": {"url": "https://sourceforge.net/projects/smartmontools/files/smartmontools/7.5/smartmontools-7.5.win32-setup.exe/download",
                "version": "7.5", "sha256": None, "editeur": None, "domaines": ("sourceforge.net",),
                "page": "https://www.smartmontools.org/wiki/Download", "silencieux": ["/S"]},
        "linux": {"apt": "smartmontools", "dnf": "smartmontools"},
    },
    "hdparm": {
        "nom": "hdparm", "exes": ("hdparm",), "version_arg": "-V",
        "role": "Interroge et règle les disques SATA (identification, effacement sécurisé ATA).",
        "win": None,
        "linux": {"apt": "hdparm", "dnf": "hdparm"},
    },
    "cryptsetup": {
        "nom": "cryptsetup", "exes": ("cryptsetup",), "version_arg": "--version",
        "role": "Ouvre en lecture seule un volume LUKS dont vous connaissez la clé.",
        "win": None,
        "linux": {"apt": "cryptsetup", "dnf": "cryptsetup"},
    },
    "veracrypt": {
        "nom": "VeraCrypt", "exes": ("veracrypt", "VeraCrypt"), "version_arg": "--version",
        "role": "Ouvre en lecture seule un volume ou conteneur VeraCrypt dont vous connaissez le mot de passe.",
        "win": {"url": "https://github.com/veracrypt/VeraCrypt/releases/download/VeraCrypt_1.26.31/VeraCrypt_Setup_x64_1.26.31.msi",
                "version": "1.26.31", "sha256": None, "editeur": "IDRIX", "domaines": GITHUB,
                "page": "https://veracrypt.io/en/Downloads.html",
                "silencieux": ["/qn", "/norestart", "ACCEPTLICENSE=YES"]},
        "linux": {"apt": None, "dnf": None, "page": "https://veracrypt.io/en/Downloads.html"},
    },
    "testdisk": {
        "nom": "TestDisk et PhotoRec", "exes": ("testdisk_win", "testdisk"), "version_arg": "/version",
        "role": "TestDisk répare partitions et secteurs de démarrage ; PhotoRec récupère les fichiers par signature.",
        # Empreinte relevée dans la liste officielle https://www.cgsecurity.org/testdisk_sha256.txt (testdisk-7.2.win64.zip).
        "win": {"url": "https://www.cgsecurity.org/testdisk-7.2.win64.zip",
                "version": "7.2", "sha256": "e97e203ce77b6b1a3a37d01beccf069dc6c4632b579ffbb82ae739cdda229f38",
                "editeur": None, "domaines": ("cgsecurity.org",),
                "page": "https://www.cgsecurity.org/wiki/TestDisk_Download"},
        "linux": {"apt": "testdisk", "dnf": "testdisk"},
    },
}

# Outils de récupération gratuits officiels lancés dans leur propre fenêtre.
# fenetre : "console" (nouvelle console), "cmd" (console qui reste ouverte sur l'aide), "gui".
# installer : clé du CATALOGUE pour l'installation vérifiée ; page : page officielle ouverte si l'outil manque.
LANCEURS = {
    "testdisk": {"nom": "TestDisk", "exes": ("testdisk_win", "testdisk"), "fenetre": "console", "installer": "testdisk",
                 "plus": "Réécrit directement sur le disque une table de partitions ou un secteur de démarrage réparé, "
                         "alors que Mosaïk ne répare que sur une copie, un clone ou une image."},
    "photorec": {"nom": "PhotoRec", "exes": ("photorec_win", "photorec"), "fenetre": "console", "installer": "testdisk",
                 "plus": "Reconnaît environ 300 familles de fichiers (plus de 480 extensions), dont des formats rares "
                         "que Mosaïk ne connaît pas encore."},
    "qphotorec": {"nom": "QPhotoRec", "exes": ("qphotorec_win",), "fenetre": "gui", "installer": "testdisk",
                  "plus": "PhotoRec avec des fenêtres et des boutons, pour qui préfère la souris au clavier."},
    "winfr": {"nom": "Windows File Recovery", "exes": ("winfr",), "fenetre": "cmd",
              "page": "ms-windows-store://pdp/?ProductId=9N26S50LN705",
              "plus": "Outil officiel de Microsoft en ligne de commande : un second avis, utile pour comparer ou quand "
                      "un client demande un outil Microsoft."},
    "recuva": {"nom": "Recuva", "exes": ("recuva64", "recuva"), "fenetre": "gui", "page": "https://www.ccleaner.com/recuva",
               "plus": "Assistant pas à pas très simple et effacement sécurisé d'un fichier précis (Mosaïk efface des "
                       "disques entiers). Version gratuite réservée à l'usage personnel : vérifiez sa licence."},
}

ECRAN = {
    "titre": "Gestionnaire d'outils",
    "aide": "Mosaïk utilise des outils de référence s'ils sont installés. Vérifiez lesquels sont présents "
            "et installez ceux qui manquent : rien n'est installé sans votre clic.",
    "champs": [
        {"id": "outil", "label": "Outil",
         "aide": "À installer : " + ", ".join(CATALOGUE) + ". À ouvrir : " + ", ".join(LANCEURS) + "."},
    ],
    "actions": [
        {"id": "lister", "label": "Vérifier les outils", "aide": "Affiche les outils présents ou absents, leur version et leur emplacement."},
        {"id": "installer", "label": "Installer", "aide": "Windows : téléchargement officiel vérifié (empreinte, signature) puis installation. "
                                                          "Linux : affiche la commande à lancer."},
        {"id": "recuperation", "label": "Outils de récupération gratuits",
         "aide": "TestDisk, PhotoRec, Windows File Recovery, Recuva : présents ou non, et ce que chacun fait de plus que Mosaïk."},
        {"id": "lancer", "label": "Ouvrir l'outil",
         "aide": "Ouvre l'outil choisi dans sa propre fenêtre. S'il manque : installation vérifiée (TestDisk, PhotoRec) "
                 "ou page officielle (Windows File Recovery, Recuva). Mosaïk ne les redistribue jamais."},
    ],
}


# ── Chemins système (jamais pris dans des variables d'environnement modifiables) ──
def _dossier_systeme():
    import ctypes
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetSystemDirectoryW(buf, 260)
    return buf.value or r"C:\Windows\System32"


def _programdata():
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x23, None, 0, buf) == 0:   # CSIDL_COMMON_APPDATA
            return buf.value
    except (ImportError, AttributeError, OSError):
        pass
    return r"C:\ProgramData"


def _dossier_connu(csidl, defaut):
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0 and buf.value:
            return buf.value
    except (ImportError, AttributeError, OSError):
        pass
    return defaut


def racine_outils():
    return os.path.join(_programdata(), "Mosaik", "outils")


def _run(cmd, env=None, timeout=60):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def _ps(script, env):
    exe = os.path.join(_dossier_systeme(), "WindowsPowerShell", "v1.0", "powershell.exe")
    return _run([exe, "-NoProfile", "-NonInteractive", "-Command", script], env=dict(os.environ, **env))


# ── Détection ──
def _chercher(exes):
    for e in exes:
        p = shutil.which(e)
        if p:
            return p
    if WINDOWS:
        noms = {e.lower() + ".exe" for e in exes}
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        bases = [racine_outils(), os.path.join(pf, "VeraCrypt"), os.path.join(pf, "smartmontools", "bin"),
                 os.path.join(_dossier_connu(0x26, pf), "Recuva"),                      # CSIDL_PROGRAM_FILES
                 os.path.join(_dossier_connu(0x2A, r"C:\Program Files (x86)"), "Recuva"),  # CSIDL_PROGRAM_FILESX86
                 os.path.join(_dossier_connu(0x1C, os.environ.get("LOCALAPPDATA", "")), "Microsoft", "WindowsApps")]
        bases = [b for b in bases if os.path.isabs(b)]                                 # 0x1C : alias du Store (winfr)
        for base in bases:
            for rac, dossiers, fichiers in os.walk(base):
                if rac[len(base):].count(os.sep) >= 4:
                    dossiers[:] = []
                for f in fichiers:
                    if f.lower() in noms:
                        return os.path.join(rac, f)
    return None


def _version(chemin, arg):
    try:
        code, out, err = _run([chemin, arg], timeout=10)
    except (OSError, subprocess.SubprocessError):
        return "?"
    m = re.search(r"\d+(?:\.\d+)+[a-z]?", (out or err).split("\n")[0] if (out or err) else "")
    return m.group(0) if m else "?"


def lister():
    lignes, n = [], 0
    for cle, o in CATALOGUE.items():
        p = _chercher(o["exes"])
        if p:
            n += 1
            lignes.append("%s — présent, version %s — %s" % (o["nom"], _version(p, o["version_arg"]), p))
        else:
            lignes.append("%s — absent — %s" % (o["nom"], o["role"]))
    return {"ok": True, "message": "%d outil(s) sur %d présent(s)." % (n, len(CATALOGUE)), "lignes": lignes}


# ── Téléchargement contrôlé ──
def _hote_autorise(url, domaines):
    u = urllib.parse.urlsplit(url)
    h = (u.hostname or "").lower()
    return u.scheme == "https" and any(h == d or h.endswith("." + d) for d in domaines)


class _Redirection(urllib.request.HTTPRedirectHandler):
    domaines = ()

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _hote_autorise(newurl, self.domaines):
            raise urllib.error.URLError("redirection refusée vers %s" % urllib.parse.urlsplit(newurl).hostname)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urlopen(url, domaines, timeout=60):
    """Ouvre l'URL en refusant toute redirection hors des domaines autorisés."""
    h = type("_R", (_Redirection,), {"domaines": tuple(domaines)})
    return urllib.request.build_opener(h).open(urllib.request.Request(url, headers={"User-Agent": "Mosaik"}), timeout=timeout)


def telecharger(url, domaines, dest):
    """Télécharge vers dest ; renvoie le SHA-256. Lève ValueError en cas de refus."""
    if not _hote_autorise(url, domaines):
        raise ValueError("URL refusée (HTTPS et domaine de l'éditeur obligatoires) : %s" % url)
    h, total = hashlib.sha256(), 0
    with urlopen(url, domaines) as r:
        if not _hote_autorise(r.geturl(), domaines):
            raise ValueError("Redirection refusée hors des domaines de l'éditeur.")
        with open(dest, "wb") as f:
            while True:
                bloc = r.read(1 << 20)
                if not bloc:
                    break
                total += len(bloc)
                if total > TAILLE_MAX:
                    raise ValueError("Fichier trop gros : téléchargement interrompu.")
                h.update(bloc)
                f.write(bloc)
    return h.hexdigest()


def extraire_zip(archive, dest):
    """Extrait en refusant tout chemin qui sortirait de dest (zip-slip), les liens et les archives démesurées."""
    base = os.path.realpath(dest)
    with zipfile.ZipFile(archive) as z:
        infos = z.infolist()
        if sum(i.file_size for i in infos) > DEPLIE_MAX:
            raise ValueError("Archive refusée : trop volumineuse une fois extraite.")
        for i in infos:
            nom = i.filename.replace("\\", "/")
            cible = os.path.realpath(os.path.join(base, nom))
            if (nom.startswith("/") or re.match(r"^[A-Za-z]:", nom) or ".." in nom.split("/")
                    or os.path.commonpath([base, cible]) != base or (i.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError("Archive refusée : « %s » sortirait de son dossier." % i.filename)
        z.extractall(base)


def _proteger(dossier):
    """Dossier réservé aux administrateurs et au système (lecture seule pour les utilisateurs)."""
    os.makedirs(dossier, exist_ok=True)
    if os.path.islink(dossier) or getattr(os.path, "isjunction", lambda _: False)(dossier):
        raise ValueError("Dossier %s suspect (lien) : installation refusée." % dossier)
    icacls = os.path.join(_dossier_systeme(), "icacls.exe")
    for args in (["/setowner", "*S-1-5-32-544", "/T", "/C", "/Q"],
                 ["/inheritance:r", "/grant:r", "*S-1-5-32-544:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F",
                  "*S-1-5-32-545:(OI)(CI)RX", "/T", "/C", "/Q"]):
        code, _, _ = _run([icacls, dossier] + args)
        if code:
            raise ValueError("Impossible de protéger %s." % dossier)


def verifier_signature(chemin, editeur):
    code, out, _ = _ps("$s=Get-AuthenticodeSignature -LiteralPath $env:MOSAIK_F;"
                       " $s.Status.ToString() + '|' + $s.SignerCertificate.Subject", {"MOSAIK_F": chemin})
    statut, _, sujet = out.partition("|")
    if code or statut != "Valid":
        return False, "signature Authenticode invalide (%s)" % (statut or "absente")
    if not re.search(r"(?:^|,\s*)(?:CN|O)=\"?%s\b" % re.escape(editeur), sujet):
        return False, "éditeur inattendu (%s)" % sujet
    return True, "signature valide de %s" % editeur


def _est_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (ImportError, AttributeError, OSError):
        return False


def installer(cle):
    cle = (cle or "").strip().lower()
    cle = LANCEURS.get(cle, {}).get("installer", cle)          # photorec, qphotorec : livrés avec TestDisk
    o = CATALOGUE.get(cle)
    if not o:
        return {"ok": False, "message": "Outil inconnu. Choisissez parmi : " + ", ".join(CATALOGUE) + "."}
    if not WINDOWS:
        lx = o["linux"]
        if not lx.get("apt"):
            return {"ok": True, "message": "%s n'est pas dans les dépôts : paquet officiel sur %s" % (o["nom"], lx["page"]),
                    "lignes": [lx["page"]]}
        return {"ok": True, "message": "Lancez dans un terminal la commande de votre distribution :",
                "lignes": ["Debian/Ubuntu : sudo apt install " + lx["apt"], "Fedora : sudo dnf install " + lx["dnf"]]}
    w = o["win"]
    if not w:
        return {"ok": False, "message": "%s n'existe pas en version Windows officielle." % o["nom"]}
    ext = os.path.splitext(urllib.parse.urlsplit(w["url"]).path.replace("/download", ""))[1].lower()
    if ext == ".zip" and not w["sha256"]:
        return {"ok": False, "message": "Archive sans empreinte de référence. Installation manuelle depuis le site officiel.", "lignes": [w["page"]]}
    if ext in (".exe", ".msi") and not w["editeur"]:
        return {"ok": False, "message": "Installateur sans signature vérifiable : installation automatique refusée. "
                                        "Téléchargez-le vous-même depuis la page officielle.", "lignes": [w["page"]]}
    if not _est_admin():
        return {"ok": False, "message": "Droits administrateur nécessaires."}
    lignes = []
    racine = racine_outils()
    _proteger(os.path.dirname(racine))
    dl = os.path.join(racine, "_telechargements")
    os.makedirs(dl, exist_ok=True)
    fichier = os.path.join(dl, cle + ext)
    try:
        lignes.append("Téléchargement : " + w["url"])
        empreinte = telecharger(w["url"], w["domaines"], fichier)
        lignes.append("SHA-256 : " + empreinte)
        if w["sha256"]:
            if empreinte != w["sha256"].lower():
                raise ValueError("Empreinte SHA-256 différente de celle du catalogue : fichier refusé.")
            lignes.append("Empreinte conforme à celle de l'éditeur.")
        else:
            lignes.append("L'éditeur ne publie pas d'empreinte SHA-256 : intégrité assurée par HTTPS.")
        if ext in (".exe", ".msi"):
            ok, msg = verifier_signature(fichier, w["editeur"])
            if not ok:
                raise ValueError("Fichier refusé : " + msg + ".")
            lignes.append(msg.capitalize() + ".")
            if ext == ".msi":
                cmd = [os.path.join(_dossier_systeme(), "msiexec.exe"), "/i", fichier] + w.get("silencieux", [])
            else:
                cmd = [fichier] + w.get("silencieux", [])
            code, _, _ = _run(cmd, timeout=900)
            if code not in (0, 3010):
                raise ValueError("L'installation a échoué (code %d)." % code)
            lignes.append("Installé." + (" Redémarrage conseillé." if code == 3010 else ""))
        elif ext == ".zip":
            dest = os.path.join(racine, cle)
            if os.path.isdir(dest):
                shutil.rmtree(dest)
            os.makedirs(dest)
            extraire_zip(fichier, dest)
            lignes.append("Extrait dans " + dest)
        else:
            raise ValueError("Type de fichier non pris en charge.")
    except (ValueError, OSError, urllib.error.URLError, zipfile.BadZipFile, subprocess.SubprocessError) as e:
        lignes.append(str(e))
        return {"ok": False, "message": "Installation de %s annulée." % o["nom"], "lignes": lignes}
    finally:
        try:
            os.remove(fichier)
        except OSError:
            pass
    return {"ok": True, "message": "%s %s est prêt." % (o["nom"], w["version"]), "lignes": lignes}


# ── Outils de récupération gratuits officiels ──
def recuperation():
    lignes, n = [], 0
    for cle, o in LANCEURS.items():
        p = _chercher(o["exes"])
        n += bool(p)
        lignes.append("%s (%s) — %s — %s" % (o["nom"], cle, ("présent : " + p) if p else "absent", o["plus"]))
    return {"ok": True, "message": "%d outil(s) de récupération sur %d présent(s). Choisissez-en un puis « Ouvrir l'outil »."
            % (n, len(LANCEURS)), "lignes": lignes}


def _ouvrir_page(url):
    """Ouvre une page officielle figée dans LANCEURS (jamais une adresse saisie)."""
    if WINDOWS:
        os.startfile(url)
    else:
        import webbrowser
        webbrowser.open(url)


def _demarrer(o, exe):
    """Lance l'outil dans sa propre fenêtre, sans attendre (jamais de shell)."""
    import ntpath                       # chemins Windows, même lus depuis un autre système (tests)
    dossier = ntpath.dirname(exe)
    if o["fenetre"] == "cmd":           # outil en ligne de commande : la console reste ouverte sur son aide
        cmd = [ntpath.join(_dossier_systeme(), "cmd.exe"), "/k", ntpath.basename(exe), "/?"]
    else:
        cmd = [exe]
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10) if o["fenetre"] in ("console", "cmd") else 0
    subprocess.Popen(cmd, cwd=dossier, creationflags=flags, close_fds=True)


def lancer(cle):
    cle = (cle or "").strip().lower()
    o = LANCEURS.get(cle)
    if not o:
        return {"ok": False, "message": "Outil inconnu. Choisissez parmi : " + ", ".join(LANCEURS) + "."}
    if not WINDOWS:
        if o.get("installer"):
            return {"ok": True, "message": "Sous Linux, lancez-le dans un terminal :",
                    "lignes": ["sudo " + o["exes"][-1], o["plus"]]}
        return {"ok": False, "message": "%s n'existe que sous Windows." % o["nom"]}
    exe = _chercher(o["exes"])
    if exe:
        _demarrer(o, exe)
        return {"ok": True, "message": "%s s'ouvre dans sa propre fenêtre." % o["nom"], "lignes": [exe, o["plus"]]}
    if o.get("installer"):
        return {"ok": False, "message": "%s n'est pas encore installé : choisissez « %s » puis « Installer » "
                                        "(téléchargement officiel, empreinte vérifiée)." % (o["nom"], o["installer"]),
                "lignes": [o["plus"]]}
    _ouvrir_page(o["page"])
    return {"ok": True, "message": "%s n'est pas installé : sa page officielle s'ouvre. Installez-le, puis revenez ici."
            % o["nom"], "lignes": [o["page"], o["plus"]]}


def action(nom, v):
    """Point d'entrée de l'écran générique. Ne lève jamais."""
    try:
        if nom == "lister":
            return lister()
        if nom == "installer":
            return installer((v or {}).get("outil"))
        if nom == "recuperation":
            return recuperation()
        if nom == "lancer":
            return lancer((v or {}).get("outil"))
    except Exception:
        return {"ok": False, "message": "Opération impossible pour le moment."}
    return {"ok": False, "message": "Action inconnue."}
