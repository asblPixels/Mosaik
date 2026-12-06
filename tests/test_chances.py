"""Chances de récupération : verdict (simulations des indices), recueil parallèle borné dans le temps,
lecture seule, et analyse des sorties Windows (fsutil, Get-PhysicalDisk) sans Windows."""
import os
import time

import pytest

from mosaik_app import chances
from mosaik_app.chances import diagnostiquer, evaluer

BON = {"verdict": "bon"}
NTFS = {"cle": "ntfs", "lecture_noms": True}
OK = {"debut_ok": True, "illisibles": 0, "lent": False}
SSD_TRIM = {"ssd": True, "trim": True, "usb": False}
HDD = {"ssd": False, "trim": False, "usb": False}


def test_fichiers_supprimes_sur_disque_dur_sain():
    r = evaluer("supprimes", BON, HDD, NTFS, OK)
    assert (r["niveau"], r["raison"], r["conseil"], r["image"], r["inverse"]) == \
        ("bonnes", "supprimes", "direct", False, False)


@pytest.mark.parametrize("cas", ["supprimes", "formate"])
def test_ssd_avec_trim_actif_chances_faibles_dit_honnetement(cas):
    r = evaluer(cas, BON, SSD_TRIM, NTFS, OK)
    assert (r["niveau"], r["raison"], r["conseil"]) == ("faibles", "trim", "trim")
    assert ["support", "ssd_trim"] in r["facteurs"]


def test_ssd_derriere_un_adaptateur_usb_trim_non_transmis():
    r = evaluer("supprimes", BON, dict(SSD_TRIM, usb=True), NTFS, OK)
    assert r["niveau"] == "bonnes" and r["raison"] != "trim"


def test_ssd_trim_desactive_ou_inconnu_ne_penalise_pas():
    assert evaluer("supprimes", BON, {"ssd": True, "trim": False}, NTFS, OK)["niveau"] == "bonnes"
    assert evaluer("supprimes", BON, {"ssd": True, "trim": None}, NTFS, OK)["niveau"] == "bonnes"


def test_partition_disparue_sur_ssd_trim_moyennes():
    r = evaluer("partition", BON, SSD_TRIM, {"cle": "gpt"}, OK)
    assert (r["niveau"], r["raison"]) == ("moyennes", "trim_partition")


def test_disque_qui_ne_s_ouvre_plus_mais_structure_lisible():
    r = evaluer("illisible", BON, HDD, NTFS, OK)
    assert (r["niveau"], r["raison"]) == ("bonnes", "structure_lisible")
    r = evaluer("illisible", BON, HDD, {"cle": None, "lecture_noms": False}, OK)
    assert (r["niveau"], r["raison"]) == ("moyennes", "illisible")


def test_sante_critique_impose_l_image_et_baisse_le_verdict():
    r = evaluer("supprimes", {"verdict": "critique"}, HDD, NTFS, OK)
    assert (r["niveau"], r["raison"], r["conseil"], r["image"]) == ("moyennes", "sante_critique", "image", True)


def test_sante_a_surveiller_impose_l_image_sans_baisser():
    r = evaluer("carte", {"verdict": "surveiller"}, None, {"cle": "fat32", "lecture_noms": True}, OK)
    assert (r["niveau"], r["raison"], r["image"]) == ("bonnes", "sante_surveiller", True)


def test_debut_illisible_lecture_inversee_et_image():
    r = evaluer("supprimes", BON, HDD, NTFS, {"debut_ok": False, "illisibles": 128, "lent": True})
    assert (r["niveau"], r["raison"], r["image"], r["inverse"]) == ("moyennes", "debut_illisible", True, True)


def test_zones_illisibles_ailleurs_sans_lecture_inversee():
    r = evaluer("formate", BON, HDD, NTFS, {"debut_ok": True, "illisibles": 128, "lent": False})
    assert (r["niveau"], r["raison"], r["image"], r["inverse"]) == ("faibles", "zones_illisibles", True, False)


