"""JFS : lecteur intégré en lecture seule (vivants, supprimés, noms longs, xtree/dtree internes)."""
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import pytest  # noqa: E402
import synth_jfs  # noqa: E402
from turbo import fs_detect, fs_jfs, fs_undelete  # noqa: E402
from turbo.dense_logger import Issues  # noqa: E402
from turbo.partitions import FileReader  # noqa: E402


def _img(tmp_path, data, name="jfs.img"):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


def _bytes_of(r, e):
    return b"".join(bytes(ln) if off is None else r.read(off, ln) for off, ln in e["runs"])


def test_probe_et_detection(tmp_path):
    img, _ = synth_jfs.image()
    p = _img(tmp_path, img)
    with FileReader(p) as r:
        assert fs_jfs.probe(r, 0) == (len(img), "JFSTEST")
    res = fs_detect.detect(p)
    assert res["cle"] == "jfs" and res["lecture_noms"]


def test_vivants_et_supprimes(tmp_path):
    img, exp = synth_jfs.image()
    with FileReader(_img(tmp_path, img)) as r:
        v = fs_undelete.open_volume(r, 0)
        assert v.kind == "JFS" and v.label == "JFSTEST"
        ents = {e["path"]: e for e in v.walk(include_live=True)}
        assert set(ents) == set(exp["live"]) | set(exp["deleted"])
        for k, want in list(exp["live"].items()) + list(exp["deleted"].items()):
            assert _bytes_of(r, ents[k]) == want, k
        assert ents["efface.jpg"]["deleted"] and ents["efface.jpg"]["status"] == "probable"
        assert not ents["a.txt"]["deleted"]


def test_recover_avec_decalage(tmp_path):
    img, exp = synth_jfs.image()
    off = 1 << 20
    with FileReader(_img(tmp_path, bytes(off) + img)) as r:
        res = fs_undelete.recover(r, [(off, "p1")], str(tmp_path / "out"))
    assert {x["path"] for x in res} == set(exp["deleted"])
    assert open(str(tmp_path / "out" / "p1_JFS" / "efface.jpg"), "rb").read() == exp["deleted"]["efface.jpg"]


def test_vue_fs_detect(tmp_path):
    img, exp = synth_jfs.image()
    p = _img(tmp_path, img)
    v = fs_detect.ouvrir_volume(fs_detect.detect(p), p)
    noms = {x["nom"] for x in v.lister("/")}
    assert {"a.txt", "sous", "_supprimes"} <= noms
    assert v.lire("sous/un_nom_de_fichier_long.bin", 10, 20) == exp["live"]["sous/un_nom_de_fichier_long.bin"][10:30]
    assert v.lire("_supprimes/efface.jpg") == exp["deleted"]["efface.jpg"]
    with pytest.raises(FileNotFoundError):
        v.lire("absent.txt")


def test_superbloc_principal_detruit(tmp_path):
    img, _ = synth_jfs.image()
    img = bytearray(img)
    img[0xF000:0xF000 + 128] = img[0x8000:0x8000 + 128]
    img[0x8000:0x8004] = b"\0\0\0\0"
    with FileReader(_img(tmp_path, bytes(img))) as r:
        iss = Issues("T")
        v = fs_jfs.JfsVolume(r, 0, iss)
        assert "sb_copie" in iss and v.walk()


def test_geometrie_invalide(tmp_path):
    img = bytearray(synth_jfs.image()[0])
    img[0x8000 + 16:0x8000 + 20] = (3000).to_bytes(4, "little")
    with FileReader(_img(tmp_path, bytes(img))) as r:
        assert fs_undelete.open_volume(r, 0) is None


def test_mutations_sans_exception(tmp_path):
    rng = random.Random(3)
    base = synth_jfs.image()[0]
    for k in range(40):
        img = bytearray(base)
        for _ in range(rng.randrange(1, 30)):
            pos = rng.choice((0x8000, 0xB000 + 16 * 512, 20 * 4096, 21 * 4096, 24 * 4096, 30 * 4096, 31 * 4096))
            img[pos + rng.randrange(4096 if pos > 0xD000 else 512)] = rng.randrange(256)
        with FileReader(_img(tmp_path, bytes(img), "m.img")) as r:
            v = fs_undelete.open_volume(r, 0, Issues("T"))
            if v:
                fs_undelete.recover(r, [(0, "v")], str(tmp_path / ("o%d" % k)), include_live=True)
