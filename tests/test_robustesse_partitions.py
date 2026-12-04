"""Robustesse de turbo/partitions.py : MBR étendu qui boucle, GPT au CRC faux ou aberrante,
tables tronquées, secteurs illisibles, fuzzing déterministe."""
import random
import struct
import zlib

from robust import MB, MemReader, within
import synth
from turbo import partitions as pt


def _disk(size=8 * MB):
    fat, _ = synth.fat16_volume([{"name": "A", "ext": "TXT", "data": b"x" * 3000}], total_sectors=1024, spc=1)
    return bytearray(size), fat


def _extended():
    disk, fat = _disk()
    logical = [(2 * MB, len(fat), 0x06), (4 * MB, len(fat), 0x06), (6 * MB, len(fat), 0x06)]
    for off, data in synth.mbr_extended([(MB // 2, len(fat), 0x06)], logical, len(disk), MB + MB // 2,
                                        6 * MB).items():
        disk[off:off + 512] = data
    for start, _s, _t in logical:
        disk[start:start + len(fat)] = fat
    disk[MB // 2:MB // 2 + len(fat)] = fat
    return disk


def _analyze(data, **kw):
    return within(10, pt.analyze, MemReader(bytes(data), **kw))


def test_mbr_etendu_reference():
    a = _analyze(_extended())
    assert [p["index"] for p in a["partitions"]] == [1, 5, 6, 7] and a["ok"], a["problems"]


def test_mbr_etendu_qui_boucle():
    d = _extended()
    ebr2 = 4 * MB - 63 * 512
    struct.pack_into("<I", d, ebr2 + 462 + 8, (ebr2 - (MB + MB // 2)) // 512)   # l'EBR n°2 renvoie à lui-même
    a = _analyze(d)
    assert [p["index"] for p in a["partitions"]][:3] == [1, 5, 6]
    assert any("boucle" in p for p in a["problems"]), a["problems"]


def test_mbr_etendu_hors_disque_et_illisible():
    d = _extended()
    ebr2 = 4 * MB - 63 * 512
    struct.pack_into("<I", d, ebr2 + 462 + 8, 0x7FFFFFF0)
    a = _analyze(d)
    assert any("au-delà de la fin du disque" in p for p in a["problems"]), a["problems"]
    a = _analyze(_extended(), bad=[(ebr2, 512)])
    assert [p["index"] for p in a["partitions"]] == [1, 5]
    assert any("illisible" in p for p in a["problems"]), a["problems"]


def _gpt():
    disk, fat = _disk()
    parts = [{"start": MB, "size": 2 * MB, "fs": "FAT16"}, {"start": 4 * MB, "size": 2 * MB, "fs": "FAT16"}]
    for off, data in pt.build_gpt(parts, len(disk)).items():
        disk[off:off + len(data)] = data
    disk[MB:MB + len(fat)] = fat
    return disk


def _fix_header_crc(d, lba):
    h = bytearray(d[lba * 512:lba * 512 + 92])
    h[16:20] = bytes(4)
    struct.pack_into("<I", d, lba * 512 + 16, zlib.crc32(bytes(h)))


def test_gpt_crc_faux_et_nombre_d_entrees_absurde():
    d = _gpt()
    struct.pack_into("<I", d, 512 + 80, 0xFFFFFFFF)       # nombre d'entrées absurde (CRC de l'en-tête faux)
    r = MemReader(bytes(d), max_read=MB)
    a = within(10, pt.analyze, r)
    assert len(a["partitions"]) == 2                       # la copie de secours prend le relais
    assert any("CRC32" in p for p in a["problems"]), a["problems"]
    _fix_header_crc(d, 1)                                  # CRC recalculé : seul le nombre est absurde
    a = _analyze(d)
    assert len(a["partitions"]) == 2
    assert any("aberrant" in p for p in a["problems"]), a["problems"]


def test_gpt_tronquee_au_milieu_de_la_table():
    d = _gpt()
    a = _analyze(d[:2 * 512 + 100])
    assert a["scheme"] == "GPT" and a["problems"]
    assert any("tronquée" in p for p in a["problems"]), a["problems"]


def test_gpt_secteur_illisible_en_tete_principal():
    a = _analyze(_gpt(), bad=[(512, 512)])
    assert len(a["partitions"]) == 2
    assert any("illisible" in p for p in a["problems"]), a["problems"]


def test_btrfs_tronque_ne_plante_pas():
    d = bytearray(0x10000 + 0x50)
    d[0x10040:0x10048] = b"_BHRfS_M"
    assert pt.probe_fs(MemReader(bytes(d)), 0) == (None, None, "")


def test_fuzz_tables():
    rng = random.Random(77)
    bases = [(bytes(_extended()), [(0, 512), (MB + MB // 2, MB + MB // 2 + 512), (4 * MB - 63 * 512, 4 * MB)]),
             (bytes(_gpt()), [(0, 512), (512, 3 * 512), (8 * MB - 33 * 512, 8 * MB)])]

    def run():
        for i in range(300):
            base, zones = bases[i % 2]
            data = synth.mutate(base, rng, zones)
            r = MemReader(data, max_read=32 * MB)
            a = pt.analyze(r)
            assert isinstance(a["problems"], list)
            if i % 25 == 0:
                pt.scan(r)
    within(50, run)
