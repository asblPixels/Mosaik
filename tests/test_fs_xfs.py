"""Lecteur XFS intégré (turbo/fs_xfs.py) sur des images synthétiques : liste, extraction, suppression.

mkfs.xfs n'étant pas toujours disponible, les images sont construites à la main (tests/synth_xfs.py) :
XFS v4 et v5, répertoires courts / à un bloc / à feuilles / en b-tree, extents en ligne ou en b-tree,
extents non écrits, trous, arbres de groupe sur deux niveaux, inodes libres aux extents conservés.
"""
import os
import random
import struct
import tempfile

import pytest

from robust import MemReader, HugeRead, logger, warns, within
import synth
import synth_xfs
from turbo import fs_undelete, fs_xfs, partitions
from turbo.dense_logger import Issues


def rb(n, seed):
    r = random.Random(seed)
    return bytes(r.getrandbits(8) for _ in range(n))     # randbytes : Python 3.9+


def content(data, e):
    return b"".join(bytes(n) if o is None else data[o:o + n] for o, n in e["runs"])


def open_xfs(data, **kw):
    r = MemReader(data, **kw)
    issues = Issues(fs_undelete.MODULE)
    vol = fs_undelete.open_volume(r, 0, issues)
    assert vol is not None and vol.kind == "XFS"
    return vol, issues


def by_path(vol, **kw):
    return {e["path"]: e for e in vol.walk(**kw)}


def sample(**kw):
    im = synth_xfs.XfsImage(**kw)
    im.mkdir("docs")
    im.mkdir("docs/Photos été")
    a = im.add_file("docs/rapport.txt", rb(9000, 1))
    b = im.add_file("docs/Photos été/vacances.jpg", rb(30000, 2))
    c = im.add_file("lisez-moi.md", rb(700, 3))
    return im, {"docs/rapport.txt": a, "docs/Photos été/vacances.jpg": b, "lisez-moi.md": c}


# ───────────────────────── superbloc, versions, dates ─────────────────────────

@pytest.mark.parametrize("opts", [
    {"v5": True}, {"v5": False}, {"v5": True, "ftype": False}, {"v5": False, "ftype": False},
    {"v5": True, "bigtime": True}, {"v5": True, "sparse": True}, {"v5": True, "bs": 1024, "isize": 512},
    {"v5": False, "bs": 512, "isize": 256, "agblocks": 1024},
])
def test_liste_des_fichiers_vivants(opts):
    im, files = sample(**opts)
    data = im.build()
    vol, issues = open_xfs(data)
    assert vol.version == (5 if opts["v5"] else 4)
    assert vol.bs == opts.get("bs", 4096)
    assert vol.ftype == opts.get("ftype", True)
    got = by_path(vol, include_live=True)
    assert set(got) == set(files)
    for path, node in files.items():
        e = got[path]
        assert content(data, e) == node.expected and e["size"] == len(node.expected)
        assert e["status"] == "intact" and e["deleted"] is False
        assert abs(e["mtime"] - (1700000000 + (node.ino & 0xFFFF))) < 1
        assert abs(e["atime"] - (e["mtime"] - 100)) < 1 and abs(e["ctime"] - (e["mtime"] + 50)) < 1
        assert (e["crtime"] is not None) == opts["v5"]
    assert len(issues) == 0, issues.lines()
    assert by_path(vol) == {}                       # sans include_live : rien de supprimé


def test_dates_bigtime_et_classiques():
    vol, _ = open_xfs(sample(v5=True)[0].build())
    assert vol._ts(struct.pack(">iI", 1700000000, 500000000), False) == pytest.approx(1700000000.5)
    ns = ((1700000000 + (1 << 31)) * 10 ** 9) + 250000000
    assert vol._ts(ns.to_bytes(8, "big"), True) == pytest.approx(1700000000.25)
    assert vol._ts(b"\xff" * 8, False) is None        # date négative : écartée
    assert vol._ts(b"\xff" * 8, True) is None


