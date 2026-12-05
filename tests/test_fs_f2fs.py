"""F2FS (téléphones Android) : lecteur intégré en lecture seule, sur images synthétiques."""
import os
import random
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import pytest  # noqa: E402
import synth_f2fs  # noqa: E402
from turbo import fs_f2fs, fs_undelete, partitions  # noqa: E402
from turbo.dense_logger import Issues  # noqa: E402
from turbo.partitions import FileReader  # noqa: E402


def _img(tmp_path, data, name="f2fs.img"):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


def _bytes_of(r, e):
    if e.get("data") is not None:
        return e["data"]
    out = bytearray()
    for off, ln in e["runs"]:
        out += bytes(ln) if off is None else r.read(off, ln)
    return bytes(out)


@pytest.fixture(scope="module")
def phone():
    f, exp = synth_f2fs.phone_image()
    return f.finish(), exp


def test_crc32_le_noyau():
    # le CRC du lecteur (via zlib) doit coïncider avec l'implémentation bit à bit du noyau
    data = bytes(range(200)) * 3
    assert fs_f2fs.crc32_le(0xF2F52010, data) == synth_f2fs.crc32_le(0xF2F52010, data)
    assert fs_f2fs.crc32_le(0, b"") == 0


def test_reconnaissance_probe_et_partitions(tmp_path, phone):
    path = _img(tmp_path, phone[0])
    with FileReader(path) as r:
        size, label = fs_f2fs.probe(r, 0)
        assert label == "TELEPHONE" and size == synth_f2fs.F2fsImage().segs * 512 * 4096
        fs, sz, lb = partitions.probe_fs(r, 0)
        assert fs == "F2FS" and sz == size and lb == "TELEPHONE"
    assert fs_f2fs.probe(FileReader(_img(tmp_path, bytes(1 << 16), "vide.img")), 0) is None


def test_superbloc_checkpoint_et_paquet_dechire(tmp_path, phone):
    with FileReader(_img(tmp_path, phone[0])) as r:
        v = fs_undelete.open_volume(r, 0)
        assert v.kind == "F2FS" and v.root_ino == 3 and v.bs == 4096
        assert v.cp_ver == 5            # le paquet 2 (version 6) est déchiré : pied différent, donc ignoré
        assert v.cp_start == synth_f2fs.CP


def test_superbloc_principal_detruit_copie_de_secours(tmp_path, phone):
    img = bytearray(phone[0])
    img[1024:1028] = b"\0\0\0\0"
    with FileReader(_img(tmp_path, bytes(img))) as r:
        iss = Issues("T")
        v = fs_f2fs.F2fsVolume(r, 0, iss)
        assert "sb_copie" in iss and v.root_ino == 3


def test_fichiers_vivants(tmp_path, phone):
    img, exp = phone
    with FileReader(_img(tmp_path, img)) as r:
        v = fs_undelete.open_volume(r, 0)
        ents = {e["path"]: e for e in v.walk(include_live=True) if not e["deleted"]}
        assert set(ents) == set(exp["live"])
        for path, want in exp["live"].items():
            got = _bytes_of(r, ents[path])
            assert got == want, path
            assert ents[path]["size"] == len(want)
        # chiffré (FBE) et compressé : ignorés et signalés
        assert "chiffre" in v.issues and "compresse" in v.issues
        assert ents["inline.txt"]["mtime"] == 1700000000


def test_nat_journal_et_seconde_copie(tmp_path, phone):
    with FileReader(_img(tmp_path, phone[0])) as r:
        v = fs_undelete.open_volume(r, 0)
        assert v.nat_journal[460][1] == 460
        assert v.nat_entry(461)[2] != 0           # bloc NAT 1 : seconde copie désignée par le bitmap
        assert v.nat_entry(21)[2] == 0            # supprimé : entrée effacée dans la copie courante
        assert v._nat_raw(21, flip=True)[2] != 0  # … mais l'ancienne copie la garde


def test_supprimes_tous_les_chemins(tmp_path, phone):
    img, exp = phone
    with FileReader(_img(tmp_path, img)) as r:
        v = fs_undelete.open_volume(r, 0)
        ents = {e["path"]: e for e in v.walk() if e["deleted"]}
        assert set(ents) == set(exp["deleted"]), set(ents) ^ set(exp["deleted"])
        for path, want in exp["deleted"].items():
            assert _bytes_of(r, ents[path]) == want, path
        assert ents["dir1/supprime.jpg"]["status"] == "probable"
        assert ents["dir1/ecrase.dat"]["status"] == "écrasé ?"
        assert "réattribué" in ents["dir1/ecrase.dat"]["note"]
        assert not [e for e in v.walk() if not e["deleted"]]       # sans include_live : que des supprimés


def test_sans_balayage_profond_dentries_et_ancienne_nat(tmp_path, phone):
    with FileReader(_img(tmp_path, phone[0])) as r:
        v = fs_f2fs.F2fsVolume(r, 0, deep=False)
        paths = {e["path"] for e in v.walk() if e["deleted"]}
        # sans le balayage des segments : seule l'ancienne copie de la NAT retrouve le fichier supprimé
        assert "dir1/supprime.jpg" in paths
        assert "dir1/orphelin.dat" not in paths and "gone_inline.txt" not in paths


