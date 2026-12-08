"""Copie depuis un téléphone : logique testée avec de faux appareils (aucun matériel)."""
import json
import os
import threading

import pytest

from mosaik_outils import features, plugin, telephones as t


class Faux:
    """Faux appareil : dict {tuple(chemin): octets}. Compte les lectures, n'écrit jamais sur lui-même."""
    nom = "Pixel 7"

    def __init__(self, fichiers, taille_fausse=None):
        self.f, self.lectures, self.fausse = fichiers, [], taille_fausse or {}

    def lister(self):
        vus = set()
        for c in self.f:
            for i in range(1, len(c)):
                if c[:i] not in vus:
                    vus.add(c[:i])
                    yield c[:i], None, True
        for c, d in self.f.items():
            yield c, self.fausse.get(c, len(d)), False

    def lire(self, morceaux, dossier, arret):
        self.lectures.append(morceaux)
        p = os.path.join(dossier, "f")
        with open(p, "wb") as o:
            o.write(self.f[morceaux])
        return p

    def fermer(self):
        pass


def test_nettoyer_nom():
    assert t.nettoyer_nom("..") == "_" and t.nettoyer_nom("") == "_" and t.nettoyer_nom(None) == "_"
    assert t.nettoyer_nom("a/b\\c:d*?.jpg") == "a_b_c_d__.jpg"
    assert t.nettoyer_nom("CON") == "_CON" and t.nettoyer_nom("nul.txt") == "_nul.txt"
    assert t.nettoyer_nom("photo. ") == "photo" and t.nettoyer_nom("x\x00y\n") == "x_y_"
    assert len(t.nettoyer_nom("a" * 500 + ".jpeg")) <= t.MAX_NOM and t.nettoyer_nom("a" * 500 + ".jpeg").endswith(".jpeg")


def test_chemin_sur(tmp_path):
    c = t.chemin_sur(str(tmp_path), ["DCIM", "..", "..", "etc", "passwd"])
    assert c.startswith(os.path.realpath(tmp_path) + os.sep) and ".." not in c
    with pytest.raises(ValueError):
        t.chemin_sur(str(tmp_path), [])
    os.symlink("/tmp", tmp_path / "lien")
    with pytest.raises(ValueError):                      # un lien vers l'extérieur est refusé
        t.chemin_sur(str(tmp_path), ["lien", "x"])


def test_sortie_valide(tmp_path):
    assert t.sortie_valide(str(tmp_path))[1] is None
    assert t.sortie_valide("")[1] and t.sortie_valide("mtp://x/")[1] and t.sortie_valide(str(tmp_path / "absent"))[1]
    assert t.sortie_valide("::{20D04FE0}\\usb")[1]
    tel = tmp_path / "tel"
    (tel / "dossier").mkdir(parents=True)
    r, e = t.sortie_valide(str(tel / "dossier"), interdits=[str(tel)])
    assert r is None and "appareil" in e


def test_parseurs():
    sortie = '﻿{"nom":"Galaxy S21","id":"::{X}\\\\\\\\?\\\\usb#vid_04e8"}\nbruit\n{"nom":"","id":"z"}\n{"nom":"Galaxy S21","id":"::{X}\\\\\\\\?\\\\usb#vid_04e8"}\n{"nom":3}\n{cassé'
    assert t.parser_appareils_windows(sortie) == [{"nom": "Galaxy S21", "id": "::{X}\\\\?\\usb#vid_04e8"}]
    arbre = ('{"c":["Mémoire","DCIM"],"d":true,"t":0}\n{"c":["Mémoire","DCIM","a.jpg"],"d":false,"t":12}\n'
             '{"c":"seul","d":false,"t":-1}\n{"c":[],"d":false}\n{"c":[1],"d":false}\nxx')
    assert t.parser_arbre(arbre) == [(("Mémoire", "DCIM"), 0, True), (("Mémoire", "DCIM", "a.jpg"), 12, False), (("seul",), None, False)]
    assert t.parser_evenement("OK\t3\r\n") == (3, None) and t.parser_evenement("ERR\t4\tboum") == (4, "boum")
    assert t.parser_evenement("ERR\tx") is None and t.parser_evenement("bonjour") is None
    assert t.parser_gio("Mount(0): Pixel -> mtp://Google_Pixel_7_ABC/\n  activation_root=mtp://Google_Pixel_7_ABC/\n  activation_root=mtp://Google_Pixel_7_ABC/") == ["mtp://Google_Pixel_7_ABC/"]
    assert t.parser_jmtpfs("Available devices (busLocation, devNum, productId, vendorId, product, vendor):\n1, 12, 0x6860, 0x04e8, Galaxy, Samsung\n") \
        == [{"bus": 1, "dev": 12, "nom": "Samsung Galaxy"}]
    assert t.parser_idevice("00008030-001A2B3C4D5E802E\nERROR: no device\n") == ["00008030-001A2B3C4D5E802E"]


