import io
import os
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


# ── TestDisk/PhotoRec, Windows File Recovery, Recuva ──
def _windows(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "WINDOWS", True)
    monkeypatch.setattr(g, "_est_admin", lambda: True)
    monkeypatch.setattr(g, "_proteger", lambda d: None)
    monkeypatch.setattr(g, "racine_outils", lambda: str(tmp_path / "outils"))
    monkeypatch.setattr(g, "_dossier_systeme", lambda: r"C:\Windows\System32")


def test_testdisk_epingle_et_liste_blanche():
    w = g.CATALOGUE["testdisk"]["win"]
    assert w["sha256"] and len(w["sha256"]) == 64 and int(w["sha256"], 16) >= 0
    assert g._hote_autorise(w["url"], w["domaines"]) and w["url"].endswith("7.2.win64.zip")
    assert not g._hote_autorise("https://cgsecurity.org.evil.example/t.zip", w["domaines"])
    for o in g.LANCEURS.values():
        assert o["plus"] and (o.get("installer") in g.CATALOGUE or o["page"].startswith(("https://", "ms-windows-store://")))


def test_installer_photorec_verifie_l_empreinte(monkeypatch, tmp_path):
    import hashlib
    _windows(monkeypatch, tmp_path)
    arc = io.BytesIO()
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("testdisk-7.2/photorec_win.exe", "MZ")
    data = arc.getvalue()
    monkeypatch.setattr(g, "urlopen", lambda url, dom: _Rep(data, url))
    monkeypatch.setattr(g, "_run", lambda *a, **k: pytest.fail("un zip ne s'exécute pas"))
    r = g.action("installer", {"outil": "photorec"})            # livré avec TestDisk
    assert not r["ok"] and any("Empreinte" in l for l in r["lignes"])
    assert not (tmp_path / "outils" / "testdisk").exists()
    monkeypatch.setitem(g.CATALOGUE["testdisk"], "win", dict(g.CATALOGUE["testdisk"]["win"],
                                                              sha256=hashlib.sha256(data).hexdigest()))
    r = g.action("installer", {"outil": "photorec"})
    assert r["ok"], r
    assert (tmp_path / "outils" / "testdisk" / "testdisk-7.2" / "photorec_win.exe").exists()


def test_lancer_chaque_outil_dans_sa_fenetre(monkeypatch, tmp_path):
    _windows(monkeypatch, tmp_path)
    lances = []
    monkeypatch.setattr(g.subprocess, "Popen", lambda cmd, **k: lances.append((cmd, k)))
    monkeypatch.setattr(g, "_ouvrir_page", lambda u: pytest.fail("outil présent : pas de page"))
    monkeypatch.setattr(g, "_chercher", lambda exes: r"C:\ProgramData\Mosaik\outils\x\%s.exe" % exes[0])
    for cle in ("testdisk", "photorec", "winfr", "recuva"):
        r = g.action("lancer", {"outil": cle})
        assert r["ok"] and g.LANCEURS[cle]["plus"] in r["lignes"]
    (td, ktd), (_pr, _), (wf, kwf), (rv, krv) = lances
    assert td[0].endswith("testdisk_win.exe") and ktd["creationflags"] & 0x10        # CREATE_NEW_CONSOLE
    assert wf[1:] == ["/k", "winfr.exe", "/?"] and wf[0].lower().endswith("cmd.exe") and kwf["creationflags"] & 0x10
    assert rv[0].endswith("recuva64.exe") and not krv["creationflags"]
    assert all("shell" not in k for _c, k in lances)
    assert not g.action("lancer", {"outil": "calc & del"})["ok"]


def test_outil_absent_page_officielle(monkeypatch, tmp_path):
    _windows(monkeypatch, tmp_path)
    pages = []
    monkeypatch.setattr(g, "_chercher", lambda exes: None)
    monkeypatch.setattr(g, "_ouvrir_page", pages.append)
    monkeypatch.setattr(g.subprocess, "Popen", lambda *a, **k: pytest.fail("rien à lancer"))
    assert g.action("lancer", {"outil": "winfr"})["ok"]
    assert g.action("lancer", {"outil": "recuva"})["ok"]
    assert pages == ["ms-windows-store://pdp/?ProductId=9N26S50LN705", "https://www.ccleaner.com/recuva"]
    r = g.action("lancer", {"outil": "photorec"})
    assert not r["ok"] and "Installer" in r["message"] and len(pages) == 2      # jamais de redistribution
    r = g.action("recuperation", {})
    assert r["ok"] and len(r["lignes"]) == len(g.LANCEURS) and all("absent" in l for l in r["lignes"])


def test_lancer_linux(monkeypatch):
    monkeypatch.setattr(g, "WINDOWS", False)
    monkeypatch.setattr(g.subprocess, "Popen", lambda *a, **k: pytest.fail("rien n'est lancé"))
    assert g.action("lancer", {"outil": "photorec"})["lignes"][0] == "sudo photorec"
    assert not g.action("lancer", {"outil": "winfr"})["ok"]


@pytest.mark.skipif(os.name != "nt", reason="Windows uniquement")
def test_detection_reelle_windows():
    r = g.recuperation()
    assert r["ok"] and len(r["lignes"]) == len(g.LANCEURS)
