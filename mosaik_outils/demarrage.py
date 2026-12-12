"""Réparer un Windows qui ne démarre plus, depuis une clé de secours (Linux ou Windows PE) ou un autre PC.

Diagnostic en lecture seule, puis réparations ciblées, chacune précédée d'une sauvegarde :

Depuis Linux (clé de secours Linux) :
  - fichiers de démarrage UEFI manquants ou abîmés : recopiés depuis le Windows lui-même
    (C:\\Windows\\Boot\\EFI → partition EFI\\EFI\\Microsoft\\Boot), plus le chemin de secours \\EFI\\Boot\\bootx64.efi ;
  - entrée « Windows Boot Manager » absente du micrologiciel UEFI (après une mise à jour du BIOS, une pile
    changée, un Linux installé à côté…) : recréée et placée en premier (efibootmgr) ;
  - code de démarrage MBR effacé (anciens PC en mode BIOS) : rétabli (syslinux mbr.bin) et partition active fixée ;
  - volume NTFS incohérent : corrigé par ntfsfix, qui demande aussi à Windows de lancer chkdsk au prochain démarrage ;
  - Windows en veille prolongée / démarrage rapide (fichier hiberfil.sys) : signalé ; sa suppression n'est faite
    que sur demande séparée (la session en veille est alors perdue).
Depuis Windows ou Windows PE (clé de secours Windows PE) :
  - bcdboot : recrée la configuration de démarrage (BCD) et les fichiers de démarrage ;
  - chkdsk /f : répare le système de fichiers du disque Windows ;
  - DISM /RevertPendingActions : annule une mise à jour bloquée ;
  - sfc hors ligne : répare les fichiers système de Windows.

Ce que Linux ne sait pas faire (BCD absent ou faux, fichiers système de Windows abîmés) est signalé avec la
marche à suivre sur la clé Windows PE. Rien n'est écrit sans la phrase de confirmation « REPARER WINDOWS ».
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile

PHRASE = "REPARER WINDOWS"
PHRASE_VEILLE = "SUPPRIMER LA VEILLE"
GUID_ESP = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
MBR_BIN = ("/usr/lib/syslinux/mbr/mbr.bin", "/usr/share/syslinux/mbr.bin", "/usr/lib/SYSLINUX/mbr.bin",
           "/opt/mosaik/outils/mbr.bin")     # copié sur la clé de secours Linux par make-rescue-usb.sh
CHARGEUR = "\\EFI\\Microsoft\\Boot\\bootmgfw.efi"

ECRAN = {
    "titre": "Réparer un Windows qui ne démarre plus",
    "aide": "Depuis la clé de secours (ou un autre PC où le disque est branché) : Mosaïk analyse le démarrage de "
            "Windows sans rien écrire, puis répare ce qui empêche le démarrage (fichiers de démarrage, entrée UEFI, "
            "code MBR, système de fichiers, mise à jour bloquée). Chaque réparation est précédée d'une sauvegarde. "
            "Sauvez d'abord vos fichiers si le disque est abîmé (bruits, lenteurs, erreurs SMART).",
    "champs": [
        {"id": "windows", "label": "Windows à réparer (facultatif)",
         "aide": "Vide : détection automatique. Sinon la partition Windows, ex. /dev/sda3 (Linux) ou C: (Windows PE)."},
        {"id": "sauvegarde", "label": "Dossier des sauvegardes (facultatif)",
         "aide": "Vide : dossier « Mosaik-reparation » dans votre dossier personnel. Jamais sur le disque à réparer."},
        {"id": "confirmation", "label": "Confirmation (pour réparer)",
         "aide": "Tapez exactement « %s » pour lancer les réparations proposées par l'analyse. "
                 "« %s » supprime en plus la veille prolongée (la session en veille est perdue)." % (PHRASE, PHRASE_VEILLE)},
    ],
    "actions": [
        {"id": "analyser", "label": "Analyser", "aide": "Diagnostic seul, sans rien écrire."},
        {"id": "reparer", "label": "Réparer", "aide": "Applique les réparations proposées par l'analyse (phrase requise)."},
    ],
}


class Echec(Exception):
    pass


# ── exécution des commandes (remplaçable dans les tests) ────────────────────────────────────────

class Systeme:
    """Accès au système : commandes, droits, micrologiciel. Les tests en fournissent un faux."""

    windows = os.name == "nt"

    def run(self, cmd, timeout=600, entree=None):
        try:
            p = subprocess.run(cmd, input=entree, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               stdin=None if entree is not None else subprocess.DEVNULL, timeout=timeout)
            dec = lambda b: (b or b"").decode("utf-8", "replace").replace("\x00", "")  # noqa: E731 (sfc : UTF-16)
            return p.returncode, dec(p.stdout), dec(p.stderr)
        except FileNotFoundError:
            return 127, "", "outil absent : %s" % cmd[0]
        except subprocess.TimeoutExpired:
            return -1, "", "délai dépassé (%d s)" % timeout

    def uefi(self):
        return os.path.isdir("/sys/firmware/efi")

    def admin(self):
        if self.windows:
            try:
                import ctypes
                return bool(ctypes.windll.shell32.IsUserAnAdmin())
            except Exception:
                return False
        return hasattr(os, "geteuid") and os.geteuid() == 0

    def outil(self, nom):
        return shutil.which(nom)


SYS = Systeme()


class Constat:
    """Un problème (ou un point vérifié) avec la réparation qui le corrige."""

    def __init__(self, niveau, texte, reparation=None, aide="", w=None):
        self.niveau, self.texte, self.reparation, self.aide, self.w = niveau, texte, reparation, aide, w

    def ligne(self):
        return "[%s] %s%s" % (self.niveau, self.texte, (" — " + self.aide) if self.aide else "")


# ── Linux : disques, montages ─────────────────────────────────────────────────────────────────

def _lsblk(sys_):
    rc, out, _ = sys_.run(["lsblk", "-J", "-b", "-o", "NAME,PATH,TYPE,FSTYPE,PARTTYPE,LABEL,SIZE,PKNAME,MOUNTPOINT,PTTYPE,TRAN,RM"], 30)
    if rc != 0:
        raise Echec("lsblk indisponible : impossible de lister les disques.")
    return json.loads(out or "{}").get("blockdevices", [])


def _numero(nom):
    try:
        with open("/sys/class/block/%s/partition" % nom) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        m = re.search(r"(\d+)$", nom)
        return int(m.group(1)) if m else 0


def inventaire_linux(sys_=SYS):
    """Disques et partitions : [{chemin, table, usb, partitions:[{chemin, numero, fs, type, label, taille, monte}]}]."""
    disques = []
    for d in _lsblk(sys_):
        if d.get("type") != "disk" or str(d.get("name", "")).startswith(("zram", "ram", "sr")):
            continue
        parts = []
        for p in d.get("children") or []:
            if p.get("type") != "part":
                continue
            parts.append({"chemin": p.get("path") or "/dev/" + p["name"], "numero": _numero(p["name"]),
                          "fs": (p.get("fstype") or "").lower(), "type": (p.get("parttype") or "").lower(),
                          "label": p.get("label") or "", "taille": int(p.get("size") or 0),
                          "monte": p.get("mountpoint") or ""})
        disques.append({"chemin": d.get("path") or "/dev/" + d["name"], "table": (d.get("pttype") or "").lower(),
                        "usb": d.get("tran") == "usb", "partitions": parts})
    return disques


class Montage:
    """Monte une partition (lecture seule par défaut) dans un dossier temporaire ; démonte à la sortie."""

    def __init__(self, sys_, part, ecriture=False):
        self.sys, self.part, self.ecriture = sys_, part, ecriture
        self.dossier, self.temp = None, False

    def __enter__(self):
        if self.part.get("monte") and not self.ecriture:
            self.dossier = self.part["monte"]
            return self.dossier
        self.dossier = tempfile.mkdtemp(prefix="mosaik-demarrage-")
        self.temp = True
        opts = "rw" if self.ecriture else "ro"
        if self.part["fs"] == "ntfs":
            essais = [["ntfs-3g", "-o", opts, self.part["chemin"], self.dossier],
                      ["mount", "-t", "ntfs3", "-o", opts, self.part["chemin"], self.dossier]]
        else:
            essais = [["mount", "-o", opts, self.part["chemin"], self.dossier]]
        err = ""
        for cmd in essais:
            rc, _o, err = self.sys.run(cmd, 60)
            if rc == 0:
                return self.dossier
        os.rmdir(self.dossier)
        self.temp = False
        raise Echec("montage impossible de %s : %s" % (self.part["chemin"], err.strip()[:200]))

    def __exit__(self, *a):
        if self.temp:
            self.sys.run(["umount", self.dossier], 60)
            try:
                os.rmdir(self.dossier)
            except OSError:
                pass


def _existe(racine, *rel):
    """Chemin insensible à la casse (NTFS et FAT ne la distinguent pas, Linux si)."""
    p = racine
    for nom in rel:
        try:
            trouve = next((e for e in os.listdir(p) if e.lower() == nom.lower()), None)
        except OSError:
            return None
        if trouve is None:
            return None
        p = os.path.join(p, trouve)
    return p


def _veille(racine):
    """True si hiberfil.sys contient une session en veille prolongée (démarrage rapide de Windows)."""
    f = _existe(racine, "hiberfil.sys")
    if not f:
        return False
    try:
        with open(f, "rb") as h:
            return h.read(4).lower() in (b"hibr", b"rstr")
    except OSError:
        return False


def _ntfs_sale(sys_, chemin):
    """Volume marqué « à vérifier » (dirty) : ntfsinfo -m le dit sans rien écrire."""
    rc, out, err = sys_.run(["ntfsinfo", "-m", chemin], 60)
    texte = out + err
    # Volume « sale » : ntfsinfo refuse de le lire (« Volume is scheduled for check ») ou affiche DIRTY.
    return "scheduled for check" in texte.lower() or bool(re.search(r"Volume Flags:.*DIRTY", texte, re.I))


def _windows_de(sys_, part):
    """Infos d'une partition NTFS si elle contient Windows, sinon None."""
    try:
        with Montage(sys_, part) as r:
            if not _existe(r, "Windows", "System32", "config", "SYSTEM"):
                return None
            return {"partition": part, "efi_source": bool(_existe(r, "Windows", "Boot", "EFI", "bootmgfw.efi")),
                    "veille": _veille(r), "maj_bloquee": bool(_existe(r, "Windows", "WinSxS", "pending.xml")),
                    "bootmgr": bool(_existe(r, "bootmgr")), "bcd_local": bool(_existe(r, "Boot", "BCD"))}
    except Echec:
        return None


