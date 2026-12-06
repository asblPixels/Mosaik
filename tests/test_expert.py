"""Mode avancé : sessions .mosaik (écriture, relecture, refus d'une session falsifiée ou d'une source changée),
analyse limitée à une zone, propriétés du disque et des volumes, dates de création / accès des fichiers."""
import gzip
import json
import os
import struct

import pytest

import synth
from mosaik_app import session
from mosaik_app.api import expert
from mosaik_app.config import MAP_CELLS
from mosaik_app.job import Job
from mosaik_app.recuperation import run_scan, zone_analyse
from turbo import fs_undelete, proprietes

def _pdf(k):
    return b"%PDF-1.4\n" + bytes((i * k) & 255 for i in range(10000)) + b"\n%%EOF\n"


def _disque(tmp_path, taille=8 << 20, positions=(1 << 20, 5 << 20)):
    d = bytearray(taille)
    for k, p in enumerate(positions):
        d[p:p + 10016] = _pdf(k + 3)
    img = tmp_path / "disque.img"
    img.write_bytes(bytes(d))
    return str(img)


def _analyse(tmp_path, img, **cfg):
    out = tmp_path / "sortie"
    out.mkdir(exist_ok=True)
    job = Job()
    job.running, job.source = True, img
    run_scan(dict({"source": img, "out": str(out), "types": ["pdf"], "tsk": False, "carve": True, "min_size": 0}, **cfg), job)
    assert job.phase == "termine", job.log
    return job


# ── Zone ──

def test_zone_limitee(tmp_path):
    img = _disque(tmp_path)
    tout = _analyse(tmp_path, img)
    assert sorted(f["offset"] for f in tout.files) == [1 << 20, 5 << 20]
    job = _analyse(tmp_path, img, zone_debut=4 << 20, zone_taille=2 << 20)
    assert [f["offset"] for f in job.files] == [5 << 20]
    assert any("Zone analysée" in l for l in job.log)
    job = _analyse(tmp_path, img, zone_debut=0, zone_taille=3 << 20)
    assert [f["offset"] for f in job.files] == [1 << 20]


def test_zone_bornes():
    assert zone_analyse({}, 1000) == (0, 1000)
    assert zone_analyse({"zone_debut": 700, "zone_taille": 10 ** 9}, 4096) == (512, 4096)
    with pytest.raises(RuntimeError):
        zone_analyse({"zone_debut": 8192}, 4096)
    with pytest.raises(RuntimeError):
        zone_analyse({"zone_debut": "abc"}, 4096)


# ── Sessions ──

def _session(tmp_path):
    img = _disque(tmp_path)
    job = _analyse(tmp_path, img)
    chemin = session.enregistrer(job)
    return img, job, chemin


def test_session_ecrite_puis_relue(tmp_path):
    img, job, chemin = _session(tmp_path)
    assert chemin.endswith(".mosaik") and os.path.dirname(chemin) == job.out_dir
    with pytest.raises(session.SessionInvalide):          # jamais d'écrasement
        session.enregistrer(job, chemin)
    autre = Job()
    r = session.ouvrir(chemin, autre)
    assert r["ok"] and r["fichiers"] == 2 and autre.phase == "termine" and not autre.running
    assert autre.source == img and autre.out_dir == os.path.realpath(job.out_dir) and autre.size == job.size
    assert "".join(autre.cells) == "".join(job.cells) and len(autre.cells) == MAP_CELLS
    for a, b in zip(autre.files, job.files):
        assert (a["name"], a["offset"], a["size"], a["status"], a["sha256"]) == (b["name"], b["offset"], b["size"], b["status"], b["sha256"])
        assert os.path.realpath(a["path"]) == os.path.realpath(b["path"])
    assert autre.cfg["types"] == ["pdf"] and autre.cfg["carve"] is True
    assert autre.status()["total_files"] == 2


def _reecrire(chemin, modif, recalculer=True):
    obj = json.loads(gzip.decompress(open(chemin, "rb").read()))
    obj.pop("controle")
    modif(obj)
    if recalculer:
        obj["controle"] = session._controle(obj)
    else:
        obj["controle"] = "0" * 64
    faux = chemin.replace(".mosaik", "-faux.mosaik")
    with open(faux, "wb") as fh:
        fh.write(gzip.compress(json.dumps(obj).encode()))
    return faux


