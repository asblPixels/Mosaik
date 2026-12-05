"""Lecteur Btrfs intégré (turbo/fs_btrfs.py) sur une image synthétique écrite à la main."""
import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import pytest  # noqa: E402
import synth_btrfs as sb  # noqa: E402
from turbo import fs_btrfs, fs_undelete, partitions  # noqa: E402
from turbo.partitions import FileReader  # noqa: E402


class Mem:
    """Lecteur en mémoire (offset optionnel : volume situé dans une partition)."""

    def __init__(self, data, pad=0):
        self.data = bytes(pad) + data
        self.size = len(self.data)

    def read(self, off, n):
        if off < 0 or off >= self.size:
            return b""
        return self.data[off:off + n]


def _read(entry, rd):
    if entry.get("data") is not None:
        return entry["data"]
    if entry.get("stream") is not None:
        return b"".join(entry["stream"]())
    return b"".join(bytes(n) if o is None else rd.read(o, n).ljust(n, b"\0") for o, n in entry["runs"])


def _by_path(entries):
    return {e["path"]: e for e in entries}


# ───────────────────────── briques de base ─────────────────────────
def test_crc32c_valeur_connue():
    assert fs_btrfs.crc32c(b"123456789") == 0xE3069283


def test_lzo_litteraux_et_correspondances():
    assert fs_btrfs.lzo1x_decompress(bytes([17 + 5]) + b"hello" + b"\x11\x00\x00", 100) == b"hello"
    # 3 littéraux « abc », puis M2 (6 octets à distance 3), puis fin
    assert fs_btrfs.lzo1x_decompress(bytes([20]) + b"abc" + bytes([0xA8, 0x00]) + b"\x11\x00\x00", 100) == b"abcabcabc"


def test_lzo_m3_distance():
    out = fs_btrfs.lzo1x_decompress(bytes([20]) + b"abc" + bytes([32 | 5]) + struct.pack("<H", 2 << 2) + b"\x11\x00\x00", 100)
    assert out == b"abc" + (b"abc" * 4)[:7]


def test_lzo_flux_invalide_ou_trop_grand():
    with pytest.raises(ValueError):
        fs_btrfs.lzo1x_decompress(bytes([17 + 5]) + b"he", 100)             # tronqué
    with pytest.raises(ValueError):
        fs_btrfs.lzo1x_decompress(bytes([17 + 9]) + b"123456789" + b"\x11\x00\x00", 4)   # dépasse max_out
    with pytest.raises(ValueError):
        fs_btrfs.lzo1x_decompress(bytes([20]) + b"abc" + bytes([0xA8, 0x20]) + b"\x11\x00\x00", 100)  # distance > sortie


def test_lzo_conteneur_btrfs():
    assert fs_btrfs.lzo_btrfs_decompress(sb.lzo_literals(sb.LTEXT), len(sb.LTEXT)) == sb.LTEXT
    with pytest.raises(ValueError):
        fs_btrfs.lzo_btrfs_decompress(b"\x01", 10)


def test_decode_zlib_et_zstd_et_inconnu():
    assert fs_btrfs._decode(1, zlib.compress(b"xyz" * 10), 30, 4096) == b"xyz" * 10
    with pytest.raises(ValueError):
        fs_btrfs._decode(9, b"", 10, 4096)
    with pytest.raises(ValueError):
        fs_btrfs._decode(1, b"", fs_btrfs.MAX_RAM_EXTENT + 1, 4096)
    assert fs_btrfs.comp_supported(0) and fs_btrfs.comp_supported(1) and fs_btrfs.comp_supported(2)
    assert fs_btrfs.comp_supported(3) == (fs_btrfs._zstd is not None)
    if fs_btrfs._zstd is None:
        with pytest.raises(ValueError):
            fs_btrfs._decode(3, b"x", 10, 4096)


# ───────────────────────── volume ─────────────────────────
@pytest.fixture(scope="module")
def image():
    return sb.build(with_zstd=True)


def test_reconnaissance_et_superbloc(image):
    data, info = image
    rd = Mem(data)
    assert fs_btrfs.probe(rd)
    assert not fs_btrfs.probe(Mem(bytes(0x20000)))
    v = fs_undelete.open_volume(rd, 0)
    assert v is not None and v.kind == "Btrfs"
    assert v.label == "MosaikTst" and v.generation == info["gen"] and v.nodesize == 4096
    ids = {s["id"] for s in v.subvolumes()}
    assert ids == {5, 256}
    assert partitions.probe_fs(rd, 0) == ("Btrfs", 0x600000, "MosaikTst")


def test_carte_des_chunks(image):
    v = fs_btrfs.BtrfsVolume(Mem(image[0]))
    assert v.map_logical(sb.L0 + 5, 10) == [(sb.P0 + 5, 10)]
    assert v.map_logical(sb.L0 - 4, 4) == [(None, 4)]
    assert v.map_logical(sb.L0 + sb.CHUNK_LEN - 2, 6) == [(sb.P0 + sb.CHUNK_LEN - 2, 2), (None, 4)]