def _efi_etat(sys_, esp):
    try:
        with Montage(sys_, esp) as r:
            return {"bootmgfw": bool(_existe(r, "EFI", "Microsoft", "Boot", "bootmgfw.efi")),
                    "bcd": bool(_existe(r, "EFI", "Microsoft", "Boot", "BCD")),
                    "secours": bool(_existe(r, "EFI", "Boot", "bootx64.efi"))}
    except Echec as e:
        return {"erreur": str(e)}


def lire_mbr(chemin):
    with open(chemin, "rb") as f:
        return f.read(512)


def mbr_etat(secteur):
    """Code de démarrage présent, signature, partitions actives (table MBR)."""
    code = secteur[:440]
    actives = [i + 1 for i in range(4) if secteur[446 + 16 * i] == 0x80]
    return {"code": any(code), "signature": secteur[510:512] == b"\x55\xaa", "actives": actives}


def entrees_uefi(texte):
    """Entrées du micrologiciel (sortie de `efibootmgr -v`) : [(numéro, libellé, chemin)], ordre de démarrage."""
    ordre = []
    m = re.search(r"^BootOrder:\s*([0-9A-Fa-f,]+)", texte, re.M)
    if m:
        ordre = [x.upper() for x in m.group(1).split(",") if x]
    entrees = []
    for num, reste in re.findall(r"^Boot([0-9A-Fa-f]{4})\*?\s+(.*)$", texte, re.M):
        entrees.append((num.upper(), reste.split("\t")[0].strip(), reste))
    return entrees, ordre


