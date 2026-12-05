"""APFS : lecteur intégré en lecture seule (conteneur, checkpoints, volumes, compression, supprimés)."""
import os
import random
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import pytest  # noqa: E402
import synth_apfs as sa  # noqa: E402
from turbo import fs_apfs, fs_detect, fs_undelete  # noqa: E402
from turbo.dense_logger import Issues  # noqa: E402


class Mem:
    def __init__(self, data, pad=0):
        self.data = bytes(pad) + data
        self.size = len(self.data)

    def read(self, off, n):
        if off < 0 or off >= self.size:
            return b""
        return self.data[off:off + n]


def _read(e, rd):
    if e.get("data") is not None:
        return e["data"]
    if e.get("stream") is not None:
        return b"".join(e["stream"]())
    return b"".join(bytes(n) if o is None else rd.read(o, n).ljust(n, b"\0") for o, n in e["runs"])


@pytest.fixture(scope="module")
def image():
    return sa.image()


def _walk(img, **kw):
    r = Mem(img)
    iss = Issues("T")
    v = fs_apfs.ApfsVolume(r, 0, iss)
    return v, r, iss, {e["path"]: e for e in v.walk(**kw)}


# ───────────────────────── briques
def test_fletcher64_valeur_connue():
    blk = bytearray(4096)
    blk[8:16] = b"\x01\x00\x00\x00\x02\x00\x00\x00"
    s1 = 3
    s2 = (1022 * 1 + 1021 * 2) % 0xFFFFFFFF
    c1 = 0xFFFFFFFF - ((s1 + s2) % 0xFFFFFFFF)
    c2 = 0xFFFFFFFF - ((s1 + c1) % 0xFFFFFFFF)
    assert fs_apfs.fletcher64(bytes(blk)) == (c2 << 32) | c1
    sealed = sa.seal(blk)
    assert fs_apfs.obj_ok(sealed) and not fs_apfs.obj_ok(bytes(4096))


def test_lzvn_aller_retour_et_opcodes():
    rng = random.Random(5)
    for data in (b"", b"x", b"abcabcabcabcabcabcabc", sa.text(3, 9000), sa.pattern(4, 5000),
                 bytes(rng.randrange(3) for _ in range(6000)), bytes(70000)):
        assert fs_apfs.lzvn_decode(sa.lzvn_encode(data), len(data)) == data
    # écrit à la main : 3 littéraux, nop, correspondance distance 3 longueur 6 (sml_d L=0), fin
    flux = b"\xe3abc" + b"\x0e" + bytes([(6 - 3) << 3, 3]) + b"\x06" + bytes(7)
    assert fs_apfs.lzvn_decode(flux, 100) == b"abcabcabc"


@pytest.mark.parametrize("flux", [b"\x70", b"\xd5", b"\x1e", b"\xe5ab", bytes([0x18, 9]), b"\xe2ab\xf3"])
def test_lzvn_flux_invalides(flux):
    with pytest.raises(ValueError):
        fs_apfs.lzvn_decode(flux, 100)


def test_lzvn_sortie_bornee():
    with pytest.raises(ValueError):
        fs_apfs.lzvn_decode(sa.lzvn_encode(bytes(5000)), 100)


def test_hachage_des_noms():
    assert fs_apfs.name_hash("Fichier.TXT") == fs_apfs.name_hash("fichier.txt")
    assert fs_apfs.name_hash("Fichier.TXT", False) != fs_apfs.name_hash("fichier.txt", False)
    assert fs_apfs.name_hash("été") == fs_apfs.name_hash("été")      # NFD
    assert 0 <= fs_apfs.name_hash("x") < 1 << 22


