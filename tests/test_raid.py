import os
import random
import struct
import uuid

import pytest

from mosaik_outils import features, plugin, raid

K = 1024


class Mem:
    def __init__(self, b):
        self.b, self.size = bytes(b), len(b)

    def read(self, off, n):
        return self.b[off:off + n]


def volume_fat(taille=6 << 20, graine=1):
    rnd = random.Random(graine)
    v = bytearray(rnd.getrandbits(8) for _ in range(taille))
    bs = bytearray(512)
    bs[0:3] = b"\xeb\x58\x90"
    struct.pack_into("<HBHB", bs, 11, 512, 1, 32, 2)
    bs[21] = 0xF8
    struct.pack_into("<I", bs, 36, 2000)
    bs[0x52:0x5A] = b"FAT32   "
    bs[510:512] = b"\x55\xaa"
    v[0:512] = bs
    fat = struct.pack("<I", 0x0FFFFFF8) + b"".join(struct.pack("<I", i + 1) for i in range(1, 2000 * 128))
    v[32 * 512:32 * 512 + len(fat)] = fat
    v[32 * 512 + len(fat):32 * 512 + 2 * len(fat)] = fat
    return bytes(v)


def raid0(v, n, bs):
    d = [bytearray() for _ in range(n)]
    for c in range(len(v) // bs):
        d[c % n] += v[c * bs:(c + 1) * bs]
    return [bytes(x) for x in d]


def raid5_ls(v, n, bs):                        # left-symmetric écrit indépendamment du lecteur
    d = [bytearray() for _ in range(n)]
    for s in range(len(v) // (bs * (n - 1))):
        p = n - 1 - s % n
        chunks = [v[(s * (n - 1) + k) * bs:(s * (n - 1) + k + 1) * bs] for k in range(n - 1)]
        par = 0
        for k, c in enumerate(chunks):
            d[(p + 1 + k) % n] += c
            par ^= int.from_bytes(c, "little")
        d[p] += par.to_bytes(bs, "little")
    return [bytes(x) for x in d]


def test_relecture_identique():
    v = os.urandom(3 * 256 * K)
    assert raid.RaidReader([Mem(x) for x in raid0(v, 3, 64 * K)], 0, 64 * K).read(0, len(v)) == v
    assert raid.RaidReader([None, Mem(v), Mem(v)], 1).read(1000, 5000) == v[1000:6000]
    assert raid.RaidReader([Mem(v[:100]), Mem(v[100:])], "jbod").read(0, len(v)) == v
    m = raid5_ls(v, 4, 16 * K)
    r = raid.RaidReader([Mem(x) for x in m], 5, 16 * K)
    assert r.size == len(v) and r.read(0, len(v)) == v and r.read(12345, 70000) == v[12345:82345]
    for absent in range(4):                    # un membre manquant reconstruit par XOR
        mm = [Mem(x) for x in m]
        mm[absent] = None
        assert raid.RaidReader(mm, 5, 16 * K).read(0, len(v)) == v
    with pytest.raises(ValueError):
        raid.RaidReader([None, None, Mem(m[2])], 5, 16 * K)


def sb12(role, u, n=3, niveau=5, chunk=64 * K, data_off=1 << 20):
    b = bytearray(512)
    struct.pack_into("<II", b, 0, raid.MAGIC_MD, 1)
    b[16:32] = u.bytes
    b[32:45] = b"DiskStation:2"
    struct.pack_into("<iI", b, 72, niveau, 2)
    struct.pack_into("<II", b, 88, chunk // 512, n)
    struct.pack_into("<Q", b, 128, data_off // 512)
    struct.pack_into("<I", b, 160, role)
    struct.pack_into("<I", b, 220, n)
    for i in range(n):
        struct.pack_into("<H", b, 256 + 2 * i, i)
    return bytes(b)


def test_detecter_mdadm12_et_lvm():
    v = bytearray(os.urandom(512 * K))
    v[512:520], v[536:544] = b"LABELONE", b"LVM2 001"
    m = raid5_ls(bytes(v), 3, 64 * K)
    u = uuid.uuid4()
    disques = [bytes(4096) + sb12(i, u) + bytes((1 << 20) - 4608) + m[i] for i in range(3)]
    ordre = [2, 0, 1]                           # disques branchés dans le désordre
    membres = [Mem(disques[i]) for i in ordre]
    r = raid.detecter(membres)
    p = r["params"]
    assert r["ok"] and p["niveau"] == 5 and p["taille_bloc"] == 64 * K and p["uuid"] == str(u)
    assert p["ordre"] == [1, 2, 0] and p["decalage"] == 1 << 20 and p["parite"] == "left-symmetric"
    assert any("Synology" in l for l in r["lignes"])
    assert raid.RaidReader(*raid._args(membres, p)).read(0, len(v)) == bytes(v)
    assert not raid.detecter([Mem(os.urandom(64 * K))])["ok"]


def test_deviner_raid0_et_raid5():
    v = volume_fat()
    m = raid0(v, 3, 128 * K)
    top = raid.deviner([Mem(m[1]), Mem(m[2]), Mem(m[0])], 0)
    assert top[0]["taille_bloc"] == 128 * K and top[0]["ordre"] == [2, 0, 1]
    m = raid5_ls(v, 3, 64 * K)
    top = raid.deviner([Mem(m[2]), Mem(m[0]), Mem(m[1])], "5")
    assert top[0]["taille_bloc"] == 64 * K and top[0]["note"] > top[1]["note"]
    best = raid.RaidReader([Mem(m[2]), Mem(m[0]), Mem(m[1])], 5, top[0]["taille_bloc"], top[0]["ordre"], top[0]["parite"])
    assert best.read(0, len(v)) == v


def test_ecran_et_assembler(tmp_path):
    assert plugin.OUTILS["raid_nas"] is raid and "raid_nas" in features.PRETS
    v = os.urandom(256 * K)
    chemins = []
    for i, x in enumerate(raid0(v, 2, 32 * K)):
        (tmp_path / ("d%d.img" % i)).write_bytes(x)
        chemins.append(str(tmp_path / ("d%d.img" % i)))
    r = raid.RaidReader([raid._Fichier(c) for c in chemins], 0, 32 * K)
    out = tmp_path / "out"
    out.mkdir()
    assert raid.assembler(r, str(out))["ok"] and (out / "raid_reconstruit.img").read_bytes() == v
    assert not raid.assembler(r, str(out))["ok"]                      # jamais d'écrasement
    val = {"membres": "\n".join(chemins), "niveau": "0", "taille_bloc": "32"}
    assert raid.action("utiliser", val)["ok"]
    for nom, vals in (("inconnue", {}), ("utiliser", {}), ("utiliser", dict(val, niveau="7")),
                      ("utiliser", dict(val, membres="/nexiste/pas")), ("assembler", dict(val, dossier="/nexiste/pas")),
                      ("deviner", dict(val, ordre="x"))):
        assert raid.action(nom, vals)["ok"] is False
    assert all(isinstance(raid.action(a["id"], val), dict) for a in raid.ECRAN["actions"] if a["id"] != "assembler")