def _entree_windows(texte):
    entrees, ordre = entrees_uefi(texte)
    for num, _lib, ligne in entrees:
        if "bootmgfw.efi" in ligne.lower():
            return num, ordre
    return None, ordre


# ── Linux : analyse ──────────────────────────────────────────────────────────────────────────

def analyser_linux(sys_=SYS, cible=""):
    """Diagnostic en lecture seule. Renvoie (installations, constats)."""
    installs = []
    for d in inventaire_linux(sys_):
        esp = next((p for p in d["partitions"] if p["type"] == GUID_ESP or (d["table"] == "dos" and p["type"] == "0xef")), None)
        for p in d["partitions"]:
            if p["fs"] == "bitlocker":
                installs.append({"disque": d, "partition": p, "bitlocker": True})
                continue
            if p["fs"] != "ntfs" or (cible and p["chemin"] != cible):
                continue
            w = _windows_de(sys_, p)
            if w:
                w.update(disque=d, esp=esp)
                installs.append(w)
    constats = []
    if not installs:
        constats.append(Constat("ERR", "aucun Windows trouvé sur les disques de cet ordinateur",
                                aide="disque non détecté (pilote RAID/Intel RST : essayez la clé Windows PE) ou "
                                     "partition trop abîmée (sauvez d'abord les fichiers avec Mosaïk)"))
    for w in installs:
        for c in diagnostic_linux(sys_, w):
            c.w = w                                   # chaque constat est rattaché à son Windows
            constats.append(c)
    return installs, constats