def test_decode_extent_et_noms():
    v = (1 << 127) | (7 << 73) | (0x1234 << 21) | 9
    assert fs_xfs.XfsVolume._decode_extent(v.to_bytes(16, "big")) == (7, 0x1234, 9, True)
    assert fs_xfs._clean_name(b"ok.txt") == "ok.txt"
    for bad in (b"", b".", b"..", b"a/b", b"a\x00b", b"a\nb", b"x" * 256):
        assert fs_xfs._clean_name(bad) is None
    assert fs_xfs._clean_name("é.txt".encode()) == "é.txt"
    assert fs_xfs.looks_like_xfs(b"XFSB" + bytes(508)) and not fs_xfs.looks_like_xfs(b"XFSB")


def test_superbloc_invalide():
    data = bytearray(sample()[0].build())
    for off, val in ((4, 3000), (84, 0), (104, 100), (124, 3), (100, 3)):
        bad = bytearray(data)
        bad[off:off + 4 if off in (4, 84) else off + 2] = (val.to_bytes(4 if off in (4, 84) else 2, "big"))
        why = []
        assert fs_undelete.open_volume(MemReader(bytes(bad)), 0, Issues("T"), why) is None, off
        assert why, off
    with pytest.raises(ValueError):
        fs_xfs.XfsVolume(MemReader(bytes(512)))


# ───────────────────────── répertoires ─────────────────────────

@pytest.mark.parametrize("fmt", ["sf", "block", "leaf", "auto"])
@pytest.mark.parametrize("dirblklog", [0, 2])
@pytest.mark.parametrize("v5", [True, False])
def test_formats_de_repertoire(fmt, dirblklog, v5):
    n = 4 if fmt == "sf" else 40
    im = synth_xfs.XfsImage(v5=v5, dirblklog=dirblklog, agblocks=512)
    im.mkdir("d", fmt=fmt)
    exp = {}
    for i in range(n):
        name = "fichier_%02d_%s.dat" % (i, "x" * (i % 7) * (20 if fmt == "leaf" else 1))
        exp["d/" + name] = im.add_file("d/" + name, rb(100 + i, 100 + i))
    data = im.build()
    vol, issues = open_xfs(data)
    assert vol.dirblklog == dirblklog
    got = by_path(vol, include_live=True)
    assert set(got) == set(exp)
    for p, node in exp.items():
        assert content(data, got[p]) == node.expected
    assert len(issues) == 0, issues.lines()


def test_repertoire_a_feuilles_multi_blocs_avec_bloc_de_feuilles_ignore():
    im = synth_xfs.XfsImage(agblocks=512)
    im.mkdir("big", fmt="leaf")
    for i in range(60):
        im.add_file("big/%s_%d" % ("n" * 200, i), b"x" * 10)
    data = im.build()
    vol, _ = open_xfs(data)
    info = vol.read_inode(im.nodes["big"].ino)
    exts = vol.extents(info)
    assert info["fmt"] == fs_xfs.FMT_EXTENTS and len(exts) > 1 and exts[-1][0] * vol.bs >= fs_xfs.DIR_LEAF_OFFSET
    assert len(by_path(vol, include_live=True)) == 60


@pytest.mark.parametrize("levels", [1, 2])
def test_extents_et_repertoire_en_btree(levels):
    im = synth_xfs.XfsImage(agblocks=512)
    im.mkdir("bt", fmt="leaf", btree=True)
    f = im.add_file("bt/gros.bin", rb(60000, 5), btree=True, levels=levels, fragments=4)
    for i in range(30):
        im.add_file("bt/%s%d" % ("z" * 220, i), b"y" * 5)
    data = im.build()
    vol, issues = open_xfs(data)
    got = by_path(vol, include_live=True)
    assert content(data, got["bt/gros.bin"]) == f.expected
    assert len(got) == 31
    assert len(issues) == 0, issues.lines()
    info = vol.read_inode(f.ino)
    assert info["fmt"] == fs_xfs.FMT_BTREE and len(vol.extents(info)) == 4


def test_extents_fragmentes_trous_et_non_ecrits():
    im = synth_xfs.XfsImage()
    f = im.add_file("frag.bin", rb(5 * 4096 + 100, 7), fragments=3, holes=2, tail=2)
    data = im.build()
    vol, _ = open_xfs(data)
    e = by_path(vol, include_live=True)["frag.bin"]
    assert e["size"] == len(f.expected) == (6 + 2 + 2) * 4096
    assert content(data, e) == f.expected
    assert sum(1 for o, _ in e["runs"] if o is None) >= 2          # trou et extent non écrit rendus en zéros
    assert len([o for o, _ in e["runs"] if o is not None]) == 3    # trois fragments physiques