# ───────────────────────── conteneur et volumes
def test_detection_et_vue(image, tmp_path):
    img, exp = image
    p = tmp_path / "apfs.img"
    p.write_bytes(img)
    res = fs_detect.detect(str(p))
    assert res["cle"] == "apfs" and res["lecture_noms"]
    v = fs_detect.ouvrir_volume(res, str(p))
    noms = {x["nom"] for x in v.lister("/")}
    assert {"a.txt", "dossier", "zlib.txt", "_supprimes"} <= noms
    assert v.lire("dossier/b.bin", 4000, 300) == exp["live"]["dossier/b.bin"][4000:4300]
    assert v.lire("rsrc_lzvn.bin", 65500, 100) == exp["live"]["rsrc_lzvn.bin"][65500:65600]
    assert v.lire("_supprimes/efface.jpg") == exp["deleted"]["efface.jpg"][0]
    assert any("chiffré" in m for m in v.infos["avertissements"])


def test_vivants_compression_liens_xattr(image):
    img, exp = image
    v, r, iss, ents = _walk(img, include_live=True)
    assert v.kind == "APFS" and v.label == "Macintosh HD" and v.xid == 20
    for path, want in exp["live"].items():
        e = ents[path]
        assert not e["deleted"] and e["status"] == "intact", path
        assert e["size"] == len(want) and _read(e, r) == want, path
    a = ents["a.txt"]
    assert "lien physique" in a["note"] and a["xattrs"] == ["user.tag"] and a["mtime"] == 1700000000
    assert a["crtime"] == 1700000000 - 100
    assert ents["rsrc_zlib.bin"]["compression"] == "zlib" and ents["lzvn.txt"]["compression"] == "LZVN"
    lz = ents["lzfse.bin"]
    assert lz["status"] == "partiel" and "non décodée" in lz["note"] and lz["data"] == b""
    assert "comp" in iss and "chiffre" in iss and "hash" not in iss


def test_volume_chiffre_signale_et_instantanes(image):
    img, _ = image
    v, _r, _iss, _e = _walk(img)
    assert v.encrypted == ["Secret"] and [x.name for x in v.volumes] == ["Macintosh HD"]
    assert [(s["nom"], s["xid"]) for s in v.snapshots] == [("avant-menage", 15)]


def test_tous_volumes_chiffres_refuses():
    img = bytearray(sa.image()[0])
    img[3 * 4096:4 * 4096] = sa.nxsb(20, 10, [1027])
    img[0:4096] = sa.nxsb(20, 10, [1027])
    img[1 * 4096:2 * 4096] = bytes(4096)
    with pytest.raises(ValueError, match="chiffré"):
        fs_apfs.ApfsVolume(Mem(bytes(img)), 0)
    assert fs_undelete.open_volume(Mem(bytes(img)), 0) is None


def test_supprimes_anciens_checkpoints_et_instantane(image):
    img, exp = image
    _v, r, _iss, ents = _walk(img)
    assert set(ents) == set(exp["deleted"])
    for path, (want, status) in exp["deleted"].items():
        e = ents[path]
        assert e["deleted"] and e["status"] == status, (path, e["status"], e["note"])
        assert _read(e, r) == want, path
    assert "instantané" in ents["instantane.txt"]["note"]
    assert "checkpoint" in ents["efface.jpg"]["note"]


def test_checkpoint_le_plus_recent_valide(image):
    img = bytearray(image[0])
    img[3 * 4096 + 100] ^= 0xFF                                 # dernier superbloc de la zone : somme fausse
    img[0:4096] = img[1 * 4096:2 * 4096]                        # bloc 0 : ancien
    v = fs_apfs.ApfsVolume(Mem(bytes(img)), 0)
    assert v.xid == 10
    ents = {e["path"] for e in v.walk(include_live=True)}
    assert "efface.jpg" in ents


def test_omap_du_dernier_checkpoint_abimee(image):
    img = bytearray(image[0])
    img[10 * 4096 + 200] ^= 0xFF                                # object map du xid 20 : somme fausse
    iss = Issues("T")
    v = fs_apfs.ApfsVolume(Mem(bytes(img)), 0, iss)
    assert v.xid == 10 and "xp_old" in iss


