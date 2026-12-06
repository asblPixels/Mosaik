"""Clé de secours Windows PE (scripts/creer-cle-secours.ps1, packaging/winpe/) et installeur Windows.
(La clé Linux est testée dans test_secours_linux.py.)

Rien ne peut être construit ni démarré ici (il faut Windows, l'ADK et une clé) : les scripts PowerShell
sont vérifiés par analyse statique (présence et ordre des garde-fous), et par l'analyseur syntaxique
de PowerShell quand pwsh est installé.
"""
import os
import re
import shutil
import subprocess

import pytest

from conftest import HERE

RACINE = os.path.dirname(HERE)
CREER = os.path.join(RACINE, "scripts", "creer-cle-secours.ps1")
WINPE = os.path.join(RACINE, "packaging", "winpe")
SECOURS = os.path.join(WINPE, "secours.ps1")
STARTNET = os.path.join(WINPE, "startnet.cmd")
WORKFLOW = os.path.join(RACINE, ".github", "workflows", "winpe.yml")


def lire(p):
    with open(p, encoding="utf-8-sig") as f:
        return f.read()


def code(p):
    """Le script sans ses commentaires (les garde-fous doivent être dans le code, pas dans un commentaire)."""
    return "\n".join(l for l in lire(p).splitlines() if not l.lstrip().startswith("#"))


def test_doc_presente_les_deux_cles():
    doc = lire(os.path.join(RACINE, "docs", "SECOURS.md"))
    assert "make-rescue-usb.sh" in doc and "creer-cle-secours.ps1" in doc
    assert "Mosaik-linux.tar.gz" not in doc


@pytest.mark.parametrize("p", [CREER, SECOURS])
def test_bom_utf8(p):
    # PowerShell 5.1 (Windows et Windows PE) lit un fichier sans BOM en ANSI : accents cassés.
    with open(p, "rb") as f:
        assert f.read(3) == b"\xef\xbb\xbf"


def test_adk_verifie_avec_liens_officiels():
    s = code(CREER)
    assert "KitsRoot10" in s and "DandISetEnv.bat" in s and "copype.cmd" in s and "winpe.wim" in s
    assert "https://learn.microsoft.com/" in s
    assert re.search(r"if \(\$manque\.Count -gt 0\)[\s\S]*?LIEN_ADK[\s\S]*?exit 1", s)


def test_construction_winpe():
    s = code(CREER)
    assert "copype amd64" in s
    pos = [s.index('"WinPE-%s"' % c) for c in ("WMI", "NetFx", "Scripting", "PowerShell", "StorageWMI")]
    assert pos == sorted(pos)                             # ordre des dépendances de WinPE-PowerShell
    assert "_en-us.cab" in s                              # paquets de langue des composants
    assert "/Set-ScratchSpace:512" in s
    assert "Windows\\System32\\startnet.cmd" in s and "Mosaik.exe" in s
    assert "/Unmount-Image" in s and "/Commit" in s and "/Discard" in s   # image refermée même en cas d'échec


def test_cle_garde_fous_et_ordre():
    s = code(CREER)
    assert "MakeWinPEMedia /UFD" in s and "MakeWinPEMedia /ISO" in s
    assert "$d.IsSystem -or $d.IsBoot" in s               # refus du disque système
    assert '$d.BusType -ne "USB"' in s
    assert "$env:SystemDrive" in s and "$MAX_CLE" in s and "AutoriserGrand" in s
    assert 'Read-Host "Pour confirmer, tapez exactement : $phrase"' in s
    assert "-cne $phrase" in s                            # comparaison exacte, sensible à la casse
    assert "IsInRole" in s                                # droits administrateur
    # contrôles et phrase AVANT la moindre écriture, nouveau contrôle juste avant MakeWinPEMedia /UFD
    assert s.index("$cible = Test-Cible") < s.index("-cne $phrase") < s.index("copype amd64") < s.index("/Mount-Image")
    ufd = s.index("MakeWinPEMedia /UFD")
    assert s.rindex("Test-Cible $Lecteur", 0, ufd) > s.index("/Unmount-Image")
    assert "SerialNumber" in s


def test_simulation_n_ecrit_rien():
    s = code(CREER)
    m = re.search(r"function Lancer\(.*?\n\}", s, re.S)
    assert m and "if ($Simulation)" in m.group(0) and "return" in m.group(0)
    assert re.search(r"if \(\$Simulation\) \{\s*Write-Host \"\[simulation\] copie", s)