# ───────────────────────── suppression et récupération ─────────────────────────

@pytest.mark.parametrize("v5", [True, False])
def test_supprime_nom_retrouve_dans_bloc_de_repertoire(v5):
    im = synth_xfs.XfsImage(v5=v5)
    im.mkdir("docs", fmt="block")
    keep = im.add_file("docs/garde.txt", rb(3000, 1))
    gone = im.add_file("docs/Facture 2024.pdf", rb(15000, 2), deleted=True)
    gone2 = im.add_file("docs/notes.txt", rb(4500, 3), deleted=True)      # voisin : zones libres fusionnées
    data = im.build()
    vol, issues = open_xfs(data)
    got = by_path(vol)
    assert set(got) == {"docs/Facture 2024.pdf", "docs/notes.txt"}
    for p, node in (("docs/Facture 2024.pdf", gone), ("docs/notes.txt", gone2)):
        e = got[p]
        assert content(data, e) == node.expected
        assert e["deleted"] is True and e["status"] == "probable"
        assert "espace libéré" in e["note"]
    assert "docs/garde.txt" in by_path(vol, include_live=True)
    assert content(data, by_path(vol, include_live=True)["docs/garde.txt"]) == keep.expected
    assert len(issues) == 0, issues.lines()


def test_supprime_repertoire_court_donne_un_nom_orphelin():
    im = synth_xfs.XfsImage()
    im.mkdir("p", fmt="sf")
    im.add_file("p/vivant.txt", rb(500, 1))
    gone = im.add_file("p/perdu.bin", rb(8000, 2), deleted=True)
    data = im.build()
    vol, _ = open_xfs(data)
    e = by_path(vol)["_Orphelins/fichier_%d" % gone.ino]
    assert content(data, e) == gone.expected and "inconnu" in e["note"]


def test_supprime_dans_un_dossier_supprime_dont_le_nom_reste_dans_la_racine():
    im = synth_xfs.XfsImage()
    im.mkdir("vieux", deleted=True)
    f = im.add_file("vieux/lettre.odt", rb(6000, 4), deleted=True, name_kept=True)
    data = im.build()
    vol, _ = open_xfs(data)
    e = by_path(vol)["vieux/lettre.odt"]
    assert content(data, e) == f.expected and e["note"]


def test_supprime_dans_un_dossier_supprime():
    im = synth_xfs.XfsImage()
    im.root.opts = {"fmt": "sf"}
    im.mkdir("vieux", deleted=True)
    f = im.add_file("vieux/lettre.odt", rb(6000, 4), deleted=True, name_kept=True)
    data = im.build()
    vol, _ = open_xfs(data)
    got = by_path(vol)
    assert list(got) == ["dossier_%d/lettre.odt" % im.nodes["vieux"].ino]     # nom perdu, emplacement (..) connu
    e = list(got.values())[0]
    assert content(data, e) == f.expected and "répertoire supprimé" in e["note"]


def test_supprime_avec_dossier_retrouve_dans_le_dossier_vivant():
    im = synth_xfs.XfsImage()
    im.mkdir("a", fmt="block", deleted=False)
    im.mkdir("a/b", fmt="block")
    im.add_file("a/b/x.dat", rb(2222, 9), deleted=True)
    data = im.build()
    vol, _ = open_xfs(data)
    assert list(by_path(vol)) == ["a/b/x.dat"]


def test_noyau_linux_vide_les_extents_non_recuperable():
    im = synth_xfs.XfsImage()
    im.mkdir("d", fmt="block")
    im.add_file("d/vide.bin", rb(4000, 1), deleted=True, wipe=True)
    vol, _ = open_xfs(im.build())
    assert by_path(vol) == {}


def test_blocs_reattribues_donnent_ecrase():
    im = synth_xfs.XfsImage()
    im.mkdir("d", fmt="block")
    im.add_file("d/ecrase.bin", rb(9000, 1), deleted=True, reuse=True)
    im.add_file("d/libre.bin", rb(9000, 2), deleted=True)
    vol, _ = open_xfs(im.build())
    got = by_path(vol)
    assert got["d/ecrase.bin"]["status"] == "écrasé ?"
    assert "réattribués" in got["d/ecrase.bin"]["note"]
    assert got["d/libre.bin"]["status"] == "probable"


