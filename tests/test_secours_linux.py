"""Clé de secours Linux (scripts/make-rescue-usb.sh), Mosaïk pris depuis ses sources.

Tout se fait en simulation (--dry-run) sur des fichiers factices : aucune clé n'est jamais touchée.
"""
import io
import os
import shutil
import subprocess
import tarfile

import pytest

from conftest import HERE

RACINE = os.path.dirname(HERE)
SCRIPT = os.path.join(RACINE, "scripts", "make-rescue-usb.sh")
CHECK_IMAGE = os.path.join(RACINE, "scripts", "check-rescue-image.sh")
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
    src = tmp_path / "Mosaik-7.0.1"
    (src / "mosaik_app").mkdir(parents=True)
    (src / "mosaik.py").write_text("print(1)\n")
    (src / "mosaik_app" / "__init__.py").write_text("")
    tgz = tmp_path / "m.tar.gz"
    with tarfile.open(tgz, "w:gz") as t:
        t.add(src, arcname="Mosaik-7.0.1")
    return {"iso": str(iso), "cle": str(cle), "tgz": str(tgz), "src": str(src), "dir": tmp_path}


@bash
def test_syntaxe():
    r = subprocess.run(["bash", "-n", SCRIPT], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@bash
def test_syntaxe_verification_image():
    r = subprocess.run(["bash", "-n", CHECK_IMAGE], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def _paquet(nom, version, status="install ok installed"):
    return "Package: %s\nStatus: %s\nVersion: %s\n\n" % (nom, status, version)


@bash
def test_verification_image_live_complete(tmp_path):
    status = tmp_path / "status"
    status.write_text("".join((_paquet("python3", "3.11.2-1"),
                               _paquet("firefox-esr", "128.0"),
                               _paquet("efibootmgr", "17-2"),
                               _paquet("ntfs-3g", "2022.10.3"))))
    r = subprocess.run(["bash", CHECK_IMAGE, str(status)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "Python 3.11" in r.stdout and "firefox-esr" in r.stdout


@bash
def test_verification_image_live_refuse_minimale_et_python_trop_ancien(tmp_path):
    status = tmp_path / "status"
    status.write_text("".join((_paquet("python3", "3.7.3-1"),
                               _paquet("efibootmgr", "17-2", "deinstall ok config-files"))))
    r = subprocess.run(["bash", CHECK_IMAGE, str(status)], capture_output=True, text=True)
    assert r.returncode != 0
    assert "Python 3.8" in r.stderr and "navigateur" in r.stderr
    assert "ntfs-3g" in r.stderr and "image Debian/Ubuntu avec bureau" in r.stderr


@bash
def test_verification_image_live_ignore_paquets_non_installes(tmp_path):
    status = tmp_path / "status"
    status.write_text("".join((_paquet("python3", "3.8.0-1"),
                               _paquet("chromium", "120.0", "deinstall ok config-files"),
                               _paquet("firefox", "120.0"),
                               _paquet("efibootmgr", "17-2"),
                               _paquet("ntfs-3g", "2022.10.3"))))
    r = subprocess.run(["bash", CHECK_IMAGE, str(status)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "navigateur firefox" in r.stdout


@bash
def test_preflight_image_avant_confirmation_et_ecriture():
    with open(SCRIPT, encoding="utf-8") as f:
        s = f.read()
    assert 'mount -o loop,ro -- "$ISO"' in s and "unsquashfs -cat" in s
    assert "check-rescue-image.sh" in s
    assert s.index("\nverifier_image_live\n") < s.index('read -r ans') < s.index('run dd if="$ISO"')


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
        info = tarfile.TarInfo("Mosaik-7.0.1")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        t.addfile(info)
    r = lancer("--dry-run", "--iso", faux["iso"], "--tar", mauvais, "--device", faux["cle"])
    assert r.returncode != 0 and "invalide ou dangereuse" in r.stderr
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


@bash
def test_dossier_source_local(faux):
    r = lancer("--dry-run", "--iso", faux["iso"], "--source", faux["src"], "--device", faux["cle"])
    assert r.returncode == 0, r.stderr
    assert faux["src"] in r.stdout


@bash
def test_dossier_source_invalide_ou_avec_lien(faux):
    vide = os.path.join(str(faux["dir"]), "vide")
    os.mkdir(vide)
    r = lancer("--dry-run", "--iso", faux["iso"], "--source", vide, "--device", faux["cle"])
    assert r.returncode != 0 and "valide" in r.stderr
    os.symlink("/etc/passwd", os.path.join(faux["src"], "lien"))
    r = lancer("--dry-run", "--iso", faux["iso"], "--source", faux["src"], "--device", faux["cle"])
    assert r.returncode != 0 and "lien" in r.stderr


@bash
def test_version_telechargee_en_https(faux):
    r = lancer("--dry-run", "--iso", faux["iso"], "--version", "v7.0.1", "--device", faux["cle"])
    assert r.returncode == 0, r.stderr
    assert "https://github.com/asblPixels/Mosaik/archive/refs/tags/v7.0.1.tar.gz" in r.stdout
    for mauvaise in ("7.0.1", "v7.0", "v7.0.1;rm", "main", "../v1.2.3"):
        r = lancer("--dry-run", "--iso", faux["iso"], "--version", mauvaise, "--device", faux["cle"])
        assert r.returncode != 0 and "vX.Y.Z" in r.stderr, mauvaise


@bash
def test_une_seule_source(faux):
    r = lancer("--dry-run", "--iso", faux["iso"], "--device", faux["cle"])
    assert r.returncode != 0 and "une seule source" in r.stderr
    r = lancer("--dry-run", "--iso", faux["iso"], "--tar", faux["tgz"], "--version", "v1.0.0", "--device", faux["cle"])
    assert r.returncode != 0 and "une seule source" in r.stderr


@bash
def test_archive_a_plusieurs_racines_ou_parent_refusee(faux):
    for nom, membres in (("deux.tar.gz", ["A/mosaik.py", "B/x"]), ("parent.tar.gz", ["A/mosaik.py", "A/../../x"])):
        chemin = os.path.join(str(faux["dir"]), nom)
        with tarfile.open(chemin, "w:gz") as t:
            for m in membres:
                info = tarfile.TarInfo(m)
                info.size = 1
                t.addfile(info, io.BytesIO(b"x"))
        r = lancer("--dry-run", "--iso", faux["iso"], "--tar", chemin, "--device", faux["cle"])
        assert r.returncode != 0 and "dangereuse" in r.stderr, nom