def test_ancien_arbre_ecrase_ignore(image):
    img = bytearray(image[0])
    img[43 * 4096 + 300] ^= 0xFF                                # ancienne feuille corrompue : rejetée (stricte)
    _v, _r, _iss, ents = _walk(bytes(img))
    assert set(ents) == {"instantane.txt"}


def test_noeud_courant_abime_lu_quand_meme(image):
    img = bytearray(image[0])
    img[45 * 4096 + 4000] ^= 0x01                               # zone libre du nœud : seule la somme change
    _v, _r, iss, ents = _walk(bytes(img), include_live=True, include_old=False)
    assert "cksum" in iss and "dossier/b.bin" in ents


def test_recover_avec_decalage(tmp_path, image):
    img, exp = image
    off = 1 << 20
    from turbo.partitions import FileReader
    p = tmp_path / "d.img"
    p.write_bytes(bytes(off) + img)
    with FileReader(str(p)) as r:
        res = fs_undelete.recover(r, [(off, "p1")], str(tmp_path / "out"), include_live=True)
    got = {x["path"] for x in res}
    assert set(exp["deleted"]) <= got and "rsrc_zlib.bin" in got
    base = tmp_path / "out" / "p1_APFS"
    assert (base / "vieux" / "doc.txt").read_bytes() == exp["deleted"]["vieux/doc.txt"][0]
    assert (base / "rsrc_zlib.bin").read_bytes() == exp["live"]["rsrc_zlib.bin"]


def test_cles_non_hachees():
    k, v = sa.drec(2, "nom.txt", 16, 8, hashed=False)
    t = fs_apfs._Tree(False)
    t.add(k, v)
    assert t.drecs[2] == [("nom.txt", 16, 8)]


def test_decmpfs_abime_rend_des_zeros():
    vol = object.__new__(fs_apfs.ApfsVolume)
    vol.issues = Issues("T")
    g = fs_apfs.ApfsVolume._inline_stream(vol, 3, b"\x78pas du zlib", 50)
    assert b"".join(g()) == bytes(50) and "decomp" in vol.issues
    g = fs_apfs.ApfsVolume._inline_stream(vol, 3, b"\x0fbrut", 4)
    assert b"".join(g()) == b"brut"
    g = fs_apfs.ApfsVolume._inline_stream(vol, 3, zlib.compress(b"z" * 10), 10)
    assert b"".join(g()) == b"z" * 10


def test_image_tronquee_et_signature_seule():
    img = sa.image()[0]
    for n in (4096, 12 * 4096, 41 * 4096, 100 * 4096):
        try:
            v = fs_apfs.ApfsVolume(Mem(img[:n]), 0, Issues("T"))
        except ValueError:
            continue
        v.walk(include_live=True)
    blk = bytearray(1 << 20)
    blk[32:36] = b"NXSB"
    assert fs_undelete.open_volume(Mem(bytes(blk)), 0) is None
    struct.pack_into("<IQ", blk, 36, 4096, 256)
    assert fs_undelete.open_volume(Mem(bytes(blk)), 0) is None


def test_mutations_sans_exception(tmp_path):
    rng = random.Random(7)
    base = sa.image()[0]
    hot = (0, 3, 10, 11, 20, 30, 31, 33, 40, 42, 43, 44, 45, 50)
    for k in range(60):
        img = bytearray(base)
        for _ in range(rng.randrange(1, 25)):
            blk = rng.choice(hot)
            img[blk * 4096 + rng.randrange(4096)] = rng.randrange(256)
        for b in set(hot) - {0} if k % 2 else ():           # une fois sur deux : sommes recalculées
            img[b * 4096:(b + 1) * 4096] = sa.seal(img[b * 4096:(b + 1) * 4096])
        r = Mem(bytes(img))
        v = fs_undelete.open_volume(r, 0, Issues("T"))
        if v:
            for e in v.walk(include_live=True):
                _read(e, r)
            fs_undelete.recover(r, [(0, "v")], str(tmp_path / ("o%d" % k)), include_live=True)