def diagnostic_linux(sys_, w):
    d, p = w["disque"], w["partition"]
    nom = "%s (%s)" % (p["chemin"], p["label"] or "Windows")
    if w.get("bitlocker"):
        return [Constat("WARN", "%s est chiffré par BitLocker" % nom,
                        aide="déverrouillez-le avec sa clé de récupération (outil « Déverrouillage » de Mosaïk, "
                             "ou manage-bde sur la clé Windows PE) avant toute réparation")]
    c = [Constat("OK", "Windows trouvé sur %s (disque %s, table %s)" % (nom, d["chemin"], d["table"] or "?"))]
    if _ntfs_sale(sys_, p["chemin"]):
        c.append(Constat("FIX", "%s : système de fichiers marqué à vérifier (arrêt brutal, coupure…)" % nom, "ntfs",
                         "ntfsfix corrige les incohérences simples et Windows lancera chkdsk au démarrage"))
    else:
        c.append(Constat("OK", "%s : système de fichiers propre" % nom))
    if w["veille"]:
        c.append(Constat("WARN", "%s : Windows est en veille prolongée (démarrage rapide)" % nom, "veille",
                         "il démarrera normalement une fois réparé ; la supprimer fait perdre la session en veille "
                         "(phrase « %s »)" % PHRASE_VEILLE))
    if w["maj_bloquee"]:
        c.append(Constat("WARN", "%s : une mise à jour Windows est restée en attente (pending.xml)" % nom,
                         aide="cause fréquente de redémarrages en boucle : sur la clé Windows PE, réparation "
                              "« annuler la mise à jour bloquée » (DISM /RevertPendingActions)"))
    if d["table"] == "gpt":
        esp = w["esp"]
        if not esp:
            c.append(Constat("ERR", "disque %s : aucune partition de démarrage EFI" % d["chemin"],
                             aide="à recréer sur la clé Windows PE (diskpart puis bcdboot) ; Mosaïk ne crée pas de partition"))
            return c
        e = _efi_etat(sys_, esp)
        if e.get("erreur"):
            c.append(Constat("ERR", "partition EFI %s illisible : %s" % (esp["chemin"], e["erreur"]),
                             aide="clé Windows PE : format de la partition EFI puis bcdboot"))
            return c
        if not e["bootmgfw"]:
            c.append(Constat("FIX", "partition EFI %s : gestionnaire de démarrage Windows absent" % esp["chemin"],
                             "efi" if w["efi_source"] else None,
                             "recopié depuis Windows\\Boot\\EFI" if w["efi_source"] else "source absente : clé Windows PE (bcdboot)"))
        elif not e["secours"]:
            c.append(Constat("FIX", "partition EFI %s : chemin de démarrage de secours absent (\\EFI\\Boot\\bootx64.efi)"
                             % esp["chemin"], "efi" if w["efi_source"] else None,
                             "certains PC ne démarrent que par ce chemin"))
        else:
            c.append(Constat("OK", "partition EFI %s : fichiers de démarrage présents" % esp["chemin"]))
        if not e["bcd"]:
            c.append(Constat("ERR", "partition EFI %s : configuration de démarrage (BCD) absente" % esp["chemin"],
                             aide="Linux ne sait pas la recréer : clé Windows PE, réparation « bcdboot »"))
        if sys_.uefi() and not d["usb"]:
            rc, out, err = sys_.run(["efibootmgr", "-v"], 30)
            if rc != 0:
                c.append(Constat("WARN", "entrées UEFI illisibles (%s)" % (err.strip()[:120] or "efibootmgr"),
                                 aide="installez efibootmgr"))
            else:
                num, ordre = _entree_windows(out)
                if not num:
                    c.append(Constat("FIX", "micrologiciel UEFI : aucune entrée « Windows Boot Manager »", "uefi",
                                     "recréée et placée en premier"))
                elif ordre and ordre[0] != num:
                    c.append(Constat("FIX", "micrologiciel UEFI : Windows n'est pas en premier (Boot%s)" % num, "uefi",
                                     "Windows est remis en premier dans l'ordre de démarrage"))
                else:
                    c.append(Constat("OK", "micrologiciel UEFI : Windows Boot Manager en premier (Boot%s)" % num))
        elif not sys_.uefi():
            c.append(Constat("WARN", "ce PC a démarré la clé en mode BIOS alors que Windows est installé en UEFI",
                             aide="redémarrez la clé en mode UEFI (menu de démarrage, ligne « UEFI : … ») pour "
                                  "pouvoir corriger l'entrée UEFI"))
    elif d["table"] == "dos":
        try:
            m = mbr_etat(lire_mbr(d["chemin"]))
        except OSError as e:
            c.append(Constat("ERR", "secteur de démarrage illisible : %s" % e))
            return c
        if not m["code"] or not m["signature"]:
            c.append(Constat("FIX", "disque %s : code de démarrage MBR absent" % d["chemin"], "mbr",
                             "rétabli (le contenu des partitions n'est pas touché)"))
        if not m["actives"]:
            c.append(Constat("FIX", "disque %s : aucune partition active" % d["chemin"], "mbr",
                             "la partition qui contient bootmgr est rendue active"))
        if m["code"] and m["signature"] and m["actives"]:
            c.append(Constat("OK", "disque %s : code MBR et partition active présents" % d["chemin"]))
    return c


# ── Linux : réparations ──────────────────────────────────────────────────────────────────────

def _sauvegarde_dir(dossier, disque):
    base = os.path.abspath(os.path.expanduser(dossier or os.path.join("~", "Mosaik-reparation")))
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, datetime.datetime.now().strftime("demarrage-%Y%m%d-%H%M%S"))


def _verifier_sauvegarde_hors_disque(sys_, dossier, disque):
    """Refus si le dossier des sauvegardes est sur le disque à réparer."""
    rc, src, _ = sys_.run(["findmnt", "-n", "-o", "SOURCE", "-T", dossier], 10)
    src = re.sub(r"\[.*\]$", "", src.strip())
    if rc == 0 and src.startswith(disque["chemin"]):
        raise Echec("le dossier des sauvegardes %s est sur le disque à réparer : choisissez la clé ou un autre disque" % dossier)


class Ecriture:
    """Rend le disque modifiable le temps des réparations (les clés de secours le verrouillent), puis rétablit."""

    def __init__(self, sys_, disque):
        self.sys, self.disque, self.avant = sys_, disque, {}

    def __enter__(self):
        for dev in [self.disque["chemin"]] + [p["chemin"] for p in self.disque["partitions"]]:
            rc, out, _ = self.sys.run(["blockdev", "--getro", dev], 10)
            self.avant[dev] = out.strip() == "1"
            if self.avant[dev]:
                self.sys.run(["blockdev", "--setrw", dev], 10)
        return self

    def __exit__(self, *a):
        for dev, ro in self.avant.items():
            if ro:
                self.sys.run(["blockdev", "--setro", dev], 10)