def test_conseil_linux():
    assert "gvfs-mtp" in t.conseil_linux([]) and "ifuse" in t.conseil_linux(["gio"])
    assert t.conseil_linux(["gio", "ifuse", "idevicepair"]) == ""


def test_copie_et_reprise(tmp_path):
    dev = Faux({("Mémoire", "DCIM", "Camera", "a.jpg"): b"AAA", ("Mémoire", "WhatsApp", "b.opus"): b"B" * 5000,
                ("Mémoire", "..", "evil"): b"x"})
    out = tmp_path / "sortie"
    out.mkdir()
    etat = {"actif": False, "fait": 0, "total": 0, "octets": 0, "fichier": "", "message": ""}
    r = t.copier(dev, str(out), etat, threading.Event())
    assert (r["copies"], r["deja"], r["erreurs"]) == (3, 0, 0) and etat["fait"] == 3 and not etat["actif"]
    base = out / "Pixel 7"
    assert (base / "Mémoire" / "DCIM" / "Camera" / "a.jpg").read_bytes() == b"AAA"
    assert (base / "Mémoire" / "_" / "evil").exists() and not (out / "evil").exists()
    assert not (base / t.TEMP).exists()
    man = json.loads((base / t.MANIFESTE).read_text())
    import hashlib
    assert man["Mémoire/DCIM/Camera/a.jpg"]["sha256"] == hashlib.sha256(b"AAA").hexdigest()
    assert "copie" in (base / t.RAPPORT).read_text(encoding="utf-8")
    # reprise : rien n'est relu
    dev.lectures.clear()
    r = t.copier(dev, str(out), dict(etat), threading.Event())
    assert (r["copies"], r["deja"]) == (0, 3) and dev.lectures == []
    # fichier local corrompu : recopié ; fichier manquant : recopié
    (base / "Mémoire" / "DCIM" / "Camera" / "a.jpg").write_bytes(b"ZZZ")
    (base / "Mémoire" / "WhatsApp" / "b.opus").unlink()
    r = t.copier(dev, str(out), dict(etat), threading.Event())
    assert (r["copies"], r["deja"]) == (2, 1)
    assert (base / "Mémoire" / "DCIM" / "Camera" / "a.jpg").read_bytes() == b"AAA"


def test_taille_incorrecte_et_arret(tmp_path):
    dev = Faux({("a",): b"123", ("b",): b"45"}, taille_fausse={("a",): 99})
    etat = {"actif": False, "fait": 0, "total": 0, "octets": 0, "fichier": "", "message": ""}
    r = t.copier(dev, str(tmp_path), etat, threading.Event())
    assert (r["copies"], r["erreurs"]) == (1, 1)
    assert not (tmp_path / "Pixel 7" / "a").exists()
    assert "erreur" in (tmp_path / "Pixel 7" / t.RAPPORT).read_text(encoding="utf-8")
    stop = threading.Event()
    stop.set()
    assert t.copier(dev, str(tmp_path), dict(etat), stop)["arret"] is True


def test_appareil_dossier_lecture_seule(tmp_path):
    src = tmp_path / "tel"
    (src / "DCIM").mkdir(parents=True)
    (src / "DCIM" / "x.jpg").write_bytes(b"abc")
    os.symlink("/etc/hostname", src / "DCIM" / "lien")
    d = t.AppareilDossier(str(src), "Faux")
    e = list(d.lister())
    assert (("DCIM",), None, True) in e and (("DCIM", "x.jpg"), 3, False) in e
    (tmp_path / "o").mkdir()
    t.copier(d, str(tmp_path / "o"), {"fait": 0, "total": 0, "octets": 0, "fichier": "", "message": "", "actif": False}, threading.Event())
    assert sorted(os.listdir(src / "DCIM")) == ["lien", "x.jpg"] and (src / "DCIM" / "x.jpg").read_bytes() == b"abc"
    with pytest.raises(OSError):
        d.lire(("..", "..", "etc", "hostname"), str(tmp_path), threading.Event())


