"""Réparer un Windows qui ne démarre plus (mosaik_outils/demarrage.py).

1. Analyse des outils et commandes Windows : tests purs, partout.
2. Pannes réelles reconstituées (root + losetup + ntfs-3g + mkfs.vfat, sinon ignorés) :
   - PC UEFI : disque GPT, partition EFI sans gestionnaire de démarrage, entrée UEFI disparue,
     Windows en veille prolongée et mise à jour bloquée ;
   - ancien PC BIOS : disque MBR sans code de démarrage ni partition active.
   Les réparations sont réellement appliquées sur ces disques, puis vérifiées octet par octet.
   Seul le micrologiciel UEFI (efibootmgr) est simulé : il n'existe pas dans un conteneur.
"""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile

import pytest

from mosaik_outils import demarrage as D

EFIBOOT_SANS_WINDOWS = """BootCurrent: 0001
BootOrder: 0001,0000
Boot0000* UEFI: PXE IPv4	PciRoot(0x0)/Pci(0x1c,0x0)/MAC(001122334455,0)/IPv4(0.0.0.0)
Boot0001* debian	HD(1,GPT,1234-ab,0x800,0x32000)/File(\\EFI\\debian\\shimx64.efi)
"""
EFIBOOT_WINDOWS_SECOND = """BootCurrent: 0001
BootOrder: 0001,0003
Boot0001* debian	HD(1,GPT,1234,0x800,0x32000)/File(\\EFI\\debian\\shimx64.efi)
Boot0003* Windows Boot Manager	HD(1,GPT,1234,0x800,0x32000)/File(\\EFI\\Microsoft\\Boot\\bootmgfw.efi)WINDOWS.........
"""


# ── 1. Analyse et commandes ───────────────────────────────────────────────────────────────────

def test_entrees_uefi():
    e, ordre = D.entrees_uefi(EFIBOOT_WINDOWS_SECOND)
    assert ordre == ["0001", "0003"]
    assert [x[0] for x in e] == ["0001", "0003"] and e[1][1] == "Windows Boot Manager"
    assert D._entree_windows(EFIBOOT_WINDOWS_SECOND) == ("0003", ["0001", "0003"])
    assert D._entree_windows(EFIBOOT_SANS_WINDOWS)[0] is None


def test_mbr_etat():
    vide = bytearray(512)
    assert D.mbr_etat(bytes(vide)) == {"code": False, "signature": False, "actives": []}
    vide[0:3] = b"\xfa\x33\xc0"
    vide[510:512] = b"\x55\xaa"
    vide[446 + 16] = 0x80
    assert D.mbr_etat(bytes(vide)) == {"code": True, "signature": True, "actives": [2]}


def test_commandes_windows():
    cmds = dict(D.commandes_windows("C", "S", "GPT", {"dism", "chkdsk", "bcdboot", "sfc"}))
    assert cmds["recréer le démarrage"] == ["bcdboot", "C:\\Windows", "/s", "S:", "/f", "UEFI"]
    assert cmds["réparer le système de fichiers"] == ["chkdsk", "C:", "/f", "/x"]
    assert cmds["annuler la mise à jour bloquée"] == ["dism", "/Image:C:\\", "/Cleanup-Image", "/RevertPendingActions"]
    assert cmds["réparer les fichiers système"] == ["sfc", "/scannow", "/offbootdir=C:\\", "/offwindir=C:\\Windows"]
    bios = dict(D.commandes_windows("D:", None, "MBR", {"bcdboot"}))
    assert bios["recréer le démarrage"][-1] == "BIOS" and bios["recréer le démarrage"][3] == "D:"
    # ordre : disque réparé (et démonté), puis mise à jour annulée, AVANT de recréer le démarrage
    noms = [n for n, _c in D.commandes_windows("C", "S", "GPT", {"dism", "chkdsk", "bcdboot", "sfc"})]
    assert noms.index("réparer le système de fichiers") < noms.index("annuler la mise à jour bloquée") < noms.index("recréer le démarrage")


INV_WINPE = {"Systeme": "X:", "Disques": [{"Numero": 0, "Style": "GPT", "LectureSeule": True, "Bus": "NVMe", "Nom": "SSD"},
                                          {"Numero": 1, "Style": "MBR", "LectureSeule": False, "Bus": "USB", "Nom": "Clé"}],
             "Partitions": [{"Disque": 0, "Numero": 1, "Lettre": "", "Gpt": "{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}", "Mbr": "", "Active": False, "Taille": 1},
                            {"Disque": 0, "Numero": 3, "Lettre": "C", "Gpt": "{ebd0a0a2-b9e5-4433-87c0-68b6b72699c7}", "Mbr": "", "Active": False, "Taille": 1},
                            {"Disque": 1, "Numero": 1, "Lettre": "E", "Gpt": "", "Mbr": "12", "Active": True, "Taille": 1}]}