def _copier_arbre(src, dst, rapport):
    for racine, _dirs, fichiers in os.walk(src):
        rel = os.path.relpath(racine, src)
        cible = os.path.normpath(os.path.join(dst, rel))
        os.makedirs(cible, exist_ok=True)
        for f in fichiers:
            shutil.copyfile(os.path.join(racine, f), os.path.join(cible, f))
            rapport.append(os.path.join(rel, f))


def reparer_efi(sys_, w, sauvegarde):
    """Recopie les fichiers de démarrage de Windows sur la partition EFI (sauvegarde zip d'abord)."""
    esp, part = w["esp"], w["partition"]
    copies = []
    with Montage(sys_, part) as win, Montage(sys_, esp, ecriture=True) as efi:
        src = _existe(win, "Windows", "Boot", "EFI")
        if not src:
            raise Echec("Windows\\Boot\\EFI introuvable : utilisez bcdboot sur la clé Windows PE")
        dossier_efi = _existe(efi, "EFI")
        os.makedirs(sauvegarde, exist_ok=True)
        archive = os.path.join(sauvegarde, "partition-EFI-avant.zip")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            for racine, _d, fs in os.walk(dossier_efi or efi):
                for f in fs:
                    p = os.path.join(racine, f)
                    z.write(p, os.path.relpath(p, efi))
        boot = _existe(efi, "EFI", "Microsoft", "Boot") or os.path.join(efi, "EFI", "Microsoft", "Boot")
        _copier_arbre(src, boot, copies)
        polices = _existe(win, "Windows", "Boot", "Fonts")
        if polices:
            _copier_arbre(polices, os.path.join(boot, "Fonts"), copies)
        secours = _existe(efi, "EFI", "Boot") or os.path.join(efi, "EFI", "Boot")
        os.makedirs(secours, exist_ok=True)
        if not _existe(secours, "bootx64.efi"):
            shutil.copyfile(os.path.join(boot, "bootmgfw.efi"), os.path.join(secours, "bootx64.efi"))
            copies.append("EFI\\Boot\\bootx64.efi")
        sys_.run(["sync"], 60)
    return "fichiers de démarrage recopiés (%d fichiers) ; ancienne partition EFI sauvegardée : %s" % (len(copies), archive)


def reparer_uefi(sys_, w):
    """Recrée l'entrée « Windows Boot Manager » du micrologiciel et la place en premier."""
    rc, out, err = sys_.run(["efibootmgr", "-v"], 30)
    if rc != 0:
        raise Echec("efibootmgr : %s" % err.strip()[:200])
    num, ordre = _entree_windows(out)
    if not num:
        rc, out, err = sys_.run(["efibootmgr", "--create", "--disk", w["disque"]["chemin"], "--part",
                                 str(w["esp"]["numero"]), "--label", "Windows Boot Manager", "--loader", CHARGEUR], 30)
        if rc != 0:
            raise Echec("création de l'entrée UEFI refusée : %s" % err.strip()[:200])
        return "entrée UEFI « Windows Boot Manager » créée et placée en premier"
    nouvel = [num] + [x for x in ordre if x != num]
    rc, _o, err = sys_.run(["efibootmgr", "--bootorder", ",".join(nouvel)], 30)
    if rc != 0:
        raise Echec("ordre de démarrage refusé : %s" % err.strip()[:200])
    return "Windows Boot Manager (Boot%s) remis en premier" % num


def reparer_mbr(sys_, w, sauvegarde, mbr_bin=None):
    """Rétablit le code MBR (440 octets, table de partitions intacte) et la partition active."""
    disque = w["disque"]["chemin"]
    mbr_bin = mbr_bin or next((p for p in MBR_BIN if os.path.exists(p)), None)
    if not mbr_bin:
        raise Echec("mbr.bin (paquet syslinux-common) absent : clé Windows PE, bootrec /fixmbr")
    with open(mbr_bin, "rb") as f:
        code = f.read(440)
    if len(code) < 400:
        raise Echec("mbr.bin invalide")
    os.makedirs(sauvegarde, exist_ok=True)
    with open(disque, "rb") as f:
        debut = f.read(1 << 20)
    with open(os.path.join(sauvegarde, "debut-du-disque-avant.bin"), "wb") as f:
        f.write(debut)
    msgs = []
    secteur = debut[:512]
    etat = mbr_etat(secteur)
    if not etat["code"] or not etat["signature"]:
        nouveau = code[:440].ljust(440, b"\x00") + secteur[440:510] + b"\x55\xaa"
        fd = os.open(disque, os.O_WRONLY)
        try:
            os.pwrite(fd, nouveau, 0)
            os.fsync(fd)
        finally:
            os.close(fd)
        msgs.append("code de démarrage MBR rétabli")
    if not etat["actives"]:
        cible = w["partition"]["numero"]
        rc, _o, err = sys_.run(["sfdisk", "--activate", disque, str(cible)], 60)
        if rc != 0:
            raise Echec("activation de la partition refusée : %s" % err.strip()[:200])
        msgs.append("partition %d rendue active" % cible)
    return " ; ".join(msgs) + " ; début du disque sauvegardé dans %s" % sauvegarde


