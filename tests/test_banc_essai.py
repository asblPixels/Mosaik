"""Tests (sans root, sans disque) du banc d'essai tests_bench/ : garde-fous d'écriture, résumé, désactivation par défaut."""
import os
import subprocess
import sys

import pytest

from tests_bench import outils_bench as ob
from tests_bench import resume

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_garde_refuse_tout_ce_qui_n_est_pas_au_banc(tmp_path):
    b = ob.Banc(str(tmp_path))
    for dev in ("/dev/sda", "/dev/nvme0n1", "/dev/loop0", "/dev/loop99", "/dev/md0", "/dev/mapper/root", "/etc/passwd",
                "/dev/../etc/passwd", "relatif", "", None, "/dev/loop0\x00", "/dev/sda1"):
        with pytest.raises(ob.Refus):
            b.garde(dev)
    with pytest.raises(ob.Refus):
        b.ecrire("/dev/sda", b"x")
    with pytest.raises(ob.Refus):
        b.remplir("/dev/loop0", 1, 4096)


def test_garde_refuse_une_loop_adossee_hors_du_banc(tmp_path):
    """Même enregistrée dans le registre, une loop dont le support n'est pas dans le banc est refusée."""
    b = ob.Banc(str(tmp_path))
    b.autorises["/dev/loop0"] = "faux"
    with pytest.raises(ob.Refus):
        b.garde("/dev/loop0")                  # /sys indisponible ou support ailleurs : refus dans les deux cas


def test_chemins_du_banc_confines(tmp_path):
    b = ob.Banc(str(tmp_path / "banc"))
    os.makedirs(b.racine, exist_ok=True)
    assert b.chemin("a/b.img").startswith(b.racine + os.sep)
    for mauvais in ("../dehors", "/etc/passwd", "a/../../x"):
        with pytest.raises(ob.Refus):
            b.chemin(mauvais)
    p = b.creer_fichier("x.img", 4096)
    assert os.path.getsize(p) == 4096
    with pytest.raises(FileExistsError):
        b.creer_fichier("x.img", 4096)         # jamais d'écrasement
    for refus in ("../x", "/tmp/x.img"):
        with pytest.raises(ob.Refus):
            b.table_mbr(refus)


def test_noms_de_mappage_et_commandes_controles(tmp_path):
    b = ob.Banc(str(tmp_path))
    for nom in ("root", "../x", "mosaik_x y", "mosaik_"):
        with pytest.raises(ob.Refus):
            b.luks_declarer(nom)
    with pytest.raises(AssertionError):
        ob.lancer("echo pas de shell")          # chaîne refusée : liste d'arguments uniquement
    assert ob.lancer([sys.executable, "-c", "print(7)"]).stdout.strip() == "7"
    with pytest.raises(RuntimeError):
        ob.lancer([sys.executable, "-c", "raise SystemExit(3)"])


def test_octets_et_sha_reproductibles(tmp_path):
    assert ob.octets(1000, 5) == ob.octets(1000, 5) != ob.octets(1000, 6)
    assert len(ob.octets(0, 1)) == 0
    p = tmp_path / "f"
    p.write_bytes(ob.octets(3 * ob.MIB + 7, 2))
    import hashlib
    assert ob.sha256_fichier(str(p)) == hashlib.sha256(p.read_bytes()).hexdigest()
    assert ob.sha256_fichier(str(p), 10, 100) == hashlib.sha256(p.read_bytes()[10:110]).hexdigest()
    assert ob.lire(str(p), 5, 20) == p.read_bytes()[5:25]
    assert ob.taille_bloc(str(p)) == p.stat().st_size


def test_fermer_supprime_le_dossier(tmp_path):
    b = ob.Banc(str(tmp_path / "t"))
    os.makedirs(b.racine)
    b._nettoyage.append(lambda: 1 / 0)         # un nettoyage défaillant ne bloque pas les suivants
    b.creer_fichier("a", 10)
    b.fermer()
    assert not os.path.exists(b.racine)


def test_resume_markdown():
    data = {"noyau": "6.8", "python": "3.12", "root": True, "outils": {"mdadm": "mdadm - v4.3", "mkfs.exfat": None},
            "resultats": [
                {"id": "tests_bench/test_bench_raid.py::test_raid[5-3]", "resultat": "passed", "duree": 1.234,
                 "detail": "", "mesures": [["RAID 5", "identique | ok"]]},
                {"id": "tests_bench/test_bench_luks.py::test_x", "resultat": "failed", "duree": 0.5, "detail": "AssertionError: boum", "mesures": []},
                {"id": "tests_bench/test_bench_formatage.py::test_formater[exfat]", "resultat": "skipped", "duree": 0, "detail": "outil absent : mkfs.exfat", "mesures": []}]}
    md = resume.rendre(data)
    assert "**1 OK, 1 échec(s), 1 ignoré(s)**" in md
    assert md.index("ÉCHEC") < md.index("| OK |") < md.index("ignoré |")       # échecs d'abord
    assert "### Échecs" in md and "boum" in md
    assert "| mkfs.exfat | absent |" in md and "mdadm - v4.3" in md
    assert "identique / ok" in md                                            # le « | » ne casse pas le tableau
    assert "Aucun résultat" in resume.rendre({})
    assert "SANS droits root" in resume.rendre(dict(data, root=False))


def test_resume_cli_json_absent(tmp_path):
    r = subprocess.run([sys.executable, "-I", os.path.join(RACINE, "tests_bench", "resume.py"), str(tmp_path / "rien.json")],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "Aucun résultat" in r.stdout


def test_banc_desactive_par_defaut():
    """Sans MOSAIK_BENCH ni GITHUB_ACTIONS, tout le banc est ignoré (jamais d'échec ni d'écriture)."""
    env = {k: v for k, v in os.environ.items() if k not in ("MOSAIK_BENCH", "GITHUB_ACTIONS", "MOSAIK_BENCH_JSON")}
    r = subprocess.run([sys.executable, "-m", "pytest", "tests_bench", "-q", "-p", "no:cacheprovider"],
                       cwd=RACINE, env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout[-800:]
    assert "passed" not in r.stdout.splitlines()[-1] and "skipped" in r.stdout.splitlines()[-1], r.stdout[-400:]
