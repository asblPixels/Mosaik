import hashlib
import time
import types

import pytest

from mosaik_outils import disques as d, plugin


class FauxLecteur:
    """Même interface que turbo.imager.RescueReader : copie octet à octet, sans erreur."""
    def __init__(self, source, out_image=None, map_path=None, retries=1, stop=None, **k):
        self.source, self.out_image, self.stop, self.progress, self.out_fd = source, out_image, stop, None, None

    def run(self):
        self._open_out()
        with open(self.source, "rb") as f:
            data = f.read()
        import os
        os.lseek(self.out_fd, 0, os.SEEK_SET)            # os.pwrite n'existe pas sous Windows
        os.write(self.out_fd, data)
        os.close(self.out_fd)
        return {"interrompu": False, "hs": 0}


@pytest.fixture
def faux(monkeypatch, tmp_path):
    src, dst, petit = tmp_path / "sda", tmp_path / "sdb", tmp_path / "sdc"
    monkeypatch.setattr(d, "_verrouiller", lambda dst: (lambda: None))   # faux disques : rien à verrouiller sous Windows
    src.write_bytes(b"MOSAIK" * 1000)
    dst.write_bytes(bytes(8000))
    petit.write_bytes(bytes(10))
    disks = [{"path": str(src), "size": 6000, "model": "SRC"},
             {"path": str(dst), "size": 8000, "model": "WD Blue"},
             {"path": str(petit), "size": 10, "model": "Petit"},
             {"path": "/dev/sys", "size": 9000, "model": "Systeme"}]
    san = types.SimpleNamespace(
        candidates=lambda: disks,
        safety_problems=lambda dev, prot=(), deep=False: ["disque système (contient /)"] if dev == "/dev/sys" else [])
    monkeypatch.setattr(d, "_basic", lambda: (san, FauxLecteur))
    monkeypatch.setattr(d, "_job", lambda: None)
    monkeypatch.setattr(d.stockage, "_data_dir", lambda: str(tmp_path / "data"))
    monkeypatch.setattr(d, "WINDOWS", False)
    return str(src), str(dst), str(petit)


def _attendre():
    for _ in range(200):
        if not d._ETAT["actif"]:
            return d.etat()
        time.sleep(0.02)
    raise AssertionError("tâche bloquée")


def test_destinations_refusees(faux):
    src, dst, petit = faux
    for s, t, mot in ((src, src, "même disque"), (src, petit, "plus petite"), (src, "/dev/sys", "système"),
                      (src, "/dev/inconnu", "Lister"), ("", dst, "Lister")):
        r = d.action("cloner", {"source": s, "destination": t, "confirmation": "CLONER VERS x"})
        assert not r["ok"] and any(mot in l for l in r["lignes"]), (t, r)
    r = d.action("cloner", {"source": src, "destination": dst, "confirmation": "oui"})
    assert not r["ok"] and "CLONER VERS WD Blue" in r["message"]
    assert open(dst, "rb").read() == bytes(8000)           # rien n'a été écrit


def test_clonage(faux):
    src, dst, _ = faux
    r = d.action("cloner", {"source": src, "destination": dst, "confirmation": "CLONER VERS WD Blue"})
    assert r["ok"], r
    e = _attendre()
    assert e["ok"], e
    assert open(dst, "rb").read()[:6000] == open(src, "rb").read()


def test_decouper_recoller(tmp_path):
    img = tmp_path / "disque.img"
    data = bytes(range(256)) * 41
    img.write_bytes(data)
    nb, sha = d.decouper_fichier(str(img), 1000)
    assert nb == 11 and sha == hashlib.sha256(data).hexdigest()
    assert (tmp_path / "disque.img.011").stat().st_size == len(data) - 10000
    assert (tmp_path / "disque.img.sha256").read_text().split() == [sha, "disque.img"]
    out = tmp_path / "out"
    out.mkdir()
    cible, ok = d.recoller_fichier(str(tmp_path / "disque.img.001"), str(out))
    assert ok and open(cible, "rb").read() == data
    with pytest.raises(ValueError):                         # jamais d'écrasement
        d.decouper_fichier(str(img), 1000)
    (tmp_path / "disque.img.003").write_bytes(b"x" * 1000)  # morceau altéré
    (out / "disque.img").unlink()
    assert not d.recoller_fichier(str(tmp_path / "disque.img.001"), str(out))[1]


def test_decouper_action(tmp_path):
    img = tmp_path / "a.img"
    img.write_bytes(b"abc")
    assert not d.action("decouper", {"fichier": str(img), "taille": "zéro"})["ok"]
    assert not d.action("decouper", {"fichier": str(tmp_path / "absent")})["ok"]
    assert d.action("decouper", {"fichier": str(img), "taille": "4"})["ok"]
    assert _attendre()["ok"] and (tmp_path / "a.img.001").read_bytes() == b"abc"