def reparer_ntfs(sys_, w):
    p = w["partition"]
    if p.get("monte"):
        raise Echec("%s est monté sur %s : démontez-le d'abord" % (p["chemin"], p["monte"]))
    rc, out, err = sys_.run(["ntfsfix", p["chemin"]], 900)
    if rc != 0:
        if "hibernat" in (out + err).lower():
            raise Echec("Windows est en veille prolongée (démarrage rapide) : le disque ne peut pas être réparé sans "
                        "supprimer cette veille. Relancez avec la phrase « %s » (la session en veille est perdue), "
                        "ou utilisez chkdsk sur la clé Windows PE" % PHRASE_VEILLE)
        raise Echec("ntfsfix : %s" % " ".join((err or out).split())[-300:])
    return "système de fichiers corrigé par ntfsfix ; Windows lancera chkdsk au prochain démarrage (laissez-le finir)"


def supprimer_veille(sys_, w):
    """Supprime la session en veille prolongée (hiberfil.sys) : Windows redémarre « à froid »."""
    p = w["partition"]
    d = tempfile.mkdtemp(prefix="mosaik-veille-")
    try:
        rc, _o, err = sys_.run(["ntfs-3g", "-o", "remove_hiberfile", p["chemin"], d], 120)
        if rc != 0:
            raise Echec("suppression de la veille refusée : %s" % err.strip()[:200])
        sys_.run(["umount", d], 60)
    finally:
        try:
            os.rmdir(d)
        except OSError:
            pass
    return "veille prolongée supprimée : Windows démarrera normalement (la session en veille est perdue)"


def reparer_linux(sys_, installs, constats, sauvegarde="", veille=False):
    """Applique, pour chaque Windows, les réparations proposées par l'analyse. Renvoie les lignes du compte rendu."""
    lignes = []
    for w in installs:
        if w.get("bitlocker"):
            continue
        p = w["partition"]
        a_faire = {c.reparation for c in constats if c.reparation and c.w is w}
        if not veille:
            a_faire.discard("veille")
        if not a_faire:
            continue
        dossier = _sauvegarde_dir(sauvegarde, w["disque"])
        _verifier_sauvegarde_hors_disque(sys_, os.path.dirname(dossier), w["disque"])
        with Ecriture(sys_, w["disque"]):
            for rep, fn in (("efi", lambda: reparer_efi(sys_, w, dossier)),
                            ("uefi", lambda: reparer_uefi(sys_, w)),
                            ("mbr", lambda: reparer_mbr(sys_, w, dossier)),
                            ("veille", lambda: supprimer_veille(sys_, w)),
                            ("ntfs", lambda: reparer_ntfs(sys_, w))):
                if rep not in a_faire:
                    continue
                try:
                    lignes.append("[OK] %s : %s" % (p["chemin"], fn()))
                except (Echec, OSError) as e:
                    lignes.append("[ERR] %s : %s" % (p["chemin"], e))
    return lignes


# ── Windows / Windows PE ─────────────────────────────────────────────────────────────────────

PS_INVENTAIRE = r"""
$ErrorActionPreference = 'SilentlyContinue'
$disques = @(Get-Disk | ForEach-Object { [pscustomobject]@{ Numero=[int]$_.Number; Style=[string]$_.PartitionStyle;
  LectureSeule=[bool]$_.IsReadOnly; Bus=[string]$_.BusType; Nom=[string]$_.FriendlyName } })
$parts = @(Get-Partition | ForEach-Object { [pscustomobject]@{ Disque=[int]$_.DiskNumber; Numero=[int]$_.PartitionNumber;
  Lettre=[string]$_.DriveLetter; Gpt=[string]$_.GptType; Mbr=[string]$_.MbrType; Active=[bool]$_.IsActive; Taille=[int64]$_.Size } })
[pscustomobject]@{ Disques=$disques; Partitions=$parts; Systeme=$env:SystemDrive } | ConvertTo-Json -Depth 4
"""


def inventaire_windows(sys_=SYS):
    rc, out, err = sys_.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", PS_INVENTAIRE], 120)
    if rc != 0 or not out.strip():
        raise Echec("inventaire des disques impossible : %s" % err.strip()[:200])
    return json.loads(out)


def windows_installes(inv, existe=os.path.exists):
    """Partitions avec lettre contenant Windows (hors système en cours, sauf Windows PE dont le système est X:)."""
    systeme = (inv.get("Systeme") or "").rstrip(":").upper()
    res = []
    for p in inv.get("Partitions") or []:
        l = (p.get("Lettre") or "").strip().upper()
        if not l or l == systeme or l == "X":
            continue
        if existe("%s:\\Windows\\System32\\config\\SYSTEM" % l):
            res.append(p)
    return res


def commandes_windows(lettre, esp_lettre, style, actions):
    """Commandes exactes des réparations Windows (affichées avant exécution)."""
    w = lettre.rstrip(":").upper() + ":"
    cmds = []
    # chkdsk d'abord : il répare le volume et le démonte (/x) ; sur la clé Windows PE, le volume revient
    # ensuite en écriture (le disque vient d'être déverrouillé) pour DISM, bcdboot et sfc.
    if "chkdsk" in actions:
        cmds.append(("réparer le système de fichiers", ["chkdsk", w, "/f", "/x"]))
    if "dism" in actions:
        cmds.append(("annuler la mise à jour bloquée", ["dism", "/Image:%s\\" % w, "/Cleanup-Image", "/RevertPendingActions"]))
    if "bcdboot" in actions:
        s = (esp_lettre or w).rstrip(":").upper() + ":"
        cmds.append(("recréer le démarrage", ["bcdboot", w + "\\Windows", "/s", s, "/f", "UEFI" if style == "GPT" else "BIOS"]))
    if "sfc" in actions:
        cmds.append(("réparer les fichiers système", ["sfc", "/scannow", "/offbootdir=%s\\" % w, "/offwindir=%s\\Windows" % w]))
    return cmds