def test_session_falsifiee_refusee(tmp_path):
    img, job, chemin = _session(tmp_path)

    def offset(o):
        o["resultats"]["fichiers"][0]["offset"] = 123
    with pytest.raises(session.SessionInvalide, match="modifié"):
        session.ouvrir(_reecrire(chemin, offset, recalculer=False), Job())
    # contrôle recalculé par un faussaire : les contenus restent vérifiés un par un
    for modif in (lambda o: o["resultats"]["fichiers"][0].update(path="../../etc/passwd"),
                  lambda o: o["resultats"]["fichiers"][0].update(path="/etc/passwd"),
                  lambda o: o["resultats"]["fichiers"][0].update(path="C:/Windows/win.ini"),
                  lambda o: o["resultats"]["fichiers"][0].update(name="..\\x"),
                  lambda o: o["resultats"]["fichiers"][0].update(status="pirate"),
                  lambda o: o["resultats"]["fichiers"][0].update(size=-5),
                  lambda o: o["resultats"]["fichiers"][0].update(md5="zz"),
                  lambda o: o["resultats"].update(carte="x" * MAP_CELLS),
                  lambda o: o["reglages"].update(commande="format c:"),
                  lambda o: o.update(format="autre")):
        with pytest.raises(session.SessionInvalide):
            session.lire(_reecrire(chemin, modif))
        os.remove(chemin.replace(".mosaik", "-faux.mosaik"))
    with open(chemin.replace(".mosaik", "-x.mosaik"), "wb") as fh:          # n'est pas du gzip
        fh.write(b"pas une session")
    with pytest.raises(session.SessionInvalide):
        session.lire(chemin.replace(".mosaik", "-x.mosaik"))
    with pytest.raises(session.SessionInvalide):                            # mauvaise extension
        session.lire(img)


def test_session_bombe_refusee(tmp_path, monkeypatch):
    img, job, chemin = _session(tmp_path)
    monkeypatch.setattr(session, "MAX_BRUT", 1000)
    with pytest.raises(session.SessionInvalide, match="trop gros"):
        session.lire(chemin)


def test_session_source_changee_refusee(tmp_path):
    img, job, chemin = _session(tmp_path)
    with open(img, "ab") as fh:                       # taille différente
        fh.write(bytes(512))
    with pytest.raises(session.SessionInvalide, match="source a changé"):
        session.ouvrir(chemin, Job())
    os.remove(img)
    with pytest.raises(session.SessionInvalide, match="introuvable"):
        session.ouvrir(chemin, Job())


def test_session_numero_de_serie_change(tmp_path):
    vol, _ = synth.fat16_volume([{"name": "A", "ext": "TXT", "data": b"x" * 3000, "deleted": True}])
    img = tmp_path / "vol.img"
    img.write_bytes(vol)
    ident = session.identite(str(img))
    b = bytearray(vol)
    struct.pack_into("<I", b, 39, 0x12345678)           # même taille, autre numéro de série du volume
    img.write_bytes(bytes(b))
    autre = session.identite(str(img))
    assert autre["taille"] == ident["taille"] and autre["serie"] != ident["serie"]


def test_session_fichier_absent_garde(tmp_path):
    img, job, chemin = _session(tmp_path)
    os.remove(job.files[0]["path"])
    j = Job()
    session.ouvrir(chemin, j)
    assert len(j.files) == 2 and j.files[0]["path"] == "" and "absent" in j.files[0]["note"]


def test_session_refusee_pendant_une_tache(tmp_path):
    img, job, chemin = _session(tmp_path)
    j = Job()
    j.running = True
    with pytest.raises(session.SessionInvalide):
        session.ouvrir(chemin, j)
    with pytest.raises(session.SessionInvalide):
        session.enregistrer(j)


# ── Propriétés ──

def _volume_ntfs_sale():
    vol, _ = synth.ntfs_volume([{"name": "a.txt", "data": b"y" * 5000}])
    vol = bytearray(vol)
    info = bytearray(12)
    info[8], info[9] = 3, 1
    struct.pack_into("<H", info, 10, 0x0001)                # volume « sale » : journal à rejouer
    rec = synth._record([synth._attr_resident(0x60, "DONNEES".encode("utf-16-le")),
                         synth._attr_resident(0x70, bytes(info))], 1)
    o = synth.NTFS_MFT + 3 * synth.REC
    vol[o:o + synth.REC] = rec
    return bytes(vol)