class FauxWindows(D.Systeme):
    windows = True

    def __init__(self, inv=INV_WINPE):
        self.inv, self.cmds, self.diskpart = inv, [], []

    def run(self, cmd, timeout=600, entree=None):
        if cmd[0] == "powershell":
            return 0, json.dumps(self.inv), ""
        if cmd[0] == "diskpart":
            with open(cmd[2], encoding="ascii") as f:
                self.diskpart.append(f.read().strip().splitlines())
            return 0, "", ""
        self.cmds.append(cmd)
        return 0, "terminé", ""

    def admin(self):
        return True


def test_windows_pe_analyse_et_reparation():
    existe = lambda p: p in ("C:\\Windows\\System32\\config\\SYSTEM", "C:\\Windows\\WinSxS\\pending.xml",  # noqa: E731
                             "E:\\Windows\\System32\\config\\SYSTEM")   # E: est la clé USB… mais avec un Windows
    s = FauxWindows()
    installs, constats = D.analyser_windows(s, existe=existe)
    assert [w["lettre"] for w in installs] == ["C", "E"]
    rep_c = {c.reparation for c in constats if c.w is installs[0] and c.reparation}
    assert rep_c == {"dism", "chkdsk", "bcdboot", "sfc"}
    lignes = D.reparer_windows(s, installs[:1], constats)
    # disque 0 verrouillé par la clé WinPE : déverrouillé AVANT, reverrouillé APRÈS
    assert s.diskpart[0] == ["select disk 0", "attributes disk clear readonly"]
    assert s.diskpart[1] == ["select disk 0", "select partition 1", "assign letter=S"]
    assert s.diskpart[-1] == ["select disk 0", "attributes disk set readonly"]
    assert [c[0] for c in s.cmds] == ["chkdsk", "dism", "bcdboot", "sfc"]
    assert ["bcdboot", "C:\\Windows", "/s", "S:", "/f", "UEFI"] in s.cmds
    assert all(l.startswith("[OK]") for l in lignes)


def test_windows_en_cours_jamais_propose():
    inv = dict(INV_WINPE, Systeme="C:")
    assert D.windows_installes(inv, existe=lambda p: True) == [INV_WINPE["Partitions"][2]]


def test_phrase_obligatoire():
    r = D.action("reparer", {"confirmation": "reparer windows"}, sys_=FauxWindows())
    assert not r["ok"] and D.PHRASE in r["message"]


def test_cli_annule_sans_phrase(monkeypatch):
    s = FauxWindows()
    existe = lambda p: p == "C:\\Windows\\System32\\config\\SYSTEM"  # noqa: E731
    monkeypatch.setattr(D, "analyser", lambda sys_, cible="": D.analyser_windows(sys_, cible, existe=existe))
    sortie = []
    rc = D.cli([], sys_=s, entree=lambda q: "", sortie=sortie.append)
    assert rc == 1 and s.cmds == [] and any("rien n'a été écrit" in l for l in sortie)


def test_outil_enregistre_dans_mosaik():
    from mosaik_outils import features, plugin
    assert "demarrage" in plugin.OUTILS and any(f[0] == "demarrage" for f in features.FEATURES)


# ── 2. Pannes réelles reconstituées ───────────────────────────────────────────────────────────

MIO = 1 << 20


def _fat_noyau():
    try:
        with open("/proc/filesystems") as f:
            return "vfat" in f.read()
    except OSError:
        return False


def _monter_fat(dev, dossier, ecriture):
    """vfat du noyau ; sinon (conteneur sans module FAT) fusefat, réservé aux tests."""
    if _fat_noyau():
        return ["mount", "-o", "rw" if ecriture else "ro", dev, dossier]
    return ["fusefat", "-o", "rw+" if ecriture else "ro", dev, dossier]


OUTILS = ("losetup", "mkfs.ntfs", "ntfs-3g", "mkfs.vfat", "sfdisk", "ntfsfix", "ntfsinfo")
REEL = pytest.mark.skipif(not (hasattr(os, "geteuid") and os.geteuid() == 0 and all(shutil.which(o) for o in OUTILS)
                               and os.path.exists("/dev/fuse") and os.path.exists(D.MBR_BIN[0])
                               and (_fat_noyau() or shutil.which("fusefat"))),
                          reason="root, losetup, ntfs-3g, dosfstools, syslinux-common et FUSE requis")

