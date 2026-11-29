"""Analyse et réparation des tables de partitions (MBR / GPT), recherche des partitions perdues."""
import os
import shutil
import sys
import tempfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import synth  # noqa: E402
from turbo import partitions as pt  # noqa: E402

MB = 1024 * 1024


def _disk(tmp):
    """Disque de 48 Mio : FAT16 à 1 Mio, NTFS à 24 Mio (avec sa copie de secours en fin de partition)."""
    fat, _ = synth.fat16_volume([{"name": "A", "ext": "TXT", "data": b"x" * 5000}])
    ntfs, _ = synth.ntfs_volume([{"name": "b.txt", "data": b"y" * 5000}], clusters=4096)  # 16 Mio
    disk = bytearray(48 * MB)
    disk[MB:MB + len(fat)] = fat
    disk[24 * MB:24 * MB + len(ntfs)] = ntfs
    disk[0:512] = synth.mbr([(MB, len(fat), 0x06), (24 * MB, len(ntfs), 0x07)], len(disk))
    p = os.path.join(tmp, "disque.img")
    with open(p, "wb") as f:
        f.write(disk)
    return p, len(fat), len(ntfs)


def test_analyse_mbr():
    tmp = tempfile.mkdtemp()
    p, fat_len, ntfs_len = _disk(tmp)
    with pt.FileReader(p) as r:
        a = pt.analyze(r)
    assert a["scheme"] == "MBR" and a["ok"], a["problems"]
    fs = [(x["start"], x["size"], x["fs"]) for x in a["partitions"]]
    assert fs == [(MB, fat_len, "FAT16"), (24 * MB, ntfs_len, "NTFS")]


def test_mbr_detruit_recherche_et_reparation_sur_copie():
    tmp = tempfile.mkdtemp()
    p, fat_len, ntfs_len = _disk(tmp)
    with open(p, "r+b") as f:
        f.write(bytes(512))                                  # MBR effacé
    with pt.FileReader(p) as r:
        a = pt.analyze(r)
        assert a["scheme"] == "aucune" and a["problems"]
        for deep in (False, True):
            c = pt.scan(r, deep=deep)
            assert [(x["start"], x["fs"]) for x in c] == [(MB, "FAT16"), (24 * MB, "NTFS")], (deep, c)
        plan = pt.plan_repair(r, a, "mbr", c)
    copy = os.path.join(tmp, "copie.img")
    shutil.copyfile(p, copy)
    pt.write_tables(plan["writes"], image_path=copy)
    with pt.FileReader(copy) as r:
        b = pt.analyze(r)
    assert b["scheme"] == "MBR" and b["ok"], b["problems"]
    assert [(x["start"], x["fs"]) for x in b["partitions"]] == [(MB, "FAT16"), (24 * MB, "NTFS")]
    with open(p, "rb") as f:
        assert f.read(512) == bytes(512)                     # l'original n'a pas été touché


def test_ntfs_retrouve_par_sa_copie_de_secours():
    tmp = tempfile.mkdtemp()
    p, _fat, ntfs_len = _disk(tmp)
    with open(p, "r+b") as f:
        f.seek(24 * MB)
        f.write(bytes(512))                                  # secteur de démarrage NTFS détruit
    with pt.FileReader(p) as r:
        c = pt.scan(r)
    n = [x for x in c if x["fs"] == "NTFS"]
    assert n and n[0]["start"] == 24 * MB and n[0]["size"] == ntfs_len and "secours" in n[0]["found_by"]


def test_gpt_crc_et_reparation_depuis_la_copie_de_secours():
    tmp = tempfile.mkdtemp()
    size = 64 * MB
    p = os.path.join(tmp, "gpt.img")
    parts = [{"start": MB, "size": 8 * MB, "fs": "FAT16", "name": "DONNEES"},
             {"start": 16 * MB, "size": 32 * MB, "fs": "ext4"}]
    w = pt.build_gpt(parts, size)
    with open(p, "wb") as f:
        f.truncate(size)
    pt.write_tables(w, image_path=p)
    with pt.FileReader(p) as r:
        a = pt.analyze(r)
    assert a["scheme"] == "GPT" and a["ok"], a["problems"]
    assert [(x["start"], x["size"]) for x in a["partitions"]] == [(MB, 8 * MB), (16 * MB, 32 * MB)]
    assert a["partitions"][0]["name"] == "DONNEES"
    with open(p, "r+b") as f:                                # en-tête principal abîmé
        f.seek(512 + 40)
        f.write(b"\xAA" * 8)
    with pt.FileReader(p) as r:
        a = pt.analyze(r)
        assert not a["ok"] and any("CRC32" in x for x in a["problems"])
        assert len(a["partitions"]) == 2                     # lues depuis la copie de secours
        plan = pt.plan_repair(r, a, "gpt-backup")
    pt.write_tables(plan["writes"], image_path=p)
    with pt.FileReader(p) as r:
        b = pt.analyze(r)
    assert b["ok"], b["problems"]


def test_jamais_d_ecriture_sur_un_disque():
    with pytest.raises(PermissionError):
        pt.write_tables({0: bytes(512)}, image_path="/dev/sda")
    with pytest.raises(PermissionError):
        pt.write_tables({0: bytes(512)}, image_path="\\\\.\\PhysicalDrive0")


def test_export_en_fichiers():
    tmp = tempfile.mkdtemp()
    w = pt.build_gpt([{"start": MB, "size": 4 * MB, "fs": "NTFS"}], 16 * MB)
    done = pt.write_tables(w, export_dir=os.path.join(tmp, "exp"), source_label="test")
    assert len(done) == 5
    assert os.path.exists(os.path.join(tmp, "exp", "LISEZMOI-table.txt"))


def test_chevauchement_et_depassement():
    tmp = tempfile.mkdtemp()
    p = os.path.join(tmp, "bad.img")
    disk = bytearray(8 * MB)
    disk[0:512] = synth.mbr([(MB, 4 * MB, 0x83), (3 * MB, 8 * MB, 0x83)], len(disk))
    with open(p, "wb") as f:
        f.write(disk)
    with pt.FileReader(p) as r:
        a = pt.analyze(r)
    txt = " ".join(a["problems"])
    assert "chevauchent" in txt and "dépasse" in txt


def test_volume_sans_table():
    tmp = tempfile.mkdtemp()
    vol, _ = synth.exfat_volume([{"name": "x", "data": os.urandom(100)}])
    p = os.path.join(tmp, "v.img")
    with open(p, "wb") as f:
        f.write(vol)
    with pt.FileReader(p) as r:
        a = pt.analyze(r)
    assert a["scheme"] == "volume" and a["partitions"][0]["type"] == "exFAT"


def test_ligne_de_commande():
    import json
    import subprocess
    tmp = tempfile.mkdtemp()
    p, _f, _n = _disk(tmp)
    r = subprocess.run([sys.executable, os.path.join(os.path.dirname(HERE), "mosaik.py"), "turbo", "partitions", p,
                        "--rechercher", "--json"], capture_output=True, text=True, timeout=120)
    d = json.loads(r.stdout)
    assert d["analysis"]["scheme"] == "MBR" and len(d["candidates"]) == 2