@pytest.mark.parametrize("p", [CREER, SECOURS])
def test_pas_de_code_dangereux(p):
    s = code(p)
    for interdit in ("Invoke-Expression", "iex ", "Invoke-WebRequest", "DownloadFile", "Format-Volume",
                     "Clear-Disk", "Initialize-Disk", "clean"):
        assert interdit not in s, interdit


def test_startnet():
    with open(STARTNET, "rb") as f:
        b = f.read()
    b.decode("ascii")                                     # cmd.exe : pas d'accent (page de code)
    assert b"\r\n" in b and b.count(b"\n") == b.count(b"\r\n")
    lignes = [l for l in b.decode().splitlines() if l and not l.lower().startswith(("rem", "@echo"))]
    assert lignes[0] == "wpeinit"
    assert "X:\\Mosaik\\secours.ps1" in b.decode()


def test_demarrage_lecture_seule():
    s = code(SECOURS)
    assert '"attributes disk set readonly"' in s
    assert s.index("Lock-DisquesInternes $disqueCle") < s.index("$url = Start-Mosaik")   # verrou avant Mosaïk
    m = re.search(r"function Test-Interne.*?\n\}", s, re.S)
    assert m and "$disqueCle" in m.group(0) and '-ne "USB"' in m.group(0)
    assert "mosaik-secours.id" in s and "mosaik-secours.id" in code(CREER)
    assert "n'a pas pu être verrouillé" in s


def test_deverrouillage_seulement_sur_demande():
    s = code(SECOURS)
    assert s.count("attributes disk clear readonly") == 1
    m = re.search(r"function Unlock-PourEffacement.*?\n\}", s, re.S)
    assert m
    f = m.group(0)
    assert "clear readonly" in f
    assert f.index("-cne $phrase") < f.index("clear readonly")
    assert '"DEVERROUILLER DISQUE $n"' in f and "c'est la clé de secours" in f


def test_interface_sans_navigateur_embarque():
    s = code(SECOURS)
    assert "--no-browser" in s and "--sans-root" in s and "MOSAIK_IDLE_EXIT" in s
    assert "MOSAIK_URL" in s and "\\Navigateur" in s
    assert "--cli \\\\.\\PhysicalDrive" in s                  # mode texte de secours
    assert "Invoke-WebRequest" not in s
    assert "Navigateur" in code(CREER) and "Invoke-WebRequest" not in code(CREER)


def test_workflow_manuel_uniquement():
    wf = lire(WORKFLOW)
    on = re.search(r"^on:\n((?:[ #].*\n|\n)*)", wf, re.M).group(1)
    assert "workflow_dispatch" in on
    for interdit in ("pull_request", "push", "schedule", "workflow_run"):
        assert interdit not in on, interdit
    assert "creer-cle-secours.ps1 -Iso" in wf
    assert "contents: read" in wf


@pytest.mark.skipif(shutil.which("pwsh") is None, reason="PowerShell (pwsh) absent")
@pytest.mark.parametrize("p", [CREER, SECOURS])
def test_syntaxe_powershell(p):
    cmd = ("$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$null,[ref]$e);"
           " if ($e) { $e | ForEach-Object { $_.ToString() }; exit 1 }" % p.replace("'", "''"))
    r = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", cmd],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


def test_installeur_inno():
    with open(os.path.join(RACINE, "packaging", "mosaik.iss"), encoding="utf-8-sig") as f:
        iss = f.read()
    for attendu in ("OutputBaseFilename=Mosaik-Setup", "DefaultDirName={autopf}", "[Icons]",
                    "{autodesktop}", "{group}", "{uninstallexe}", "PrivilegesRequired=admin",
                    "AppId={{"):
        assert attendu in iss, attendu
    with open(os.path.join(RACINE, "packaging", "mosaik.iss"), "rb") as f:
        assert f.read(3) == b"\xef\xbb\xbf"          # BOM UTF-8 : accents corrects sous Inno Setup


def test_workflow_publie_l_installeur():
    with open(os.path.join(RACINE, ".github", "workflows", "release.yml"), encoding="utf-8") as f:
        wf = f.read()
    assert "packaging\\mosaik.iss" in wf
    assert "gh release create \"$V\" dist/Mosaik-Setup.exe " in wf
