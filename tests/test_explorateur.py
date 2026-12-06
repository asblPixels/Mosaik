"""Explorateur des fichiers retrouvés : détection légère d'un support branché, aperçu texte / hexadécimal,
récupération sélective (copie des fichiers cochés, jamais d'écriture sur la source)."""
import hashlib
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import synth  # noqa: E402

from mosaik_app.api import explorateur  # noqa: E402
from mosaik_app.job import Job  # noqa: E402


def _sha(p):
    with open(p, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def test_empreinte_linux_change_quand_on_branche(tmp_path):
    for n, s in (("sda", "1000"), ("loop0", "8")):
        (tmp_path / n).mkdir()
        (tmp_path / n / "size").write_text(s)
    a = explorateur._empreinte_linux(str(tmp_path))
    assert "sda=1000" in a and "loop0" not in a
    (tmp_path / "sdb").mkdir()
    (tmp_path / "sdb" / "size").write_text("64")
    assert explorateur._empreinte_linux(str(tmp_path)) != a
    assert explorateur._empreinte_linux(str(tmp_path / "absent")) == "l:"


def test_empreinte_windows_simulee():
    presents = {"\\\\.\\PhysicalDrive0", "\\\\.\\PhysicalDrive1"}
    vus = []

    def ouvrir(p):
        vus.append(p)
        return p in presents
    a = explorateur._empreinte_windows(ouvrir, lambda: 0b100)
    assert a == "w:0,1:4" and len(vus) == 32
    presents.add("\\\\.\\PhysicalDrive3")
    assert explorateur._empreinte_windows(ouvrir, lambda: 0b10100) == "w:0,1,3:14"


@pytest.mark.skipif(os.name != "nt", reason="Windows seulement")
def test_empreinte_windows_reelle():
    assert explorateur.empreinte().startswith("w:")


def test_apercu_texte_et_hexa(tmp_path):
    t = tmp_path / "note.txt"
    t.write_text("Bonjour Mosaïk\nligne 2\n", encoding="utf-8")
    r = explorateur.apercu({"path": str(t), "ext": "txt"})
    assert r["mode"] == "texte" and "Mosaïk" in r["texte"] and not r["tronque"]
    b = tmp_path / "x.bin"
    b.write_bytes(bytes(range(256)) * 20)
    r = explorateur.apercu({"path": str(b), "ext": "bin"})
    assert r["mode"] == "hexa" and r["tronque"] and len(r["lignes"]) == 64
    assert r["lignes"][0].startswith("00000000  00 01 02")
    w = tmp_path / "vieux.csv"
    w.write_bytes("caf\xe9;cr\xe8me\n".encode("cp1252"))
    assert explorateur.apercu({"path": str(w), "ext": "csv"})["texte"].startswith("café")


def _fiches(tmp_path):
    sortie = tmp_path / "sortie"
    (sortie / "a").mkdir(parents=True)
    fiches = []
    for i, (nom, origin, cat, ext) in enumerate([
            ("Photo.jpg", "Users/Léa/Photos/Photo.jpg", "Noms d'origine", "jpg"),
            ("piege.txt", "../../piege.txt", "Noms d'origine", "txt"),
            ("jpg_000000001000.jpg", "", "Images", "jpg"),
            ("doc.pdf", "Documents/doc.pdf", "Noms d'origine", "pdf")]):
        p = sortie / "a" / ("%d_%s" % (i, nom))
        p.write_bytes(os.urandom(500 + i))
        fiches.append({"id": i, "name": nom, "origin": origin, "cat": cat, "ext": ext, "path": str(p), "size": 500 + i})
    return fiches


def test_recuperation_selective_garde_l_arborescence(tmp_path):
    src = tmp_path / "disque.img"
    src.write_bytes(b"\x00" * 4096)
    avant = (_sha(str(src)), os.path.getmtime(str(src)))
    fiches = _fiches(tmp_path)
    dest = tmp_path / "choix"
    code, r = explorateur.recuperer_selection([0, 1, 2, 99], str(dest), source=str(src), fichiers=fiches,
                                              meme_disque=lambda a, b: False)
    assert code == 200 and r["copies"] == 3 and r["manquants"] == [99]
    assert _sha(str(dest / "Users" / "Léa" / "Photos" / "Photo.jpg")) == _sha(fiches[0]["path"])
    assert (dest / "Images" / "JPG" / "jpg_000000001000.jpg").is_file()
    assert (dest / "_" / "_" / "piege.txt").is_file()                     # « .. » neutralisé : reste dans le dossier
    assert not (tmp_path / "piege.txt").exists()
    assert (_sha(str(src)), os.path.getmtime(str(src))) == avant           # source jamais touchée
    # une seconde copie ne remplace rien : suffixe « (2) »
    code, r = explorateur.recuperer_selection([0], str(dest), source=str(src), fichiers=fiches,
                                              meme_disque=lambda a, b: False)
    assert (dest / "Users" / "Léa" / "Photos" / "Photo (2).jpg").is_file()


def test_recuperation_selective_refus(tmp_path):
    fiches = _fiches(tmp_path)
    ok = lambda a, b: False                                                # noqa: E731
    assert explorateur.recuperer_selection([0], "", "x", fiches, ok)[0] == 400
    assert explorateur.recuperer_selection([], str(tmp_path / "d"), "x", fiches, ok)[0] == 400
    code, r = explorateur.recuperer_selection([0], str(tmp_path / "d"), "/dev/sdz", fiches, lambda a, b: True)
    assert code == 400 and "disque analysé" in r["erreur"] and not (tmp_path / "d").exists()


def test_de_bout_en_bout_noms_d_origine_et_dates(tmp_path):
    """Analyse réelle d'un volume FAT16 synthétique, puis récupération d'un seul fichier coché."""
    from mosaik_app import recuperation
    files = [{"name": "PHOTO~1", "ext": "JPG", "long": "Vacances.jpg", "data": os.urandom(9000), "deleted": True},
             {"name": "RAPPOR~1", "ext": "PDF", "long": "Rapport.pdf", "data": os.urandom(7000), "deleted": True,
              "dir": "Documents"}]
    vol, _ = synth.fat16_volume(files)
    img = tmp_path / "carte.img"
    img.write_bytes(vol)
    job = Job()
    (tmp_path / "out").mkdir()
    n = recuperation.native_recover(str(img), str(tmp_path / "out"), job, set())
    assert n == 2
    rap = [f for f in job.files if f["origin"].endswith("Rapport.pdf")][0]
    assert rap["origin"] == "Documents/Rapport.pdf" and "mtime" in rap   # date d'origine transmise (filtre « date »)
    code, r = explorateur.recuperer_selection([rap["id"]], str(tmp_path / "choix"), source=str(img),
                                              fichiers=job.files, meme_disque=lambda a, b: False)
    assert code == 200 and r["copies"] == 1
    with open(str(tmp_path / "choix" / "Documents" / "Rapport.pdf"), "rb") as fh:
        assert fh.read() == files[1]["data"]
    assert not (tmp_path / "choix" / "Vacances.jpg").exists()