def lettre_libre(utilisees):
    for l in "SRQPONMLKJIHGT":
        if l not in utilisees:
            return l
    raise Echec("aucune lettre de lecteur libre pour la partition EFI")


def _diskpart(sys_, lignes):
    f = os.path.join(tempfile.gettempdir(), "mosaik-diskpart-%d.txt" % os.getpid())
    with open(f, "w", encoding="ascii") as h:
        h.write("\n".join(lignes) + "\n")
    try:
        return sys_.run(["diskpart", "/s", f], 120)
    finally:
        os.remove(f)


def analyser_windows(sys_=SYS, cible="", existe=os.path.exists):
    inv = inventaire_windows(sys_)
    disques = {d["Numero"]: d for d in inv.get("Disques") or []}
    installs, constats = [], []
    for p in windows_installes(inv, existe):
        l = p["Lettre"].upper()
        if cible and l != cible.rstrip(":").upper():
            continue
        d = disques.get(p["Disque"], {})
        esp = next((x for x in inv["Partitions"] if x["Disque"] == p["Disque"] and GUID_ESP in (x.get("Gpt") or "").lower()), None)
        active = next((x for x in inv["Partitions"] if x["Disque"] == p["Disque"] and x.get("Active")), None)
        w = {"lettre": l, "disque": p["Disque"], "numero": p["Numero"], "style": (d.get("Style") or "").upper(),
             "esp": esp, "active": active, "lecture_seule": bool(d.get("LectureSeule"))}
        installs.append(w)
        avant = len(constats)
        constats.append(Constat("OK", "Windows trouvé sur %s: (disque %d, %s)" % (l, p["Disque"], w["style"] or "?")))
        if existe("%s:\\Windows\\WinSxS\\pending.xml" % l):
            constats.append(Constat("WARN", "%s: mise à jour Windows restée en attente" % l, "dism",
                                    "annulée par DISM /RevertPendingActions"))
        constats.append(Constat("INFO", "%s: réparation du système de fichiers proposée" % l, "chkdsk", "chkdsk /f"))
        constats.append(Constat("INFO", "%s: configuration de démarrage recréée" % l, "bcdboot",
                                "bcdboot (corrige BCD absent ou faux, fichiers EFI, partition active)"))
        constats.append(Constat("INFO", "%s: vérification des fichiers système proposée" % l, "sfc",
                                "sfc hors ligne (10 à 30 minutes)"))
        if w["style"] == "GPT" and not esp:
            constats.append(Constat("ERR", "disque %d : aucune partition EFI" % p["Disque"],
                                    aide="à recréer avec diskpart (create partition efi size=260, format fs=fat32) "
                                         "puis bcdboot"))
        for c in constats[avant:]:
            c.w = w
    if not installs:
        constats.append(Constat("ERR", "aucun Windows trouvé (les partitions sans lettre sont ignorées)",
                                aide="diskpart : list volume, puis assign letter=W sur la partition Windows"))
    return installs, constats


def reparer_windows(sys_, installs, constats, actions_autorisees=("dism", "chkdsk", "bcdboot", "sfc")):
    lignes = []
    for w in installs:
        l = w["lettre"]
        actions = {c.reparation for c in constats if c.reparation and c.w is w} & set(actions_autorisees)
        if not actions:
            continue
        deverrouille = False
        if w["lecture_seule"]:                        # clé Windows PE : disques internes verrouillés au démarrage
            _diskpart(sys_, ["select disk %d" % w["disque"], "attributes disk clear readonly"])
            deverrouille = True
        esp_lettre = None
        try:
            if "bcdboot" in actions:
                if w["style"] == "GPT" and w["esp"]:
                    esp_lettre = (w["esp"].get("Lettre") or "").strip()
                    if not esp_lettre:
                        esp_lettre = lettre_libre({(x.get("Lettre") or "").upper() for x in [w["esp"]]} | {l})
                        _diskpart(sys_, ["select disk %d" % w["disque"], "select partition %d" % w["esp"]["Numero"],
                                         "assign letter=%s" % esp_lettre])
                elif w["active"] and w["active"].get("Lettre"):
                    esp_lettre = w["active"]["Lettre"]
                elif w["style"] != "GPT" and not w["active"]:
                    # ancien PC en mode BIOS sans partition active : Windows lui-même devient la partition active
                    _diskpart(sys_, ["select disk %d" % w["disque"], "select partition %d" % w["numero"], "active"])
                    lignes.append("[OK] %s: partition Windows rendue active" % l)
            for nom, cmd in commandes_windows(l, esp_lettre, w["style"], actions):
                rc, out, err = sys_.run(cmd, 4 * 3600)
                texte = (out + err).strip().splitlines()[-1:] or [""]
                ok = rc == 0 or (cmd[0] == "chkdsk" and rc in (1, 2))
                lignes.append("[%s] %s: %s — %s" % ("OK" if ok else "ERR", l, nom, texte[0][:200]))
        finally:
            if deverrouille:
                _diskpart(sys_, ["select disk %d" % w["disque"], "attributes disk set readonly"])
    return lignes