def test_recover_de_bout_en_bout_avec_decalage(tmp_path, phone):
    img, exp = phone
    off = 1 << 20
    path = _img(tmp_path, bytes(off) + img)
    out = str(tmp_path / "out")
    with FileReader(path) as r:
        res = fs_undelete.recover(r, [(off, "partition1")], out, include_live=True)
    got = {}
    for root, _d, files in os.walk(out):
        for fn in files:
            p = os.path.join(root, fn)
            got[os.path.relpath(p, out).replace(os.sep, "/")] = open(p, "rb").read()
    base = "partition1_F2FS/"
    for path_, want in list(exp["live"].items()) + list(exp["deleted"].items()):
        assert got[base + path_] == want, path_
    assert {x["fs"] for x in res} == {"F2FS"}
    assert any(x["status"] == "écrasé ?" for x in res)


def test_flexible_inline_xattr(tmp_path):
    f, exp = synth_f2fs.phone_image(flex=True)
    with FileReader(_img(tmp_path, f.finish())) as r:
        v = fs_undelete.open_volume(r, 0)
        ents = {e["path"]: e for e in v.walk(include_live=True)}
        assert _bytes_of(r, ents["extra.bin"]) == exp["live"]["extra.bin"]
        assert _bytes_of(r, ents["inline.txt"]) == exp["live"]["inline.txt"]
        assert _bytes_of(r, ents["dir1/big.bin"]) == exp["live"]["dir1/big.bin"]


def test_geometrie_invalide_refusee(tmp_path, phone):
    img = bytearray(phone[0])
    for tweak in ((1024 + 20, struct.pack("<I", 8)),                # segments de 256 blocs : non pris en charge
                  (1024 + 84, struct.pack("<I", 1))):               # NAT avant le checkpoint
        bad = bytearray(img)
        bad[tweak[0]:tweak[0] + 4] = tweak[1]
        bad[4096 + tweak[0]:4096 + tweak[0] + 4] = tweak[1]
        with FileReader(_img(tmp_path, bytes(bad))) as r:
            why = []
            assert fs_undelete.open_volume(r, 0, why=why) is None
            if tweak[0] == 1024 + 84:                                # signature valide, structure inutilisable
                assert why and "F2FS" in why[0]


def test_checkpoint_absent(tmp_path, phone):
    img = bytearray(phone[0])
    for pack in (0, 1):
        img[(synth_f2fs.CP + pack * 512) * 4096:(synth_f2fs.CP + pack * 512) * 4096 + 64] = bytes(64)
    with FileReader(_img(tmp_path, bytes(img))) as r:
        why = []
        assert fs_undelete.open_volume(r, 0, why=why) is None
        assert "checkpoint" in why[0]


def test_image_tronquee_signalee(tmp_path, phone):
    path = _img(tmp_path, phone[0][:synth_f2fs.MAIN * 4096 + 4096 * 700])
    with FileReader(path) as r:
        v = fs_undelete.open_volume(r, 0)
        assert v is not None and "tronque" in v.issues
        v.walk(include_live=True)             # ne doit pas lever


def test_boucle_de_repertoire(tmp_path):
    f = synth_f2fs.F2fsImage()
    f.nid(4)
    area = f.dentry_area([("boucle", 3, synth_f2fs.FT_DIR, True), ("f.txt", 5, synth_f2fs.FT_REG, True)], 3488)
    f.inode(3, synth_f2fs.S_DIR, 4096, "", 3, inline=0x04, dentry_area=area)
    f.nid(5)
    f.inode(5, synth_f2fs.S_REG, 3, "f.txt", 3, inline=0x02 | 0x08, inline_data=b"abc")
    with FileReader(_img(tmp_path, f.finish())) as r:
        v = fs_undelete.open_volume(r, 0)
        assert [e["path"] for e in v.walk(include_live=True) if not e["deleted"]] == ["f.txt"]


def test_mutations_aleatoires_sans_exception(tmp_path, phone):
    rng = random.Random(8)
    base = phone[0]
    meta_end = synth_f2fs.MAIN * 4096 + 2 * 512 * 4096
    for k in range(25):
        img = bytearray(base)
        for _ in range(rng.randrange(1, 40)):
            pos = rng.randrange(0, meta_end) if rng.random() < .8 else rng.randrange(len(img))
            img[pos] = rng.randrange(256)
        p = _img(tmp_path, bytes(img), "m%d.img" % k)
        with FileReader(p) as r:
            try:
                v = fs_undelete.open_volume(r, 0, Issues("T"))
            except Exception as e:  # noqa: BLE001
                pytest.fail("open_volume a levé %r" % e)
            if v:
                out = str(tmp_path / ("o%d" % k))
                fs_undelete.recover(r, [(0, "v")], out, include_live=True)
        os.remove(p)


def test_vue_fs_detect_f2fs(tmp_path, phone):
    from turbo import fs_detect
    img, exp = phone
    p = _img(tmp_path, img)
    res = fs_detect.detect(p)
    assert res["cle"] == "f2fs" and res["lecture_noms"]
    v = fs_detect.ouvrir_volume(res, p)
    assert {"dir1", "inline.txt", "_supprimes"} <= {x["nom"] for x in v.lister("/")}
    assert v.lire("dir1/big.bin", 4090, 100) == exp["live"]["dir1/big.bin"][4090:4190]
    assert v.lire("sparse.bin") == exp["live"]["sparse.bin"]
    assert v.lire("_supprimes/dir1/supprime.jpg") == exp["deleted"]["dir1/supprime.jpg"]