def test_dans_un_autre_groupe_d_allocation():
    im = synth_xfs.XfsImage(agcount=3)
    im.mkdir("g", fmt="block", ag=2)
    f = im.add_file("g/ag2.bin", rb(7000, 3), ag=2, deleted=True)
    g = im.add_file("g/vivant.bin", rb(3000, 4), ag=1)
    data = im.build()
    vol, _ = open_xfs(data)
    assert f.ino >> vol.inoshift == 2
    assert content(data, by_path(vol)["g/ag2.bin"]) == f.expected
    assert content(data, by_path(vol, include_live=True)["g/vivant.bin"]) == g.expected


def test_arbres_de_groupe_sur_deux_niveaux():
    im = synth_xfs.XfsImage(agblocks=1024, tree_split=2)
    im.mkdir("d", fmt="block")
    # 80 inodes : deux clusters d'inodes, de nombreuses zones libres (fichiers fragmentés supprimés)
    for i in range(70):
        im.add_file("d/f%d.bin" % i, rb(200 + i, i), deleted=(i % 10 == 0))
    data = im.build()
    vol, issues = open_xfs(data)
    assert len(by_path(vol)) == 7
    assert len(by_path(vol, include_live=True)) == 70
    assert len(issues) == 0, issues.lines()


def test_arbre_d_inodes_abime_sondage_de_secours():
    im = synth_xfs.XfsImage()
    im.mkdir("d", fmt="block")
    f = im.add_file("d/perdu.bin", rb(5000, 1), deleted=True)
    im.add_file("d/vivant.bin", rb(900, 2))
    data = bytearray(im.build())
    agi = 2 * 512
    data[agi + 20:agi + 24] = struct.pack(">I", 99)               # racine de l'inobt hors du groupe
    vol, issues = open_xfs(bytes(data))
    got = by_path(vol)
    assert content(bytes(data), got["d/perdu.bin"]) == f.expected
    assert "inobt" in issues and "arbre d'inodes illisible" in str(issues.lines())
    assert "d/vivant.bin" not in got
    assert "d/vivant.bin" in by_path(vol, include_live=True)


def test_bnobt_abime_statut_non_verifie():
    im = synth_xfs.XfsImage()
    im.mkdir("d", fmt="block")
    im.add_file("d/x.bin", rb(5000, 1), deleted=True)
    data = bytearray(im.build())
    data[512 + 16:512 + 20] = struct.pack(">I", 0)                # racine du bnobt invalide
    vol, issues = open_xfs(bytes(data))
    e = by_path(vol)["d/x.bin"]
    assert e["status"] == "probable" and "non vérifiée" in e["note"] and "bnobt" in issues


def test_taille_aberrante_limitee_aux_extents():
    im = synth_xfs.XfsImage()
    im.mkdir("d", fmt="block")
    f = im.add_file("d/gros.bin", rb(5000, 1), deleted=True)
    data = bytearray(im.build())
    ino = vol_inode_offset(data, f.ino)
    data[ino + 56:ino + 64] = struct.pack(">Q", 1 << 50)
    vol, issues = open_xfs(bytes(data))
    e = by_path(vol)["d/gros.bin"]
    assert e["size"] == 8192 and "aberrante" in e["note"] and "taille" in issues


def vol_inode_offset(data, ino):
    vol = fs_xfs.XfsVolume(MemReader(bytes(data)))
    return vol._ino_abs(ino)


def test_inode_d_un_autre_numero_ecarte():
    im = synth_xfs.XfsImage()
    f = im.add_file("a.bin", rb(300, 1))
    data = bytearray(im.build())
    o = vol_inode_offset(data, f.ino)
    vol = fs_xfs.XfsVolume(MemReader(bytes(data)))
    assert vol.parse_inode(bytes(data[o:o + vol.isize]), f.ino)["size"] == 300
    assert vol.parse_inode(bytes(data[o:o + vol.isize]), f.ino + 1) is None      # di_ino différent
    assert vol.parse_inode(b"XX" + bytes(data[o + 2:o + vol.isize]), f.ino) is None
    assert vol.parse_inode(bytes(data[o:o + 10]), f.ino) is None