# ── points d'entrée ──────────────────────────────────────────────────────────────────────────

def analyser(sys_=SYS, cible=""):
    if sys_.windows:
        return analyser_windows(sys_, cible)
    return analyser_linux(sys_, cible)


def reparer(sys_=SYS, cible="", sauvegarde="", veille=False):
    if not sys_.admin():
        raise Echec("droits administrateur nécessaires")
    installs, constats = analyser(sys_, cible)
    if sys_.windows:
        return constats, reparer_windows(sys_, installs, constats)
    return constats, reparer_linux(sys_, installs, constats, sauvegarde, veille)


def action(nom, v, sys_=SYS):
    v = v or {}
    cible = (v.get("windows") or "").strip()
    try:
        if nom == "analyser":
            _i, constats = analyser(sys_, cible)
            a_faire = sorted({c.reparation for c in constats if c.reparation})
            return {"ok": True, "message": ("Réparations proposées : %s. Tapez « %s » pour les lancer." %
                                            (", ".join(a_faire), PHRASE)) if a_faire else "Rien à réparer automatiquement.",
                    "lignes": [c.ligne() for c in constats]}
        if nom == "reparer":
            phrase = (v.get("confirmation") or "").strip()
            if phrase not in (PHRASE, PHRASE_VEILLE):
                return {"ok": False, "message": "Tapez exactement « %s » dans Confirmation pour réparer." % PHRASE}
            constats, faites = reparer(sys_, cible, v.get("sauvegarde") or "", veille=phrase == PHRASE_VEILLE)
            ok = bool(faites) and not any(x.startswith("[ERR]") for x in faites)
            return {"ok": ok, "message": "Réparations terminées : redémarrez sans la clé." if ok
                    else ("Certaines réparations ont échoué." if faites else "Aucune réparation possible depuis ce système."),
                    "lignes": faites + ["", "Restent à traiter :"] +
                    [c.ligne() for c in constats if c.niveau in ("ERR", "WARN") and not c.reparation]}
    except Echec as e:
        return {"ok": False, "message": str(e)}
    return {"ok": False, "message": "Action inconnue."}


def cli(argv=None, sys_=SYS, entree=input, sortie=print):
    """mosaik demarrage [--windows PART] [--sauvegarde DOSSIER] [--analyser] : mode texte interactif."""
    import argparse
    ap = argparse.ArgumentParser(prog="mosaik demarrage", description=ECRAN["titre"])
    ap.add_argument("--windows", default="", help="partition Windows (ex. /dev/sda3 ou C:) ; vide : détection")
    ap.add_argument("--sauvegarde", default="", help="dossier des sauvegardes (jamais sur le disque à réparer)")
    ap.add_argument("--analyser", action="store_true", help="diagnostic seul, sans rien écrire")
    ap.add_argument("--confirmer", default="", help="phrase de confirmation (pour un script)")
    ap.add_argument("--journal", default="", help="écrire aussi le compte rendu dans ce fichier (Mosaik.exe n'a pas de console)")
    a = ap.parse_args(argv)
    if a.journal:
        ecran = sortie

        def sortie(texte):
            with open(a.journal, "a", encoding="utf-8") as f:
                f.write(texte + "\n")
            try:
                ecran(texte)
            except Exception:
                pass
    sortie("\n  Mosaïk — %s\n" % ECRAN["titre"])
    try:
        installs, constats = analyser(sys_, a.windows)
    except Echec as e:
        sortie("  Erreur : %s" % e)
        return 2
    for c in constats:
        sortie("  " + c.ligne())
    a_faire = sorted({c.reparation for c in constats if c.reparation})
    if a.analyser or not a_faire:
        sortie("\n  " + ("Rien à réparer automatiquement." if not a_faire else "Analyse seule : rien n'a été écrit."))
        return 0
    sortie("\n  Réparations proposées : %s" % ", ".join(a_faire))
    sortie("  Une sauvegarde est faite avant chaque écriture. Sauvez d'abord vos fichiers si le disque est abîmé.")
    if not a.confirmer and a.journal:
        sortie("  Phrase de confirmation absente : rien n'a été écrit.")
        return 1
    phrase = a.confirmer or entree("  Pour lancer, tapez exactement « %s » (Entrée = annuler) : " % PHRASE).strip()
    if phrase not in (PHRASE, PHRASE_VEILLE):
        sortie("  Annulé : rien n'a été écrit.")
        return 1
    try:
        constats, faites = reparer(sys_, a.windows, a.sauvegarde, veille=phrase == PHRASE_VEILLE)
    except Echec as e:
        sortie("  Erreur : %s" % e)
        return 2
    for l in faites:
        sortie("  " + l)
    if faites and not any(x.startswith("[ERR]") for x in faites):
        sortie("\n  Terminé : retirez la clé et redémarrez. Laissez Windows finir sa vérification de disque.")
        return 0
    return 1
