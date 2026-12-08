"""Non-régression des protections sur données synthétiques."""
import threading
import zlib

import pytest

from mosaik_outils import plugin, raid, reparation, stockage, ultra_turbo


def test_budget_decompression_cumulatif():
    rep = reparation.Rapport()
    rep.budget = 9
    for _ in range(2):
        assert rep.decompresser(zlib.decompressobj(), zlib.compress(b"abcd")) == b"abcd"
    with pytest.raises(reparation.Echec):
        rep.decompresser(zlib.decompressobj(), zlib.compress(b"abcd"))


def test_image_raid_incomplete(tmp_path):
    class Source:
        size = 10

        def read(self, offset, taille):
            return b"123" if offset == 0 else b""

    resultat = raid.assembler(Source(), str(tmp_path), arret=threading.Event())
    assert not resultat["ok"]
    assert not list(tmp_path.iterdir())


def test_ecriture_interrompue(tmp_path):
    cible = tmp_path / "registre.json"
    cible.write_bytes(b"ancien")
    with pytest.raises(OSError):
        with stockage.ecriture_atomique(cible) as f:
            f.write(b"nouveau")
            raise OSError("interruption")
    assert cible.read_bytes() == b"ancien"
    assert list(tmp_path.iterdir()) == [cible]


def test_identifiant_invalide():
    assert plugin._action({"id": []})[0] == 404


def test_image_vide(tmp_path):
    import hashlib
    src = tmp_path / "vide"
    src.touch()
    assert ultra_turbo.compress(str(src), str(tmp_path / "vide.gz")) == hashlib.sha256(b"").hexdigest()


def test_veracrypt_windows_confie_la_saisie_a_veracrypt(monkeypatch, tmp_path):
    from mosaik_outils import deverrouillage
    exe = tmp_path / "VeraCrypt.exe"
    exe.touch()
    monkeypatch.setattr(deverrouillage, "WINDOWS", True)
    monkeypatch.setattr(deverrouillage, "VC_WIN", str(exe))
    commandes = []
    monkeypatch.setattr(deverrouillage, "_run", lambda cmd, **kw: commandes.append(cmd) or (0, "", ""))
    assert deverrouillage.veracrypt("volume.hc", "secret-de-test")["ok"]
    assert commandes and "/p" not in commandes[0] and "secret-de-test" not in commandes[0]


def test_fichier_local_deja_present(tmp_path):
    from mosaik_outils import telephones
    class Telephone:
        nom = "Mobile"

        def lister(self):
            return [(("photo.jpg",), 5, False)]

    dossier = tmp_path / "Mobile"
    dossier.mkdir()
    fichier = dossier / "photo.jpg"
    fichier.write_bytes(b"local")
    resultat = telephones.copier(Telephone(), str(tmp_path), {}, threading.Event())
    assert resultat["erreurs"] == 1
    assert fichier.read_bytes() == b"local"


def test_archive_et_index_de_copies_differentes(tmp_path):
    from turbo.imager import GzImage
    src = tmp_path / "source"
    dest = str(tmp_path / "archive.gz")
    src.write_bytes(b"a" * 100)
    ultra_turbo.compress(str(src), dest)
    index = tmp_path / "archive.gz.idx"
    ancien = index.read_bytes()
    src.write_bytes(b"b" * 100)
    ultra_turbo.compress(str(src), dest)
    index.write_bytes(ancien)
    image = GzImage(dest)
    try:
        with pytest.raises(OSError):
            image.read(0, 100)
    finally:
        image.close()


def test_validation_zip_respecte_le_budget_cumulatif(tmp_path):
    import zipfile

    cible = tmp_path / "archive.zip"
    with zipfile.ZipFile(cible, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("a", b"x" * 100)
        archive.writestr("b", b"x" * 100)
    assert reparation._zip_sain(cible, 200)
    with pytest.raises(reparation.Echec, match="volumineuse"):
        reparation._zip_sain(cible, 199)