def test_chemin_cycle_et_orphelins():
    vol, _ = open_xfs(sample()[0].build())
    links = {10: (0, 11, "a"), 11: (0, 10, "b")}
    assert vol._path_of(10, links, {}, set(), vol.rootino)[0].startswith("_Orphelins/inode_")
    links = {20: (0, vol.rootino, "ok.txt")}
    assert vol._path_of(20, links, {}, set(), vol.rootino) == ("ok.txt", 0)
    assert vol._path_of(30, {}, {}, set(), vol.rootino)[0] == "_Orphelins/fichier_30"


def test_noms_perdus_dans_une_zone_libre():
    vol, _ = open_xfs(sample()[0].build())
    esz = 24
    buf = bytearray(64)
    buf[0:2] = b"\xff\xff"
    struct.pack_into(">H", buf, 2, 64)
    struct.pack_into(">I", buf, 4, 77)                            # numéro d'inode, 4 octets de poids faible
    buf[8] = 5
    buf[9:14] = b"a.txt"
    struct.pack_into(">H", buf, esz - 2, 0)
    out = []
    vol._stale_names(bytes(buf), 0, 64, out)
    assert out[0] == (b"a.txt", 77)
    out = []
    vol._stale_names(bytes(64), 0, 64, out)
    assert out == []


# ───────────────────────── extraction et intégration ─────────────────────────

def test_extraction_via_recover_noms_dossiers_et_dates():
    im = synth_xfs.XfsImage()
    im.mkdir("docs", fmt="block")
    f = im.add_file("docs/devis.ods", rb(12000, 8), deleted=True, mtime=1650000000)
    data = im.build()
    out = tempfile.mkdtemp()
    res = fs_undelete.recover(MemReader(data), [(0, "partition1")], out)
    assert len(res) == 1 and res[0]["path"] == "docs/devis.ods" and res[0]["fs"] == "XFS"
    dest = os.path.join(out, "partition1_XFS", "docs", "devis.ods")
    assert open(dest, "rb").read() == f.expected
    assert abs(os.path.getmtime(dest) - 1650000000) < 1


def test_methode_extract_et_list_files():
    im, files = sample()
    data = im.build()
    vol, _ = open_xfs(data)
    ents = vol.list_files()
    assert len(ents) == 3
    e = [x for x in ents if x["path"] == "lisez-moi.md"][0]
    dest = os.path.join(tempfile.mkdtemp(), "x", "lisez-moi.md")
    assert vol.extract(e, dest) == 700
    assert open(dest, "rb").read() == files["lisez-moi.md"].expected
    assert len(vol.list_files(limit=2)) == 2
    assert vol.walk(include_live=True, stop=lambda: True) == []


def test_detection_des_partitions():
    im, _ = sample()
    vol = im.build()
    disk = bytearray(1024 * 1024) + bytearray(vol)
    disk[0:512] = synth.mbr([(1024 * 1024, len(vol), 0x83)], len(disk))
    tmp = tempfile.mkdtemp()
    p = os.path.join(tmp, "d.img")
    open(p, "wb").write(bytes(disk))
    with partitions.FileReader(p) as r:
        an = partitions.analyze(r)
    assert [x["fs"] for x in an["partitions"]] == ["XFS"]


def _disque_xfs(tmp, deleted_data):
    im = synth_xfs.XfsImage()
    im.mkdir("docs", fmt="block")
    im.add_file("docs/souvenir.jpg", deleted_data, deleted=True)
    vol = im.build()
    disk = bytearray(1024 * 1024) + bytearray(vol)
    disk[0:512] = synth.mbr([(1024 * 1024, len(vol), 0x83)], len(disk))
    p = os.path.join(tmp, "disque.img")
    open(p, "wb").write(bytes(disk))
    return p


def test_integration_run_scan_moteur_integre():
    import mosaik
    tmp = tempfile.mkdtemp()
    data = rb(20000, 5)
    img = _disque_xfs(tmp, data)
    job = mosaik.Job()
    job.running = True
    mosaik.run_scan({"source": img, "out": os.path.join(tmp, "out"), "carve": False, "native": True}, job)
    assert job.phase == "termine", job.log
    found = [f for f in job.files if f["origin"] == "docs/souvenir.jpg"]
    assert found and open(found[0]["path"], "rb").read() == data
    assert "partition1_XFS" in found[0]["path"]