def test_liste_et_contenu_des_fichiers(image):
    data, _ = image
    rd = Mem(data)
    v = fs_btrfs.BtrfsVolume(rd)
    ent = _by_path(v.walk(include_live=True, include_old=False))
    assert set(ent) == {"big.bin", "zlib.txt", "lzo.txt", "sparse.bin", "zlibinline.txt", "docs/hello.txt", "snap/inside.txt"}
    assert _read(ent["docs/hello.txt"], rd) == b"Bonjour Btrfs"
    assert _read(ent["big.bin"], rd) == sb.BIG
    assert _read(ent["zlib.txt"], rd) == sb.ZTEXT
    assert _read(ent["lzo.txt"], rd) == sb.LTEXT
    assert _read(ent["zlibinline.txt"], rd) == sb.ZIN
    assert _read(ent["snap/inside.txt"], rd) == b"dans le snapshot"
    assert _read(ent["sparse.bin"], rd) == sb.SPARSE_A + bytes(16384 - 4096) + sb.SPARSE_B
    assert ent["big.bin"]["runs"] == [(ent["big.bin"]["runs"][0][0], len(sb.BIG))] and len(ent["big.bin"]["runs"]) == 1
    assert all(not e["deleted"] and e["status"] == "intact" for e in ent.values())
    assert abs(ent["docs/hello.txt"]["mtime"] - 1690000000) < 1
    assert abs(ent["docs/hello.txt"]["ctime"] - 1690000005) < 1 and abs(ent["docs/hello.txt"]["crtime"] - 1689999900) < 1


def test_zstd_signale_et_non_ecrit(image):
    v = fs_btrfs.BtrfsVolume(Mem(image[0]))
    paths = {e["path"] for e in v.walk(include_live=True, include_old=False)}
    if fs_btrfs._zstd is None:
        assert "zstd.bin" not in paths
        assert "comp" in v.issues
    else:                                               # pragma: no cover
        assert "zstd.bin" in paths


def test_fichiers_supprimes_anciennes_racines(image):
    data, info = image
    rd = Mem(data)
    v = fs_btrfs.BtrfsVolume(rd)
    ent = _by_path(v.walk(include_live=False))
    assert set(ent) == {"deleted.txt", "gone_inline.txt", "reused.bin", "oldname.bin"}
    assert all(e["deleted"] for e in ent.values())
    assert _read(ent["deleted.txt"], rd) == sb.DELETED and ent["deleted.txt"]["status"] == "probable"
    assert _read(ent["gone_inline.txt"], rd) == b"petit perdu" and ent["gone_inline.txt"]["status"] == "intact"
    assert ent["reused.bin"]["status"] == "écrasé ?"
    assert _read(ent["oldname.bin"], rd) == sb.BIG and ent["oldname.bin"]["status"] == "intact"
    assert str(info["old_gen"]) in ent["deleted.txt"]["note"]
    assert abs(ent["deleted.txt"]["mtime"] - 1650000000) < 1
    # la racine de secours écrasée (bloc de zéros) est journalisée sans faire échouer la lecture
    assert "ancienne" in v.issues


def test_anciennes_racines_ecrasees_ou_corrompues():
    for kw in ({"kill_old_fs": True}, {"kill_old_root": True}, {"bad_old_csum": True}):
        data, _ = sb.build(**kw)
        v = fs_btrfs.BtrfsVolume(Mem(data))
        ent = v.walk(include_live=False)
        assert [e["path"] for e in ent] == []
        live = v.walk(include_live=True, include_old=False)
        assert len(live) >= 7                                # l'arbre actuel reste intact


def test_volume_dans_une_partition():
    data, _ = sb.build()
    rd = Mem(data, pad=0x200000)
    v = fs_undelete.open_volume(rd, 0x200000)
    assert v and v.kind == "Btrfs"
    ent = _by_path(v.walk(include_live=True))
    assert _read(ent["big.bin"], rd) == sb.BIG and "deleted.txt" in ent


def test_superbloc_corrompu_et_bloc_invalide():
    data, _ = sb.build()
    b = bytearray(data)
    b[0x10000 + 0x48] ^= 0xFF                              # la somme du superbloc ne correspond plus
    v = fs_btrfs.BtrfsVolume(Mem(bytes(b)))                # utilisé quand même, anomalie notée
    assert "sb_csum" in v.issues
    with pytest.raises(ValueError):
        fs_btrfs.BtrfsVolume(Mem(bytes(0x20000)))
    b = bytearray(data)
    b[0x10000 + 0x94:0x10000 + 0x98] = struct.pack("<I", 1000)    # taille de nœud absurde
    struct.pack_into("<I", b, 0x10000, fs_btrfs.crc32c(bytes(b[0x10000 + 32:0x11000])))
    with pytest.raises(ValueError):
        fs_btrfs.BtrfsVolume(Mem(bytes(b)))