def test_disque_qui_fait_du_bruit_toujours_image_d_abord():
    r = evaluer("bruit", BON, HDD, NTFS, OK)
    assert (r["niveau"], r["conseil"], r["image"]) == ("moyennes", "image", True)
    r = evaluer("bruit", {"verdict": "critique"}, HDD, NTFS, {"debut_ok": False, "illisibles": 8, "lent": True})
    assert r["niveau"] == "faibles" and r["inverse"]


def test_disque_lent():
    r = evaluer("carte", None, None, {"cle": "exfat", "lecture_noms": True}, dict(OK, lent=True))
    assert (r["raison"], r["conseil"]) == ("lent", "image")


def test_indices_inconnus_verdict_quand_meme():
    for cas in chances.SCENARIOS + ("n_importe_quoi",):
        r = evaluer(cas)
        assert r["niveau"] in chances.NIVEAUX and r["raison"] and r["conseil"] in ("image", "trim", "direct")
        assert all(v == "inconnu" for _, v in r["facteurs"])


def test_toutes_les_raisons_et_conseils_ont_un_texte_dans_l_interface():
    js = open(os.path.join(os.path.dirname(chances.__file__), "..", "ui", "js", "guidage.js"), encoding="utf-8").read()
    raisons = set(c[1] for c in chances.BASE.values()) | {"trim", "trim_partition", "structure_lisible", "fs_absent",
                                                          "debut_illisible", "zones_illisibles", "sante_critique",
                                                          "sante_surveiller", "lent"}
    for r in raisons:
        assert '"js.ch.r.%s"' % r in js, r
    for c in ("image", "trim", "direct"):
        assert '"js.ch.c.%s"' % c in js, c
    for n in chances.NIVEAUX:
        assert '"js.ch.n.%s"' % n in js, n
    for s in chances.SCENARIOS:
        assert '"js.sc.%s.name"' % s in js, s


# ── Recueil des indices ──

DEVS = [{"path": "/dev/sdz", "name": "sdz", "type": "disk", "tran": "sata"},
        {"path": "/dev/sdz1", "name": "sdz1", "type": "part", "parent": "sdz"}]


def test_diagnostic_partition_lit_la_sante_du_disque_parent():
    vus = []

    def sante(d):
        vus.append(("sante", d))
        return {"available": True, "verdict": "critique", "title": "Disque en mauvaise santé"}

    def support(d, dev):
        vus.append(("support", d))
        return HDD

    def sonde(p):
        vus.append(("sonde", p))
        return dict(OK, fs=NTFS)
    r = diagnostiquer("/dev/sdz1", "supprimes", DEVS, sante, support, sonde, delai=2)
    assert sorted(vus) == [("sante", "/dev/sdz"), ("sonde", "/dev/sdz1"), ("support", "/dev/sdz")]
    assert (r["niveau"], r["raison"], r["image"]) == ("moyennes", "sante_critique", True)
    assert r["sante_titre"] == "Disque en mauvaise santé" and not r["image_source"] and r["incomplet"] == []


def test_diagnostic_borne_dans_le_temps_un_indice_lent_est_ignore():
    def sante(d):
        time.sleep(5)
        return {"available": True, "verdict": "critique"}
    t0 = time.time()
    r = diagnostiquer("/dev/sdz", "supprimes", DEVS, sante, lambda d, dev: HDD, lambda p: dict(OK, fs=NTFS), delai=0.5)
    assert time.time() - t0 < 2
    assert r["incomplet"] == ["sante"] and r["niveau"] == "bonnes"


def test_diagnostic_indice_en_erreur_ne_bloque_pas():
    def boom(*a):
        raise RuntimeError("smartctl absent")
    r = diagnostiquer("/dev/sdz", "formate", DEVS, boom, boom, lambda p: dict(OK, fs=None), delai=1)
    assert r["niveau"] in chances.NIVEAUX and r["incomplet"] == []