def test_integration_run_scan_complete_The_Sleuth_Kit_pour_xfs(monkeypatch):
    import mosaik
    from mosaik_app import recuperation
    tmp = tempfile.mkdtemp()
    data = rb(20000, 6)
    img = _disque_xfs(tmp, data)
    monkeypatch.setattr(recuperation, "tsk_available", lambda: True)
    monkeypatch.setattr(recuperation, "tsk_recover", lambda *a, **k: 0)
    job = mosaik.Job()
    job.running = True
    mosaik.run_scan({"source": img, "out": os.path.join(tmp, "out"), "carve": False}, job)
    assert job.phase == "termine", job.log
    found = [f for f in job.files if f["origin"] == "docs/souvenir.jpg"]
    assert found and open(found[0]["path"], "rb").read() == data
    assert not os.path.exists(os.path.join(job.out_dir, "partitions.txt"))     # le rapport TSK reste seul


def test_native_recover_avec_kinds_ignore_les_autres_systemes():
    import mosaik
    from mosaik_app import recuperation
    tmp = tempfile.mkdtemp()
    vol, _ = synth.fat16_volume([{"name": "A", "ext": "TXT", "data": rb(3000, 1), "deleted": True}])
    p = os.path.join(tmp, "fat.img")
    open(p, "wb").write(bytes(vol))
    job = mosaik.Job()
    out = os.path.join(tmp, "out")
    os.makedirs(out)
    assert recuperation.native_recover(p, out, job, set(), kinds=("XFS",)) == 0
    assert job.files == []


# ───────────────────────── robustesse ─────────────────────────

def _walk_all(data, **kw):
    r = MemReader(data, **kw)
    issues = Issues(fs_undelete.MODULE)
    vol = fs_undelete.open_volume(r, 0, issues)
    return vol, (within(20, vol.walk, include_live=True) if vol else []), issues


def _robuste_image():
    im = synth_xfs.XfsImage(agblocks=512)
    im.mkdir("a", fmt="block")
    im.mkdir("b", fmt="leaf", btree=True)
    for i in range(12):
        im.add_file("a/f%d" % i, rb(3000, i), deleted=(i % 3 == 0), btree=(i % 4 == 0))
        im.add_file("b/%s%d" % ("q" * 150, i), rb(100, i), fragments=1)
    return im.build()


@pytest.mark.parametrize("cut", [512, 4096, 5 * 4096, 20 * 4096, 40 * 4096, 100 * 4096])
def test_image_tronquee_sans_plantage(cut):
    data = _robuste_image()[:cut]
    vol, ents, issues = _walk_all(data, size=cut)
    for e in ents:
        assert e["size"] >= 0 and all(o is None or o >= 0 for o, _ in e["runs"])


def test_secteurs_illisibles_journalises_sans_plantage():
    data = _robuste_image()
    vol0, _ = open_xfs(data)
    chunk = vol0._ino_abs(vol0.rootino)
    r = MemReader(data, bad=[(chunk, 4096)])
    issues = Issues(fs_undelete.MODULE)
    vol = fs_undelete.open_volume(r, 0, issues)
    within(20, vol.walk, include_live=True)
    assert "illisible" in issues


def test_fuzz_deterministe_aucun_plantage_ni_lecture_demesuree():
    base = bytearray(_robuste_image())
    rnd = random.Random(1234)
    meta = list(range(0, 4 * 4096)) + list(range(8 * 4096, 24 * 4096))
    for k in range(120):
        data = bytearray(base)
        for _ in range(rnd.choice((1, 4, 16, 64))):
            data[rnd.choice(meta)] = rnd.randrange(256)
        try:
            vol, ents, _issues = _walk_all(bytes(data), max_read=8 * 1024 * 1024)
        except HugeRead:
            raise
        for e in ents:
            assert e["size"] >= 0
            assert sum(n for _o, n in e["runs"]) <= max(e["size"], 0) + (1 << 24)


def test_recover_robuste_et_journal():
    data = _robuste_image()
    out = tempfile.mkdtemp()
    log = logger()
    res = within(20, fs_undelete.recover, MemReader(data), [(0, "volume")], out, logger=log)
    assert len(res) == 4
    assert not [l for l in log.lines if "[ERR" in l], log.lines
    assert not warns(log, "UNDEL"), log.lines