def test_appareil_windows_protocole(tmp_path):
    class Pipe:
        def __init__(self):
            self.ecrit, self.reponses = [], []

        def write(self, b):
            self.ecrit.append(b)
            n = len(self.ecrit)
            d = os.path.join(os.environ["STAGE"], str(n))
            os.makedirs(d)
            open(os.path.join(d, "IMG 1.jpg"), "wb").write(b"JPEG")
            self.reponses.append(("OK\t%d\r\n" % n).encode())

        def flush(self):
            pass

        def close(self):
            pass

    class Proc:
        def __init__(self, *a, **k):
            os.environ["STAGE"] = k["env"]["MOSAIK_STAGE"]
            self.stdin = Pipe()
            self.stdout = self
            self.args = a[0]
            Proc.vu = k

        def readline(self):
            return self.stdin.reponses.pop(0) if self.stdin.reponses else b""

        def wait(self, timeout=None):
            pass

    a = t.AppareilWindows("ID", "Tel", popen=Proc)
    tmp = tmp_path / "w"
    tmp.mkdir()
    p = a.lire(("Mémoire", "DCIM", "IMG 1.jpg"), str(tmp), threading.Event())
    assert open(p, "rb").read() == b"JPEG"
    assert json.loads(a._proc.stdin.ecrit[0]) == ["Mémoire", "DCIM", "IMG 1.jpg"]
    assert Proc.vu["env"]["MOSAIK_ID"] == "ID" and "creationflags" in Proc.vu
    a.fermer()
    assert a._proc is None


def test_appareil_windows_liste_et_erreur():
    class R:
        def __init__(self, code, out):
            self.returncode, self.stdout = code, out
    a = t.AppareilWindows("ID", "Tel", lancer=lambda *x, **k: R(0, '{"c":["M","a.jpg"],"d":false,"t":4}\n'.encode()))
    assert list(a.lister()) == [(("M", "a.jpg"), 4, False)]
    b = t.AppareilWindows("ID", "Tel", lancer=lambda *x, **k: R(1, b""))
    with pytest.raises(OSError):
        b.lister()
    assert t.lister_appareils_windows(lambda *x, **k: R(0, '{"nom":"S21","id":"i"}'.encode())) == [{"nom": "S21", "id": "i"}]


def test_ecran_et_action(monkeypatch, tmp_path):
    assert "telephones" in features.PRETS
    code, e = plugin._ecran({"id": "telephones"})
    assert code == 200 and "supprimés" in e["aide"] and {a["id"] for a in e["actions"]} == {"lister", "copier", "etat", "arreter"}
    assert t.action("inconnue", {})["ok"] is False
    monkeypatch.setattr(t, "_detecter", lambda: ([], "Installez gvfs-mtp."))
    r = t.action("lister", {})
    assert not r["ok"] and "gvfs" in r["message"]
    assert not t.action("copier", {"dossier": str(tmp_path)})["ok"]
    monkeypatch.setattr(t, "_detecter", lambda: ([{"nom": "Pixel", "type": "dossier", "chemin": str(tmp_path)}] * 2, ""))
    assert "numéro" in t.action("copier", {"dossier": str(tmp_path)})["message"]
    assert t.action("lister", {})["lignes"][0].startswith("1. ")
    assert not t.action("copier", {"appareil": "1", "dossier": "mtp://x"})["ok"]
    assert t.action("etat", {})["ok"] and t.action("arreter", {})["ok"]
    t._ARRET.clear()


@pytest.mark.parametrize("ancien", [True, False])
def test_collision_entre_deux_sauvegardes(tmp_path, ancien):
    t.copier(Faux({("a?.jpg",): b"123"}), str(tmp_path), {}, threading.Event())
    base = tmp_path / "Pixel 7"
    registre = base / t.MANIFESTE
    if ancien:
        manifeste = json.loads(registre.read_text())
        del manifeste["a_.jpg"]["origine"]
        registre.write_text(json.dumps(manifeste))
    r = t.copier(Faux({("a*.jpg",): b"456"}), str(tmp_path), {}, threading.Event())
    assert (r["erreurs"], r["deja"]) == (1, 0)
    assert (base / "a_.jpg").read_bytes() == b"123"
    if ancien:
        r = t.copier(Faux({("a?.jpg",): b"123"}), str(tmp_path), {}, threading.Event())
        assert not r["erreurs"]
        assert json.loads(registre.read_text())["a_.jpg"]["origine"] == ["a?.jpg"]
