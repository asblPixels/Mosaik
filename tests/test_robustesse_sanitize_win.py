"""Robustesse de la logique pure de turbo/sanitize_win.py : structures Windows et sorties
PowerShell abîmées. Aucune écriture disque : faux système Windows minimal."""
import random
import struct

from robust import within
from turbo import sanitize_win as w


def test_fuzz_structures_windows():
    rng = random.Random(9)

    def run():
        for _ in range(400):
            buf = bytes(rng.randrange(256) for _ in range(rng.choice((0, 7, 31, 36, 48, 64, 600))))
            d = w.parse_device_descriptor(buf)
            assert isinstance(d, dict)
            assert isinstance(w.parse_protocol_reply(buf), bytes)
            w.parse_nvme_identify(buf.ljust(rng.choice((0, 600)), b"\0"))
            w.parse_sanitize_log(buf)
            for disk, _s, _l in w.parse_disk_extents(buf):
                assert disk >= 0
            size, bps = w.parse_geometry_ex(buf)
            assert size >= 0 and bps in (0, 512, 1024, 2048, 4096, 8192, 16384, 32768, 65536)
    within(30, run)


def test_geometrie_negative_ou_secteur_absurde():
    buf = bytearray(32)
    struct.pack_into("<I", buf, 20, 3)
    struct.pack_into("<q", buf, 24, -4096)
    assert w.parse_geometry_ex(bytes(buf)) == (0, 0)


def test_fichier_d_echange_en_texte_seul_reste_protege():
    assert w.parse_pagefiles("C:\\pagefile.sys 0 0") == ["C:\\pagefile.sys"]
    assert w.parse_pagefiles(None) == []


def test_sortie_powershell_abimee():
    assert w.normalize_storage([1, 2]) is None
    st = w.normalize_storage({"disks": {"Number": 2, "Size": "abc"}, "bitlocker": "x"})
    assert st == {"disks": [{"Number": 2, "Size": "abc"}], "bitlocker": []}
    st = w.normalize_storage({"disks": ["texte", {"Number": "?"}, {"Number": "3"}, None]})
    assert [d["Number"] for d in st["disks"]] == ["3"]


class Fake:
    """Faux Windows : sorties Get-Disk et géométrie volontairement incohérentes."""

    def __init__(self, disks, geometry=(-1, 7)):
        self.disks, self.geo = disks, geometry

    def is_admin(self):
        return True

    def windows_build(self):
        return 22631

    def storage(self):
        return {"disks": self.disks, "bitlocker": None}

    def device_descriptor(self, n):
        return {}

    def seek_penalty(self, n):
        return None

    def geometry(self, n):
        return self.geo

    def nvme_identify(self, n):
        return b""

    def volumes(self):
        return []

    def pagefiles(self):
        return []

    def disks_of_path(self, path):
        return set()


def test_candidats_plan_et_garde_fous_sur_donnees_corrompues():
    be = Fake([{"Number": "x"}, {"Number": 2, "Size": "n/a", "BusType": "???", "LogicalSectorSize": "zéro"},
               {"Number": "1", "Size": 1 << 30, "IsSystem": "True"}])
    c = w.candidates(be)
    assert [x["path"] for x in c] == ["\\\\.\\PhysicalDrive1", "\\\\.\\PhysicalDrive2"]
    assert c[1]["size"] == 0 and c[1]["problems"]                      # aucun support : refusé
    assert any("système" in p for p in c[0]["problems"])
    info = w.inspect("\\\\.\\PhysicalDrive2", be)
    assert info["size"] == 0 and info["sector_size"] == 512
    assert w.safety_problems("\\\\.\\PhysicalDrive7", be=be)            # introuvable : refusé
    assert w.overwrite(lambda o, d: None, -5, 0, ("zero",)) == 0
