#!/usr/bin/env python3
"""Tests du lecteur secteur par secteur (turbo/sector_reader.py)."""
import os
import random
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

from turbo import sector_reader as sr  # noqa: E402
from turbo.dense_logger import DenseLogger  # noqa: E402

MB = 1 << 20
tmp = tempfile.mkdtemp(prefix="mosaik_sector_")
src = os.path.join(tmp, "source.img")
data = random.Random(1).randbytes(3 * MB) if hasattr(random.Random, "randbytes") else os.urandom(3 * MB)
with open(src, "wb") as f:
    f.write(data)

BAD = (1 * MB + 5 * 512, 1 * MB + 9 * 512)  # 4 secteurs illisibles
real_pread = sr._pread


def faulty(fd, offset, length):
    if offset < BAD[1] and offset + length > BAD[0]:
        raise OSError(5, "Erreur d'E/S simulée")
    return real_pread(fd, offset, length)


sr._pread = faulty
log = DenseLogger("TEST")

# 1) Lecture complète avec image et carte
img, mp = os.path.join(tmp, "out.img"), os.path.join(tmp, "out.map")
st = sr.SectorReader(src, img, map_path=mp, chunk=256 * 1024, logger=log).run()
assert st["hs"] == BAD[1] - BAD[0], st
assert st["lus"] == len(data) - st["hs"] and st["restant"] == 0, st
out = open(img, "rb").read()
assert len(out) == len(data)
assert out[:BAD[0]] == data[:BAD[0]] and out[BAD[1]:] == data[BAD[1]:]
assert out[BAD[0]:BAD[1]] == b"\0" * (BAD[1] - BAD[0])
m = sr.SectorMap(mp, len(data))
assert m.bad() == [(BAD[0], BAD[1] - BAD[0])], m.bad()
assert m.pending() == []
assert open(src, "rb").read() == data  # source intacte

# 2) Relance des zones HS une fois le disque "réparé"
sr._pread = real_pread
st = sr.SectorReader(src, img, map_path=mp, logger=log).retry_bad()
assert st["hs"] == 0 and st["lus"] == len(data), st
assert open(img, "rb").read() == data
sr._pread = faulty

# 3) Reprise après interruption
img2, mp2 = os.path.join(tmp, "r.img"), os.path.join(tmp, "r.map")
calls = {"n": 0}


def stop_after():
    calls["n"] += 1
    return calls["n"] > 3


st = sr.SectorReader(src, img2, map_path=mp2, chunk=256 * 1024, stop=stop_after).run()
assert st["interrompu"] and st["restant"] > 0, st
assert os.path.exists(mp2)
prog = []
st = sr.SectorReader(src, img2, map_path=mp2, chunk=256 * 1024,
                     progress=lambda d, t: prog.append((d, t))).run()
assert not st["interrompu"] and st["restant"] == 0 and st["hs"] == BAD[1] - BAD[0], st
assert prog and prog[-1] == (len(data), len(data))
out = open(img2, "rb").read()
assert out[:BAD[0]] == data[:BAD[0]] and out[BAD[1]:] == data[BAD[1]:]

# 4) Plage partielle puis élargie : les '+' / '-' déjà connus sont conservés
mp3 = os.path.join(tmp, "range.map")
old = sr.SectorMap(mp3, 2 * MB, offset_end=2 * MB)
old.blocks = [[0, MB // 2, "+"], [MB // 2, MB // 2, "-"]]  # ancienne carte : [0, 1 Mo) seulement
old.save()
m = sr.SectorMap(mp3, 2 * MB, offset_start=0, offset_end=2 * MB)
assert m.blocks == [[0, MB // 2, "+"], [MB // 2, MB // 2, "-"], [MB, MB, "/"]], m.blocks
assert m.pending() == [(MB, MB)] and m.bad() == [(MB // 2, MB // 2)]

# 5) Carte ddrescue réelle avec '?' et '*'
mp4 = os.path.join(tmp, "dd.map")
with open(mp4, "w") as f:
    f.write("# Mapfile. Created by GNU ddrescue\n0x00000000 ?\n"
            "0x00000000 0x00001000 +\n0x00001000 0x00000200 *\n0x00001200 0x00000E00 ?\n")
m = sr.SectorMap(mp4, 0x2000)
assert m.pending() == [(0x1000, 0x1000)] and m.stats()["+"] == 0x1000

# 6) Plage de lecture et parse_offset
assert sr.parse_offset("0x1F400") == 0x1F400 and sr.parse_offset("1F400h") == 0x1F400
assert sr.parse_offset("128000") == 128000 and sr.parse_offset("4k") == 4096
assert sr.parse_offset("1M") == MB and sr.parse_offset("2G") == 2 << 30 and sr.parse_offset("") is None
sr._pread = real_pread
st = sr.SectorReader(src, map_path=os.path.join(tmp, "p.map"), offset_start="1M", offset_end="0x180000").run()
assert st["total"] == MB // 2 and st["lus"] == MB // 2, st

# 7) mark() fusionne les blocs voisins
m = sr.SectorMap(None, 4096)
m.mark(0, 1024, "+")
m.mark(1024, 1024, "+")
m.mark(1536, 512, "-")
assert m.blocks == [[0, 1536, "+"], [1536, 512, "-"], [2048, 2048, "/"]], m.blocks

assert any("[SECTOR]" in line for line in log.tail())
print("OK")