def test_diagnostic_sur_image_reelle_lecture_seule(tmp_path):
    img = tmp_path / "carte.img"
    data = bytearray(8 << 20)
    data[3:11] = b"EXFAT   "
    img.write_bytes(bytes(data))
    avant = (img.stat().st_mtime, img.read_bytes())
    os.chmod(str(img), 0o444)
    r = diagnostiquer(str(img), "carte", [], delai=5)
    assert r["image_source"] and r["incomplet"] == []
    assert r["niveau"] in chances.NIVEAUX
    assert ["lecture", "ok"] in r["facteurs"]
    r = diagnostiquer(str(img), "bruit", [], delai=5)       # déjà une copie : pas d'« image d'abord »
    assert (r["image"], r["inverse"], r["conseil"]) == (False, False, "direct")
    assert (img.stat().st_mtime, img.read_bytes()) == avant


def test_sonde_lecture_detecte_un_debut_illisible():
    class Fausse:
        def __init__(self, p):
            self.size, self.bad_sectors = 64 << 20, 0

        def read(self, off, n):
            if off == 0:
                self.bad_sectors += 128
            return bytes(n)

        def close(self):
            pass
    r = chances.sonde_lecture("x", source_cls=Fausse)
    assert r["debut_ok"] is False and r["illisibles"] == 128


# ── Windows : sorties simulées ──

def test_trim_windows():
    assert chances.trim_windows("NTFS DisableDeleteNotify = 0  (Allowed)\nReFS DisableDeleteNotify = 0") is True
    assert chances.trim_windows("NTFS DisableDeleteNotify = 1  (Disabled)") is False
    assert chances.trim_windows("Accès refusé") is None


def test_media_windows():
    assert chances.media_windows('{"MediaType":"SSD","BusType":"NVMe"}') == (True, False)
    assert chances.media_windows('{"MediaType":4,"BusType":11}') == (True, False)
    assert chances.media_windows('[{"MediaType":"HDD","BusType":"USB"}]') == (False, True)
    assert chances.media_windows('{"MediaType":"Unspecified","BusType":"SD"}') == (None, True)
    assert chances.media_windows("") == (None, False)


def test_support_windows_simule(monkeypatch):
    appels = []

    def faux_run(args, timeout):
        appels.append(args)
        assert isinstance(args, list)                               # jamais de shell
        return '{"MediaType":"SSD","BusType":"SATA"}' if args[0] == "powershell" else "NTFS DisableDeleteNotify = 0"
    monkeypatch.setattr(chances, "WINDOWS", True)
    monkeypatch.setattr(chances, "_run", faux_run)
    assert chances.support_de("\\\\.\\PhysicalDrive1", {"tran": "sata"}) == {"ssd": True, "trim": True, "usb": False}
    assert appels[1] == ["fsutil", "behavior", "query", "DisableDeleteNotify"]


def test_support_linux_sysfs(tmp_path):
    q = tmp_path / "sdq" / "queue"
    q.mkdir(parents=True)
    (q / "rotational").write_text("0\n")
    (q / "discard_max_bytes").write_text("2147450880\n")
    assert chances.support_linux("sdq", str(tmp_path)) == {"ssd": True, "trim": True, "usb": False}
    (q / "rotational").write_text("1\n")
    (q / "discard_max_bytes").write_text("0\n")
    assert chances.support_linux("sdq", str(tmp_path)) == {"ssd": False, "trim": False, "usb": False}
    assert chances.support_linux("absent", str(tmp_path)) == {"ssd": None, "trim": None, "usb": False}


@pytest.mark.skipif(os.name != "nt", reason="Windows uniquement")
def test_support_windows_reel():
    s = chances.support_de("\\\\.\\PhysicalDrive0")
    assert set(s) == {"ssd", "trim", "usb"}