def test_proprietes_ntfs_et_fat(tmp_path):
    ntfs = _volume_ntfs_sale()
    fat, _ = synth.fat16_volume([{"name": "B", "ext": "TXT", "data": b"z" * 3000}])
    debut1, debut2 = 1 << 20, (1 << 20) + len(ntfs)
    disque = bytearray(debut2 + len(fat) + (1 << 20))
    disque[0:512] = synth.mbr([(debut1, len(ntfs), 0x07), (debut2, len(fat), 0x06)], len(disque))
    disque[debut1:debut1 + len(ntfs)] = ntfs
    disque[debut2:debut2 + len(fat)] = fat
    img = tmp_path / "d.img"
    img.write_bytes(bytes(disque))
    code, p = expert._proprietes({"src": [str(img)]})
    assert code == 200
    disque_l = dict(p["disque"])
    assert disque_l["Table de partitions"] == "MBR" and disque_l["Taille des secteurs"] == "512 octets"
    assert len(p["volumes"]) == 2
    n = dict(p["volumes"][0]["lignes"])
    assert n["Système de fichiers"].startswith("NTFS")
    assert n["Taille des clusters"] == "4,00 Ko" and n["Enregistrements MFT"] == "1,00 Ko"
    assert n["Position de la MFT"] == "cluster 4 — octet %d (secteur %d)" % (debut1 + 4 * 4096, (debut1 + 4 * 4096) // 512)
    assert n["Copie de la MFT ($MFTMirr)"].startswith("cluster 2 — ")
    assert n["Décalage de partition"] == "octet %d (secteur %d)" % (debut1, debut1 // 512)
    assert "à rejouer" in n["État du journal"] and n["Version NTFS"] == "3.1" and n["Nom du volume"] == "DONNEES"
    f = dict(p["volumes"][1]["lignes"])
    assert f["Système de fichiers"].startswith("FAT16") and f["Nombre de FAT"] == "2" and "Numéro de série" in f


def test_proprietes_route_refuse_un_chemin_inconnu(tmp_path):
    assert expert._proprietes({"src": [str(tmp_path / "absent.img")]})[0] == 400


def test_zone_fichiers_avec_noms_seulement_dans_la_zone(tmp_path):
    v1, _ = synth.fat16_volume([{"name": "UN", "ext": "TXT", "data": b"1" * 3000, "deleted": True}])
    v2, _ = synth.fat16_volume([{"name": "DEUX", "ext": "TXT", "data": b"2" * 3000, "deleted": True}])
    d1, d2 = 1 << 20, (1 << 20) + len(v1)
    disque = bytearray(d2 + len(v2) + (1 << 20))
    disque[0:512] = synth.mbr([(d1, len(v1), 0x06), (d2, len(v2), 0x06)], len(disque))
    disque[d1:d1 + len(v1)], disque[d2:d2 + len(v2)] = v1, v2
    img = tmp_path / "deux.img"
    img.write_bytes(bytes(disque))
    tout = _analyse(tmp_path, str(img), tsk=True, carve=False, native=True)
    assert sorted(f["origin"].split("/")[-1] for f in tout.files) == ["_EUX.TXT", "_N.TXT"]   # nom court supprimé : 1re lettre perdue
    job = _analyse(tmp_path, str(img), tsk=True, carve=False, native=True, zone_debut=d2, zone_taille=len(v2))
    assert [f["origin"].split("/")[-1] for f in job.files] == ["_EUX.TXT"]


def test_proprietes_volume_illisible_ne_leve_pas():
    class Lecteur:
        size = 4 << 20

        def read(self, off, n):
            return b"\xff" * n
    p = proprietes.proprietes(Lecteur())
    assert dict(p["disque"])["Table de partitions"] == "aucune" and p["problemes"]


# ── Dates de création et d'accès (tri de l'explorateur) ──

def test_dates_creation_acces_ntfs_et_fat():
    vol, _ = synth.ntfs_volume([{"name": "c.txt", "data": b"q" * 5000, "deleted": True, "mtime": 1700000000}])
    ents = fs_undelete.NtfsVolume(_Mem(vol)).walk()
    e = [x for x in ents if x["path"].endswith("c.txt")][0]
    assert abs(e["crtime"] - 1700000000) < 1 and abs(e["atime"] - 1700000000) < 1
    d = synth.dir_entry("D", "TXT", 0x20, 3, 10)
    d = bytearray(d)
    struct.pack_into("<HH", d, 22, 0x6000, 0x5A21)          # modification
    struct.pack_into("<HH", d, 14, 0x6000, 0x5A21)          # création
    struct.pack_into("<H", d, 18, 0x5A22)                   # accès (jour suivant)
    x = fs_undelete._fat_dates(bytes(d))
    assert x["crtime"] and x["atime"] and x["atime"] > x["mtime"] - 86400 and x["mtime"] == x["crtime"]


class _Mem:
    def __init__(self, b):
        self.b, self.size = b, len(b)

    def read(self, off, n):
        return self.b[off:off + n]