def test_image_tronquee_ne_plante_pas():
    data, _ = sb.build()
    for cut in (0x11000, 0x105000, 0x180000, 0x300000):
        try:
            v = fs_btrfs.BtrfsVolume(Mem(data[:cut]))
            v.walk(include_live=True)
        except ValueError:
            pass


# ───────────────────────── intégration à la récupération ─────────────────────────
def _collect(out):
    got = {}
    for root, _d, fs in os.walk(out):
        for f in fs:
            p = os.path.join(root, f)
            with open(p, "rb") as fh:
                got[os.path.relpath(p, out).replace(os.sep, "/")] = fh.read()
    return got


def test_recover_ecrit_supprimes_et_actuels(tmp_path):
    data, _ = sb.build()
    img = tmp_path / "btrfs.img"
    img.write_bytes(data)
    out = str(tmp_path / "out")
    with FileReader(str(img)) as r:
        res = fs_undelete.recover(r, [(0, "volume")], out)
        assert {x["path"] for x in res} == {"deleted.txt", "gone_inline.txt", "reused.bin", "oldname.bin"}
        assert all(x["fs"] == "Btrfs" and x["deleted"] for x in res)
        res = fs_undelete.recover(r, [(0, "volume")], str(tmp_path / "out2"), include_live=True)
    got = _collect(str(tmp_path / "out2"))
    base = "volume_Btrfs/"
    assert got[base + "zlib.txt"] == sb.ZTEXT and got[base + "lzo.txt"] == sb.LTEXT
    assert got[base + "sparse.bin"] == sb.SPARSE_A + bytes(16384 - 4096) + sb.SPARSE_B
    assert got[base + "snap/inside.txt"] == b"dans le snapshot" and got[base + "deleted.txt"] == sb.DELETED
    assert len(res) == len(got)


def test_recover_filtre_par_type(tmp_path):
    data, _ = sb.build()
    img = tmp_path / "btrfs.img"
    img.write_bytes(data)
    with FileReader(str(img)) as r:
        assert fs_undelete.recover(r, [(0, "v")], str(tmp_path / "a"), kinds=("NTFS",)) == []
        assert len(fs_undelete.recover(r, [(0, "v")], str(tmp_path / "b"), kinds=("Btrfs",))) == 4


def test_native_recover_moteur_integre(tmp_path):
    from mosaik_app.job import Job
    from mosaik_app import recuperation
    data, _ = sb.build()
    img = tmp_path / "btrfs.img"
    img.write_bytes(data)
    out = tmp_path / "res"
    out.mkdir()
    job = Job()
    n = recuperation.native_recover(str(img), str(out), job, set(), include_live=False, kinds=("Btrfs",))
    assert n == 4 and job.counts.get("Noms d'origine") == 4
    assert not (out / "partitions.txt").exists()          # mode complément : ne touche pas au rapport de partitions
    (tmp_path / "res2").mkdir()
    n2 = recuperation.native_recover(str(img), str(tmp_path / "res2"), Job(), set(), include_live=True)
    assert n2 >= 4 + 7
    assert recuperation.native_recover(str(img), str(out), Job(), set(), kinds=("NTFS",)) == 0


def test_universal_extrait_btrfs(tmp_path):
    from turbo import fs_universal
    data, _ = sb.build()
    img = tmp_path / "b.img"
    img.write_bytes(data)
    assert fs_universal.FS_TABLE["btrfs"]["extractors"] == ["btrfs"]
    ok, why = fs_universal._extract_btrfs(str(img), str(tmp_path / "dest"), 0, True)
    assert ok, why
    assert _collect(str(tmp_path / "dest"))["btrfs_Btrfs/big.bin"] == sb.BIG
    ok, why = fs_universal._extract_btrfs(str(tmp_path / "absent.img"), str(tmp_path / "d2"), 0, True)
    assert not ok


def test_detection_partitions_et_recherche_perdue(tmp_path):
    data, _ = sb.build()
    rd = Mem(data)
    assert partitions._FS_KIND["Btrfs"] == "linux"
    c = partitions._candidate(rd, 0, "test")
    assert c and c["fs"] == "Btrfs" and c["label"] == "MosaikTst"


def test_corruption_aleatoire_ne_plante_pas():
    import random
    data, _ = sb.build()
    rnd = random.Random(7)
    for _ in range(150):
        b = bytearray(data)
        for _k in range(rnd.randrange(1, 40)):
            lo = rnd.choice((0x10000, 0x100000, 0x100000))
            b[lo + rnd.randrange(0, 0x20000 if lo == 0x100000 else 0x1000)] = rnd.randrange(256)
        try:
            v = fs_btrfs.BtrfsVolume(Mem(bytes(b)))
            for e in v.walk(include_live=True):
                if e.get("runs") is not None or e.get("data") is not None:
                    continue
                for _c in e["stream"]():
                    pass
        except ValueError:
            pass
