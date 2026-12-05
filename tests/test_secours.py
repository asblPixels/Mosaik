"""Clé de secours (scripts/make-rescue-usb.sh) et installeur Windows (packaging/mosaik.iss).

Tout se fait en simulation (--dry-run) sur des fichiers factices : aucune clé n'est jamais touchée.
"""
import os
import shutil
import subprocess
import tarfile

import pytest

from conftest import HERE

RACINE = os.path.dirname(HERE)
SCRIPT = os.path.join(RACINE, "scripts", "make-rescue-usb.sh")
bash = pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="script Linux (bash absent ou Windows)")


def lancer(*args):
    return subprocess.run(["bash", SCRIPT] + list(args), capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL)


@pytest.fixture
def faux(tmp_path):
    iso = tmp_path / "debian-live.iso"
    with open(iso, "wb") as f:
        f.truncate(120 * 1024 * 1024)
    cle = tmp_path / "cle.img"
    with open(cle, "wb") as f:
        f.truncate(1024 * 1024 * 1024)
    src = tmp_path / "src"
    (src / "Mosaik-linux").mkdir(parents=True)
    (src / "Mosaik-linux" / "mosaik.py").write_text("print(1)\n")
    tgz = tmp_path / "m.tar.gz"
    with tarfile.open(tgz, "w:gz") as t:
        t.add(src / "Mosaik-linux", arcname="Mosaik-linux")
    return {"iso": str(iso), "cle": str(cle), "tgz": str(tgz), "dir": tmp_path}


@bash
def test_syntaxe():
    r = subprocess.run(["bash", "-n", SCRIPT], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@bash
def test_shellcheck_si_present():
    if shutil.which("shellcheck") is None:
        pytest.skip("shellcheck absent")
    r = subprocess.run(["shellcheck", SCRIPT], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout


@bash
def test_simulation_ok(faux):
    r = lancer("--dry-run", "--iso", faux["iso"], "--tar", faux["tgz"], "--device", faux["cle"])
    assert r.returncode == 0, r.stderr
    assert "MODE SIMULATION" in r.stdout
    assert "EFFACER " + faux["cle"] in r.stdout          # phrase de confirmation annoncée
    assert "[simulation] dd if=" in r.stdout and "mkfs.ext4" in r.stdout
    assert os.path.getsize(faux["cle"]) == 1024 * 1024 * 1024
    with open(faux["cle"], "rb") as f:                   # la fausse clé n'a pas été écrite
        assert f.read(4096) == b"\0" * 4096


@bash
def test_ubuntu_reconnu_et_parametre(faux):
    iso = os.path.join(str(faux["dir"]), "ubuntu-24.04-desktop.iso")
    shutil.copy(faux["iso"], iso)
    r = lancer("--dry-run", "--iso", iso, "--tar", faux["tgz"], "--device", faux["cle"])
    assert r.returncode == 0, r.stderr
    assert "casper-rw" in r.stdout and "persistent" in r.stdout


@bash
def test_famille_inconnue_refusee(faux):
    iso = os.path.join(str(faux["dir"]), "x.iso")
    shutil.copy(faux["iso"], iso)
    r = lancer("--dry-run", "--iso", iso, "--tar", faux["tgz"], "--device", faux["cle"])
    assert r.returncode != 0 and "--distro" in r.stderr


@bash
def test_somme_incorrecte_refusee(faux):
    r = lancer("--dry-run", "--iso", faux["iso"], "--tar", faux["tgz"], "--device", faux["cle"],
               "--iso-sha256", "a" * 64)
    assert r.returncode != 0 and "SHA-256" in r.stderr


@bash
def test_paquet_dangereux_refuse(faux):
    mauvais = os.path.join(str(faux["dir"]), "mauvais.tar.gz")
    with tarfile.open(mauvais, "w:gz") as t:
        info = tarfile.TarInfo("Mosaik-linux")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        t.addfile(info)
    r = lancer("--dry-run", "--iso", faux["iso"], "--tar", mauvais, "--device", faux["cle"])
    assert r.returncode != 0 and "invalide ou dangereux" in r.stderr
    vide = os.path.join(str(faux["dir"]), "vide.tar.gz")
    with open(vide, "wb") as f:
        f.write(b"pas une archive")
    r = lancer("--dry-run", "--iso", faux["iso"], "--tar", vide, "--device", faux["cle"])
    assert r.returncode != 0


@bash
def test_cle_trop_petite_refusee(faux):
    petite = os.path.join(str(faux["dir"]), "petite.img")
    with open(petite, "wb") as f:
        f.truncate(200 * 1024 * 1024)
    r = lancer("--dry-run", "--iso", faux["iso"], "--tar", faux["tgz"], "--device", petite)
    assert r.returncode != 0 and "trop petite" in r.stderr


@bash
def test_hors_simulation_refuse_un_fichier(faux):
    # sans --dry-run, une cible qui n'est pas un périphérique bloc est toujours refusée
    r = lancer("--iso", faux["iso"], "--tar", faux["tgz"], "--device", faux["cle"])
    assert r.returncode != 0
    assert os.path.getsize(faux["cle"]) == 1024 * 1024 * 1024


@bash
def test_options_invalides(faux):
    assert lancer("--iso", faux["iso"]).returncode != 0
    assert lancer("--bidon").returncode != 0
    r = lancer("--dry-run", "--iso", faux["iso"], "--tar", faux["tgz"], "--device", "--oops")
    assert r.returncode != 0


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
    assert "dist/Mosaik.exe dist/Mosaik-Setup.exe dist/Mosaik-linux.tar.gz" in wf