def _run(*cmd):
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()


class FauxPC(D.Systeme):
    """Vrai système (montages, ntfsfix, sfdisk…) ; seuls lsblk et le micrologiciel UEFI sont simulés."""

    windows = False

    def __init__(self, disque, parts, table, uefi=True, nvram=EFIBOOT_SANS_WINDOWS):
        self.disque, self.parts, self.table, self._uefi, self.nvram = disque, parts, table, uefi, nvram

    def uefi(self):
        return self._uefi

    def admin(self):
        return True

    def run(self, cmd, timeout=600, entree=None):
        if cmd[0] == "lsblk":
            enfants = [{"name": os.path.basename(p["chemin"]), "path": p["chemin"], "type": "part", "fstype": p["fs"],
                        "parttype": p["type"], "label": "", "size": p["taille"], "mountpoint": None} for p in self.parts]
            return 0, json.dumps({"blockdevices": [{"name": os.path.basename(self.disque), "path": self.disque, "type": "disk",
                                                    "pttype": self.table, "tran": "nvme", "children": enfants}]}), ""
        if cmd[0] == "efibootmgr":
            if "--create" in cmd:
                self.nvram = self.nvram.replace("BootOrder: ", "BootOrder: 0007,") + \
                    "Boot0007* %s\tHD(%s,GPT)/File(%s)\n" % (cmd[cmd.index("--label") + 1], cmd[cmd.index("--part") + 1],
                                                            cmd[cmd.index("--loader") + 1])
            elif "--bootorder" in cmd:
                import re
                self.nvram = re.sub(r"BootOrder: .*", "BootOrder: " + cmd[cmd.index("--bootorder") + 1], self.nvram)
            return 0, self.nvram, ""
        if cmd[0] == "mount" and any(p["fs"] == "vfat" and p["chemin"] in cmd for p in self.parts):
            cmd = _monter_fat(cmd[-2], cmd[-1], "rw" in cmd[cmd.index("-o") + 1].split(","))
        return super().run(cmd, timeout, entree)


def _loop(img, debut=0, taille=0):
    args = ["losetup", "--find", "--show"]
    if debut:
        args += ["--offset", str(debut)]
    if taille:
        args += ["--sizelimit", str(taille)]
    return _run(*(args + [img]))


