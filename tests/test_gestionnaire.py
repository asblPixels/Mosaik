import io
import urllib.request
import zipfile

import pytest

from mosaik_outils import gestionnaire as g, plugin

GH = g.GITHUB


class _Rep(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.url = url

    def geturl(self):
        return self.url


def _interdire_reseau(monkeypatch):
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", lambda *a, **k: pytest.fail("réseau"))


def test_url_hors_liste_blanche(monkeypatch, tmp_path):
    _interdire_reseau(monkeypatch)
    for url in ("https://evil.example/x.zip", "http://github.com/x.zip", "https://github.com.evil.example/x.zip"):
        with pytest.raises(ValueError):
            g.telecharger(url, GH, str(tmp_path / "f"))


def test_redirection_hors_liste_blanche(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "urlopen", lambda url, dom: _Rep(b"x", "https://evil.example/x.zip"))
    with pytest.raises(ValueError):
        g.telecharger("https://github.com/a/x.zip", GH, str(tmp_path / "f"))
    h = type("_R", (g._Redirection,), {"domaines": GH})()
    with pytest.raises(Exception):
        h.redirect_request(None, None, 302, "", {}, "https://evil.example/x")


def test_empreinte_fausse(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "WINDOWS", True)
    monkeypatch.setattr(g, "_est_admin", lambda: True)
    monkeypatch.setattr(g, "_proteger", lambda d: None)
    monkeypatch.setattr(g, "racine_outils", lambda: str(tmp_path / "outils"))
    monkeypatch.setattr(g, "urlopen", lambda url, dom: _Rep(b"contenu pirate", url))
    lance = []
    monkeypatch.setattr(g, "_run", lambda *a, **k: lance.append(a) or (0, "Valid|CN=IDRIX", ""))
    monkeypatch.setitem(g.CATALOGUE["veracrypt"], "win", dict(g.CATALOGUE["veracrypt"]["win"], sha256="0" * 64))
    r = g.action("installer", {"outil": "veracrypt"})
    assert not r["ok"] and any("Empreinte" in l for l in r["lignes"])
    assert not lance                                    # rien n'a été exécuté
    assert not (tmp_path / "outils" / "_telechargements" / "veracrypt.msi").exists()


def test_signature_refusee(monkeypatch):
    monkeypatch.setattr(g, "_ps", lambda s, env: (0, "Valid|CN=Autre Editeur, O=Autre", ""))
    assert not g.verifier_signature("f.msi", "IDRIX")[0]
    monkeypatch.setattr(g, "_ps", lambda s, env: (0, "HashMismatch|CN=IDRIX", ""))
    assert not g.verifier_signature("f.msi", "IDRIX")[0]
    monkeypatch.setattr(g, "_ps", lambda s, env: (0, "Valid|CN=IDRIX, O=IDRIX, C=FR", ""))
    assert g.verifier_signature("f.msi", "IDRIX")[0]


def test_zip_slip(tmp_path):
    for nom in ("../evil.txt", "a/../../evil.txt", "/abs.txt", "C:/win.txt", "a\\..\\..\\evil.txt"):
        arc = tmp_path / "a.zip"
        with zipfile.ZipFile(arc, "w") as z:
            z.writestr("ok.txt", "ok")
            z.writestr(nom, "x")
        dest = tmp_path / "dest"
        dest.mkdir(exist_ok=True)
        with pytest.raises(ValueError):
            g.extraire_zip(str(arc), str(dest))
        assert not (tmp_path / "evil.txt").exists() and not list(dest.iterdir())
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("bin/fls.exe", "x")
    g.extraire_zip(str(arc), str(dest))
    assert (dest / "bin" / "fls.exe").exists()


def test_lister_sans_outil(monkeypatch):
    monkeypatch.setattr(g.shutil, "which", lambda e: None)
    monkeypatch.setattr(g, "WINDOWS", False)
    monkeypatch.setattr(g, "_run", lambda *a, **k: pytest.fail("aucune commande attendue"))
    r = g.action("lister", {})
    assert r["ok"] and r["message"].startswith("0 outil") and len(r["lignes"]) == len(g.CATALOGUE)
    assert all("absent" in l for l in r["lignes"])


def test_linux_affiche_commande(monkeypatch):
    monkeypatch.setattr(g, "WINDOWS", False)
    monkeypatch.setattr(g, "_run", lambda *a, **k: pytest.fail("rien ne doit être exécuté"))
    r = g.action("installer", {"outil": "ddrescue"})
    assert r["ok"] and "sudo apt install gddrescue" in r["lignes"][0]
    assert not g.action("installer", {"outil": "rm -rf /"})["ok"]
    assert not g.action("inconnue", {})["ok"]


def test_catalogue_https():
    assert "outils" in plugin.OUTILS
    for o in g.CATALOGUE.values():
        if o["win"]:
            assert g._hote_autorise(o["win"]["url"], o["win"]["domaines"])
            assert o["win"]["sha256"] is None or len(o["win"]["sha256"]) == 64