def test_formater_sans_confirmation(monkeypatch):
    appels = []
    monkeypatch.setattr(d, "_run", lambda *a, **k: appels.append(a) or (0, "", ""))
    monkeypatch.setattr(d, "_basic", lambda: (types.SimpleNamespace(safety_problems=lambda *a, **k: []), None))
    monkeypatch.setattr(d, "_protected", lambda: [])
    monkeypatch.setattr(d.os.path, "exists", lambda p: True)
    vol = "E:" if d.WINDOWS else "/dev/sdb1"
    assert not d.formater(vol, "ntfs", "DATA", "")["ok"]
    assert not d.formater(vol, "ntfs", "DATA", "FORMATER autre")["ok"]
    assert not d.formater(vol, "ext4", "DATA", "FORMATER " + vol)["ok"]
    assert not d.formater(vol, "fat32", "NOM_BIEN_TROP_LONG", "FORMATER " + vol)["ok"]
    assert not d.formater(vol, "ntfs", "a;rm -rf /", "FORMATER " + vol)["ok"]
    assert not d.formater("/dev/sdb1; rm" if not d.WINDOWS else "E:; x", "ntfs", "", "x")["ok"]
    assert appels == []
    assert d.formater(vol, "fat32", "CLE", "FORMATER " + vol)["ok"]
    if not d.WINDOWS:
        assert appels[-1][0] == ["mkfs.vfat", "-F", "32", "-n", "CLE", "/dev/sdb1"]


def test_formater_volume_systeme(monkeypatch):
    if d.WINDOWS:
        pytest.skip("garde-fou Windows dans le script PowerShell")
    appels = []
    monkeypatch.setattr(d, "_run", lambda *a, **k: appels.append(a) or (0, "", ""))
    san = types.SimpleNamespace(safety_problems=lambda *a, **k: ["/dev/sda2 est monté sur /",
                                                                  "c'est une partition : seul un disque entier peut être effacé"])
    monkeypatch.setattr(d, "_basic", lambda: (san, None))
    monkeypatch.setattr(d, "_protected", lambda: [])
    monkeypatch.setattr(d.os.path, "exists", lambda p: True)
    r = d.formater("/dev/sda2", "ntfs", "", "FORMATER /dev/sda2")
    assert not r["ok"] and r["lignes"] == ["/dev/sda2 est monté sur /"] and appels == []


def test_enregistre(monkeypatch):
    for fid in ("clonage", "partitions"):
        code, e = plugin._ecran({"id": fid})
        assert code == 200 and {a["id"] for a in e["actions"]} >= {"lister", "cloner", "decouper", "recoller", "formater"}
    assert plugin._action({"id": "clonage", "action": "inconnue"})[1]["ok"] is False


def test_clonage_refuse_si_destination_change(faux, monkeypatch):
    src, dst, _ = faux
    planifier = d._lancer
    sanitize, _ = d._basic()

    def remplacer_destination(*args):
        next(disque for disque in sanitize.candidates() if disque["path"] == dst)["serial"] = "autre"
        return planifier(*args)

    monkeypatch.setattr(d, "_lancer", remplacer_destination)
    assert d.cloner(src, dst, "CLONER VERS WD Blue")["ok"]
    resultat = _attendre()
    assert not resultat["ok"] and "a changé" in resultat["message"]
    with open(dst, "rb") as f:
        assert f.read() == bytes(8000)


def test_refus_si_topologie_indisponible(monkeypatch):
    from turbo import sanitize

    monkeypatch.setattr(sanitize, "_on_windows", lambda: False)
    monkeypatch.setattr(sanitize, "_is_root", lambda: True)
    monkeypatch.setattr(sanitize.os.path, "exists", lambda p: not p.endswith("/partition"))
    monkeypatch.setattr(sanitize, "_lsblk_tree", lambda p: None)
    assert sanitize.safety_problems("/dev/sdb") == ["impossible de vérifier la topologie du périphérique"]


def test_carte_de_clonage_liee_aux_disques(faux, monkeypatch):
    src, dst, _ = faux
    sanitize, _ = d._basic()
    cartes = []

    class Lecteur(FauxLecteur):
        def __init__(self, *args, map_path=None, **kwargs):
            cartes.append(map_path)
            super().__init__(*args, map_path=map_path, **kwargs)

    monkeypatch.setattr(d, "_basic", lambda: (sanitize, Lecteur))

    def cloner():
        assert d.cloner(src, dst, "CLONER VERS WD Blue")["ok"]
        assert _attendre()["ok"]

    cloner()
    assert cartes[-1] is None
    disques = {disque["path"]: disque for disque in sanitize.candidates()}
    disques[src]["serial"] = "source"
    disques[dst]["serial"] = "destination"
    cloner()
    premiere = cartes[-1]
    assert premiere and "clonage-v2-" in premiere
    cloner()
    assert cartes[-1] == premiere
    disques[dst]["serial"] = "destination-remplacee"
    cloner()
    assert cartes[-1] != premiere


def test_recollage_nettoie_si_un_morceau_est_tronque(tmp_path, monkeypatch):
    image = tmp_path / "source.img"
    image.write_bytes(b"abcdef")
    d.decouper_fichier(str(image), 3)
    dossier = tmp_path / "sortie"
    dossier.mkdir()
    avancer = d._avance

    def tronquer(fait, total=None):
        if fait == 0:
            (tmp_path / "source.img.002").write_bytes(b"d")
        avancer(fait, total)

    monkeypatch.setattr(d, "_avance", tronquer)
    with pytest.raises(OSError, match="plus court"):
        d.recoller_fichier(str(image), str(dossier))
    assert not list(dossier.iterdir())
    cible = dossier / image.name
    cible.write_bytes(b"existant")
    with pytest.raises(FileExistsError):
        d.recoller_fichier(str(image), str(dossier))
    assert cible.read_bytes() == b"existant"


def test_recollage_refuse_une_empreinte_invalide(tmp_path):
    base = tmp_path / "source.img"
    (tmp_path / "source.img.sha256").write_text("")
    with pytest.raises(ValueError, match="SHA-256"):
        d.recoller_fichier(str(base))
    assert not base.exists()