def _ecrire_ntfs(dev, fichiers):
    m = tempfile.mkdtemp()
    _run("ntfs-3g", dev, m)
    try:
        for rel, data in fichiers.items():
            p = os.path.join(m, *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(data)
    finally:
        _run("umount", m)
        os.rmdir(m)


def _lire_vfat(dev):
    m = tempfile.mkdtemp()
    _run(*_monter_fat(dev, m, False))
    try:
        out = {}
        for r, _d, fs in os.walk(m):
            for f in fs:
                with open(os.path.join(r, f), "rb") as h:
                    out[os.path.relpath(os.path.join(r, f), m).replace(os.sep, "/").lower()] = h.read()
        return out
    finally:
        _run("umount", m)
        os.rmdir(m)


BOOTMGFW = b"MZ" + os.urandom(4000)
WINDOWS = {"Windows/System32/config/SYSTEM": b"regf" + bytes(4000),
           "Windows/Boot/EFI/bootmgfw.efi": BOOTMGFW, "Windows/Boot/EFI/bootmgr.efi": b"MZ" + os.urandom(3000),
           "Windows/Boot/EFI/fr-FR/bootmgfw.efi.mui": b"MUI" + os.urandom(500),
           "Windows/Boot/Fonts/segmono_boot.ttf": b"\x00\x01\x00\x00" + os.urandom(800)}


@pytest.fixture
def pc_uefi(tmp_path):
    img = str(tmp_path / "disque-gpt.img")
    with open(img, "wb") as f:
        f.truncate(160 * MIO)
    _run("sgdisk", "-n", "1:2048:+64M", "-t", "1:EF00", "-n", "2:0:0", "-t", "2:0700", img)
    disque = _loop(img)
    esp = _loop(img, 2048 * 512, 64 * MIO)
    debut2 = (2048 + 64 * 2048) * 512
    win = _loop(img, debut2, 160 * MIO - debut2 - 34 * 512)
    _run("mkfs.vfat", "-F", "32", esp)
    m = tempfile.mkdtemp()
    _run(*_monter_fat(esp, m, True))
    os.makedirs(os.path.join(m, "EFI", "Microsoft", "Boot"))
    with open(os.path.join(m, "EFI", "Microsoft", "Boot", "BCD"), "wb") as f:
        f.write(b"regf" + bytes(2000))                     # BCD présent ; bootmgfw.efi effacé (la panne)
    _run("umount", m)
    os.rmdir(m)
    subprocess.run(["mkfs.ntfs", "-q", "-F", "-f", win], check=True, capture_output=True)
    _ecrire_ntfs(win, dict(WINDOWS, **{"hiberfil.sys": b"HIBR" + bytes(4092),
                                       "Windows/WinSxS/pending.xml": b"<PendingTransaction/>"}))
    parts = [{"chemin": esp, "fs": "vfat", "type": D.GUID_ESP, "taille": 64 * MIO},
             {"chemin": win, "fs": "ntfs", "type": "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7", "taille": 90 * MIO}]
    yield FauxPC(disque, parts, "gpt"), esp, win, tmp_path
    for dev in (esp, win, disque):
        subprocess.run(["losetup", "-d", dev])


@REEL
def test_reel_pc_uefi(pc_uefi):
    s, esp, win, tmp = pc_uefi
    installs, constats = D.analyser(s)
    textes = "\n".join(c.ligne() for c in constats)
    assert len(installs) == 1
    assert "gestionnaire de démarrage Windows absent" in textes
    assert "aucune entrée « Windows Boot Manager »" in textes
    assert "veille prolongée" in textes and "pending.xml" in textes
    assert {c.reparation for c in constats if c.reparation} == {"efi", "uefi", "veille"}

    r = D.action("reparer", {"confirmation": D.PHRASE, "sauvegarde": str(tmp / "sauv")}, sys_=s)
    assert r["ok"], r
    efi = _lire_vfat(esp)
    assert hashlib.sha1(efi["efi/microsoft/boot/bootmgfw.efi"]).digest() == hashlib.sha1(BOOTMGFW).digest()
    assert efi["efi/boot/bootx64.efi"] == BOOTMGFW                         # chemin de secours
    assert "efi/microsoft/boot/fr-fr/bootmgfw.efi.mui" in efi and "efi/microsoft/boot/fonts/segmono_boot.ttf" in efi
    assert efi["efi/microsoft/boot/bcd"].startswith(b"regf")               # BCD existant conservé
    assert D._entree_windows(s.nvram)[0] == "0007" and D.entrees_uefi(s.nvram)[1][0] == "0007"
    sauv = [os.path.join(r_, f) for r_, _d, fs in os.walk(tmp / "sauv") for f in fs]
    assert any(p.endswith("partition-EFI-avant.zip") for p in sauv)
    # la veille n'est PAS supprimée sans la phrase dédiée
    m = tempfile.mkdtemp()
    _run("ntfs-3g", "-o", "ro", win, m)
    try:
        assert D._veille(m)
    finally:
        _run("umount", m)
        os.rmdir(m)

    installs, constats = D.analyser(s)
    reste = {c.reparation for c in constats if c.reparation}
    assert reste == {"veille"}, [c.ligne() for c in constats]
    assert "Windows Boot Manager en premier" in "\n".join(c.ligne() for c in constats)

    r = D.action("reparer", {"confirmation": D.PHRASE_VEILLE, "sauvegarde": str(tmp / "sauv")}, sys_=s)
    assert r["ok"], r
    installs, constats = D.analyser(s)
    assert not {c.reparation for c in constats if c.reparation}


@REEL
def test_reel_ntfs_sale_puis_chkdsk_programme(pc_uefi):
    s, esp, win, tmp = pc_uefi
    subprocess.run(["ntfsfix", win], capture_output=True)              # volume « sale » (arrêt brutal)
    installs, constats = D.analyser(s)
    assert any(c.reparation == "ntfs" for c in constats)
    ntfs = [c for c in constats if c.reparation == "ntfs"]
    # Windows en veille prolongée : ntfsfix refuse ; le message dit quoi faire, sans jargon
    lignes = D.reparer_linux(s, installs, ntfs)
    assert lignes[0].startswith("[ERR]") and D.PHRASE_VEILLE in lignes[0] and "\n" not in lignes[0]
    # avec la phrase de la veille : veille supprimée D'ABORD, puis le disque est corrigé
    veille = [c for c in constats if c.reparation == "veille"]
    lignes = D.reparer_linux(s, installs, veille + ntfs, veille=True)
    assert [l[:5] for l in lignes] == ["[OK] ", "[OK] "], lignes
    assert "veille prolongée supprimée" in lignes[0] and "chkdsk" in lignes[1]


@pytest.fixture
def pc_bios(tmp_path):
    img = str(tmp_path / "disque-mbr.img")
    with open(img, "wb") as f:
        f.truncate(96 * MIO)
    subprocess.run(["sfdisk", "-q", img], input="label: dos\n2048,,7\n", text=True, check=True, capture_output=True)
    with open(img, "r+b") as f:
        f.write(bytes(440))                                  # code de démarrage effacé (la panne)
        f.seek(446)
        f.write(b"\x00")                                     # plus aucune partition active
    disque = _loop(img)
    win = _loop(img, 2048 * 512, 96 * MIO - 2048 * 512)
    subprocess.run(["mkfs.ntfs", "-q", "-F", "-f", "-p", "2048", "-H", "255", "-S", "63", win], check=True, capture_output=True)
    _ecrire_ntfs(win, dict(WINDOWS, **{"bootmgr": b"BOOTMGR" + bytes(1000), "Boot/BCD": b"regf" + bytes(1000)}))
    parts = [{"chemin": win, "fs": "ntfs", "type": "0x7", "taille": 94 * MIO}]
    s = FauxPC(disque, parts, "dos", uefi=False)
    s.parts[0]["numero"] = 1
    yield s, disque, img, tmp_path
    for dev in (win, disque):
        subprocess.run(["losetup", "-d", dev])


@REEL
def test_reel_pc_bios(pc_bios, monkeypatch):
    s, disque, img, tmp = pc_bios
    monkeypatch.setattr(D, "_numero", lambda nom: 1)
    with open(img, "rb") as f:
        table_avant = f.read(512)[446:510]
    installs, constats = D.analyser(s)
    textes = "\n".join(c.ligne() for c in constats)
    assert "code de démarrage MBR absent" in textes and "aucune partition active" in textes
    r = D.action("reparer", {"confirmation": D.PHRASE, "sauvegarde": str(tmp / "sauv")}, sys_=s)
    assert r["ok"], r
    with open(img, "rb") as f:
        secteur = f.read(512)
    with open(D.MBR_BIN[0], "rb") as f:
        assert secteur[:440] == f.read(440)
    assert secteur[510:512] == b"\x55\xaa" and secteur[446] == 0x80
    assert secteur[447:510] == table_avant[1:]                          # partitions intactes (hors drapeau actif)
    sauv = [os.path.join(r_, f) for r_, _d, fs in os.walk(tmp / "sauv") for f in fs]
    assert any(p.endswith("debut-du-disque-avant.bin") and os.path.getsize(p) == MIO for p in sauv)
    installs, constats = D.analyser(s)
    assert not {c.reparation for c in constats if c.reparation}
    assert struct.unpack("<H", secteur[510:512])[0] == 0xAA55


# ── 3. Branchement dans les clés de secours ───────────────────────────────────────────────────

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _code(rel, enc="utf-8"):
    with open(os.path.join(RACINE, rel), encoding=enc) as f:
        return "\n".join(l for l in f.read().splitlines() if not l.lstrip().startswith("#"))


def test_cle_winpe_menu_reparer():
    s = _code(os.path.join("packaging", "winpe", "secours.ps1"), "utf-8-sig")
    assert '"8" { Repair-Windows }' in s and "8  Réparer un Windows qui ne démarre plus" in s
    # analyse sans écriture, puis phrase exacte (sensible à la casse) avant toute réparation
    analyse = s.index("demarrage --analyser --journal")
    phrase = s.index('if ($r -cne $phrase)', analyse)
    reparer = s.index("demarrage --confirmer")
    assert analyse < phrase < reparer and '$phrase = "%s"' % D.PHRASE in s
    assert "-Wait" in s[analyse - 200:analyse] and "-Wait" in s[reparer - 200:reparer]


def test_cle_linux_raccourci_reparer():
    s = _code(os.path.join("scripts", "make-rescue-usb.sh"))
    assert "mosaik-reparer-windows" in s and "python3 /opt/mosaik/mosaik.py demarrage" in s
    assert "Terminal=true" in s and "/opt/mosaik/outils/mbr.bin" in s
    assert "/opt/mosaik/outils/mbr.bin" in D.MBR_BIN


def test_commande_mosaik_demarrage():
    r = subprocess.run([__import__("sys").executable, os.path.join(RACINE, "mosaik.py"), "demarrage", "--help"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "--analyser" in r.stdout and "--journal" in r.stdout
