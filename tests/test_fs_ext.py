"""Lecteur ext2/3/4 intégré (turbo/fs_ext.py) sur de vraies images fabriquées par mke2fs / debugfs.

Les images sont créées par e2fsprogs (mke2fs -d remplit le volume sans montage ni droits root) ;
debugfs supprime des fichiers (méthodes 1 et 2) et écrit de vraies transactions jbd2 (jo / jw / jc).
La suppression « façon noyau ext4 » (pointeurs vidés, nom effacé) est simulée en modifiant l'image,
après avoir journalisé les blocs d'avant suppression : c'est la méthode 3 (journal).
Sans e2fsprogs (Windows), ces tests sont ignorés ; les tests sans outil tournent partout.
"""
import os
import random
import shutil
import subprocess
import tempfile

import pytest

from robust import MemReader, HugeRead, logger, within
import synth
from turbo import fs_detect, fs_ext, fs_undelete, partitions
from turbo.dense_logger import Issues


def _tool(name):
    for p in (shutil.which(name), "/usr/sbin/" + name, "/sbin/" + name):
        if p and os.path.exists(p):
            return p
    return None


MKE2FS, DEBUGFS, E2FSCK = _tool("mke2fs"), _tool("debugfs"), _tool("e2fsck")
need_e2fs = pytest.mark.skipif(not (MKE2FS and DEBUGFS), reason="e2fsprogs absent")


def rb(n, seed):
    r = random.Random(seed)
    return bytes(r.getrandbits(8) for _ in range(n))     # randbytes : Python 3.9+


def mkfs(files, kind="ext4", opts=(), size="8M", bs=1024, links=()):
    """Image ext fabriquée par mke2fs -d à partir de {chemin: octets} ; renvoie (chemin de l'image, octets)."""
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, "src")
    os.makedirs(src)
    for p, data in files.items():
        full = os.path.join(src, *p.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        if data is None:
            os.makedirs(full, exist_ok=True)
            continue
        with open(full, "wb") as f:
            f.write(data)
    for p, target in links:
        os.symlink(target, os.path.join(src, *p.split("/")))
    img = os.path.join(tmp, "vol.img")
    cmd = [MKE2FS, "-q", "-F", "-t", kind, "-b", str(bs), "-d", src] + list(opts) + [img, size]
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode:
        pytest.skip("mke2fs refuse %s : %s" % (opts, r.stderr[:120]))
    return img


def debugfs(img, *cmds):
    cf = img + ".cmd"
    with open(cf, "w", encoding="utf-8") as f:
        f.write("\n".join(cmds) + "\n")
    r = subprocess.run([DEBUGFS, "-w", "-n", "-f", cf, img], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert r.returncode == 0, r.stderr
    return r.stdout.decode("utf-8", "replace")


def load(img):
    with open(img, "rb") as f:
        return f.read()


def open_ext(data, **kw):
    r = MemReader(data, **kw)
    issues = Issues(fs_undelete.MODULE)
    vol = fs_undelete.open_volume(r, 0, issues)
    assert vol is not None and vol.kind.startswith("ext")
    return vol, issues


def content(data, e):
    if e.get("data") is not None:
        return e["data"]
    return b"".join(bytes(n) if o is None else data[o:o + n] for o, n in e["runs"])


def by_path(vol, **kw):
    return {e["path"]: e for e in vol.walk(**kw)}


SAMPLE = {"docs/rapport.txt": rb(9000, 1), "docs/Photos été/vacances.jpg": rb(300000, 2),
          "lisez-moi.md": rb(700, 3), "petit.txt": b"bonjour\n", "vide": None}


# ───────────────────────── lecture des fichiers vivants ─────────────────────────

@need_e2fs
@pytest.mark.parametrize("kind,opts,bs", [
    ("ext2", (), 1024), ("ext3", (), 1024), ("ext4", (), 1024), ("ext4", (), 4096),
    ("ext2", ("-I", "128"), 1024), ("ext4", ("-I", "128"), 1024), ("ext4", ("-O", "^64bit"), 1024),
    ("ext4", ("-O", "^flex_bg"), 1024), ("ext4", ("-O", "meta_bg,^resize_inode"), 1024),
    ("ext4", ("-O", "inline_data"), 1024), ("ext4", ("-I", "1024"), 4096), ("ext3", ("-I", "128"), 4096),
    ("ext4", ("-O", "^metadata_csum,uninit_bg"), 1024), ("ext4", ("-g", "1024", "-N", "4096"), 1024),
])
def test_liste_et_contenu_des_fichiers_vivants(kind, opts, bs):
    img = mkfs(SAMPLE, kind, opts, size="16M", bs=bs, links=[("lien", "docs/rapport.txt")])
    data = load(img)
    vol, issues = open_ext(data)
    assert vol.kind == kind
    ents = by_path(vol, include_live=True)
    assert vol.walk() == []                                       # rien de supprimé
    for p, d in SAMPLE.items():
        if d is None:
            continue
        e = ents[p]
        assert e["status"] == "intact" and not e["deleted"] and e["size"] == len(d)
        assert content(data, e) == d, p
        assert e["mtime"] and e["atime"] and e["ctime"]
        if "-I" not in opts or opts[opts.index("-I") + 1] != "128":
            assert e["crtime"]
    assert ents["lien"]["data"] == b"docs/rapport.txt" and ents["lien"]["symlink"]
    assert not issues.count(), issues.lines()


@need_e2fs
def test_donnees_en_ligne_signalees():
    img = mkfs({"a/petit.txt": b"x" * 100, "a/mini": b"abc"}, "ext4", ("-O", "inline_data", "-I", "512"))
    vol, _ = open_ext(load(img))
    ents = by_path(vol, include_live=True)
    assert ents["a/petit.txt"]["data"] == b"x" * 100 and "en ligne" in ents["a/petit.txt"]["note"]
    assert ents["a/mini"]["data"] == b"abc"


@need_e2fs
def test_repertoire_htree():
    if not E2FSCK:
        pytest.skip("e2fsck absent")
    files = {"gros/fichier_%03d_%s.txt" % (i, "n" * 40): rb(50, i) for i in range(300)}
    img = mkfs(files, "ext4", size="16M")
    subprocess.run([E2FSCK, "-fyD", img], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    data = load(img)
    vol, issues = open_ext(data)
    root = vol.read_inode(2)
    live, _ = vol.dir_listing(root)
    gros = [i for n, i in live if n == b"gros"][0]
    assert vol.read_inode(gros)["flags"] & fs_ext.FL_INDEX            # vraiment indexé
    ents = by_path(vol, include_live=True)
    assert len(ents) == 300 and all(content(data, ents[p]) == d for p, d in files.items())
    assert not issues.count(), issues.lines()


def _fragmente(kind="ext4"):
    files = {"f%d" % i: rb(1000, i) for i in range(40)}
    img = mkfs(files, kind)
    big = rb(30000, 99)
    bf = img + ".big"
    with open(bf, "wb") as f:
        f.write(big)
    debugfs(img, *(["rm f%d" % i for i in range(0, 40, 2)] + ["write %s big" % bf]))
    return img, big


@need_e2fs
def test_arbre_d_extents_sur_deux_niveaux_et_indirections():
    img, big = _fragmente()
    data = load(img)
    vol, _ = open_ext(data)
    info = vol.read_inode([i for n, i in vol.dir_listing(vol.read_inode(2))[0] if n == b"big"][0])
    assert vol._ext_header(info["iblock"])[2] == 1                   # profondeur 1
    assert content(data, by_path(vol, include_live=True)["big"]) == big
    img2, big2 = _fragmente("ext3")
    data2 = load(img2)
    vol2, _ = open_ext(data2)
    assert content(data2, by_path(vol2, include_live=True)["big"]) == big2


@need_e2fs
@pytest.mark.parametrize("opts", [("-O", "orphan_file"), ("-O", "quota")])
def test_inodes_internes_ignores(opts):
    img = mkfs(SAMPLE, "ext4", opts, size="16M")
    vol, _ = open_ext(load(img))
    assert sorted(e["path"] for e in vol.list_files()) == sorted(p for p, d in SAMPLE.items() if d is not None)


def test_inodes_internes_ignores_sans_outil():
    b = _sb(inodes=64)
    for o, ino in ((0xE0, 8), (0x240, 3), (0x280, 12)):
        b[1024 + o:1024 + o + 4] = ino.to_bytes(4, "little")
    b[1024 + 0x26C:1024 + 0x270] = (13).to_bytes(4, "little")
    vol = fs_ext.ExtVolume(MemReader(bytes(b)))
    assert vol.hidden == {8, 3, 12, 13}


@need_e2fs
def test_dates_nanosecondes_et_creation():
    img = mkfs({"a.txt": b"abc"}, "ext4")
    debugfs(img, "sif a.txt mtime 20200102030405", "sif a.txt mtime_extra 2000",
            "sif a.txt crtime 20190101000000", "sif a.txt crtime_extra 4")
    vol, _ = open_ext(load(img))
    e = by_path(vol, include_live=True)["a.txt"]
    assert abs(e["mtime"] - (1577934245 + 500e-9)) < 1e-6
    assert e["crtime"] == 1546300800 + 1e-9


# ───────────────────────── suppression : méthodes 1 et 2 ─────────────────────────

@need_e2fs
@pytest.mark.parametrize("kind", ["ext2", "ext3", "ext4"])
def test_supprime_par_debugfs_nom_et_contenu(kind):
    img = mkfs(SAMPLE, kind, size="16M")
    debugfs(img, "rm docs/rapport.txt", "rm lisez-moi.md")
    data = load(img)
    vol, _ = open_ext(data)
    ents = by_path(vol)
    assert set(ents) == {"docs/rapport.txt", "lisez-moi.md"}
    for p in ents:
        e = ents[p]
        assert e["deleted"] and e["status"] == "probable" and e["dtime"]
        assert content(data, e) == SAMPLE[p]
    assert "espace libéré" in ents["lisez-moi.md"]["note"]


@need_e2fs
def test_supprime_dans_un_dossier_supprime():
    img = mkfs(SAMPLE, "ext4", size="16M")
    debugfs(img, "rm \"docs/Photos été/vacances.jpg\"", "rmdir \"docs/Photos été\"")
    data = load(img)
    vol, _ = open_ext(data)
    ents = by_path(vol)
    e = ents["docs/Photos été/vacances.jpg"]
    assert content(data, e) == SAMPLE["docs/Photos été/vacances.jpg"]
    assert "répertoire supprimé" in e["note"]


@need_e2fs
def test_supprime_sans_nom_va_dans_orphelins():
    img = mkfs(SAMPLE, "ext2")
    debugfs(img, "rm petit.txt")
    data = bytearray(load(img))
    vol, _ = open_ext(bytes(data))
    root = vol.read_inode(2)
    blocks = []
    vol.dir_listing(root, blocks_out=blocks)
    for b in blocks:                                    # nom effacé (noyau récent)
        o = data.find(b"petit.txt", b * vol.bs, (b + 1) * vol.bs)
        if o >= 0:
            data[o - 8:o + 9] = bytes(17)
    vol, _ = open_ext(bytes(data))
    ents = vol.walk()
    assert len(ents) == 1 and ents[0]["path"].startswith("_Orphelins/fichier_")
    assert content(bytes(data), ents[0]) == b"bonjour\n" and "inconnus" in ents[0]["note"]


@need_e2fs
def test_blocs_reattribues_donnent_ecrase():
    img = mkfs(SAMPLE, "ext4", size="16M")
    out = debugfs(img, "bmap docs/rapport.txt 0")
    blk = int(out.strip().split()[-1])
    debugfs(img, "rm docs/rapport.txt", "setb %d" % blk)
    vol, _ = open_ext(load(img))
    e = by_path(vol)["docs/rapport.txt"]
    assert e["status"] == "écrasé ?" and "réattribués" in e["note"]


# ───────────────────────── suppression façon noyau : méthode 3 (journal) ─────────────────────────

def _bloc_inode(vol, ino):
    g, i = divmod(ino - 1, vol.ipg)
    return vol._gd(g)["itable"] + i * vol.isize // vol.bs


def _ino(vol, path):
    cur = 2
    for part in path.split("/"):
        cur = [i for n, i in vol.dir_listing(vol.read_inode(cur))[0] if n == part.encode()][0]
    return cur


def kernel_delete(img, path, wipe_name=True, csum=True, extra_blocks=()):
    """Supprime `path` comme le noyau ext4 : les blocs d'avant (table d'inodes, répertoire, arbre) sont
    journalisés, puis l'inode est vidé (pointeurs, taille) et, si wipe_name, le nom est effacé."""
    data = load(img)
    vol, _ = open_ext(data)
    ino = _ino(vol, path)
    parent = _ino(vol, path.rpartition("/")[0]) if "/" in path else 2
    info = vol.read_inode(ino)
    dblocks = []
    vol.dir_listing(vol.read_inode(parent), blocks_out=dblocks)
    name = path.rpartition("/")[2].encode()
    dblk = [b for b in dblocks if data.find(name, b * vol.bs, (b + 1) * vol.bs) >= 0][0]
    meta = [_bloc_inode(vol, ino), dblk] + list(extra_blocks)
    cmds = ["jo -c" if csum else "jo"]
    for k, b in enumerate(meta):
        f = "%s.j%d" % (img, k)
        with open(f, "wb") as fh:
            fh.write(data[b * vol.bs:(b + 1) * vol.bs])
        cmds.append("jw -b %d %s" % (b, f))
    cmds.append("jc")
    exts, _ = vol.block_map(info, False)
    debugfs(img, "rm \"%s\"" % path)
    debugfs(img, *cmds)
    d = bytearray(load(img))
    at = vol._ino_abs(ino)
    d[at + 4:at + 8] = bytes(4)                         # taille
    d[at + 108:at + 112] = bytes(4)
    d[at + 40:at + 100] = bytes(60)                     # pointeurs / arbre vidés
    if info["flags"] & fs_ext.FL_EXTENTS:
        d[at + 40:at + 52] = bytes.fromhex("0af3000004000000") + bytes(4)
    for b in extra_blocks:                              # feuilles d'extents vidées sur le disque
        d[b * vol.bs + 2:b * vol.bs + 4] = bytes(2)
    if wipe_name:
        o = bytes(d).find(name, dblk * vol.bs, (dblk + 1) * vol.bs)
        d[o - 8:o + len(name)] = bytes(8 + len(name))
    with open(img, "wb") as f:
        f.write(bytes(d))
    return exts


@need_e2fs
@pytest.mark.parametrize("kind,opts,csum", [("ext4", (), True), ("ext4", (), False), ("ext3", (), False),
                                            ("ext4", ("-O", "^64bit,^metadata_csum"), False),
                                            ("ext4", ("-I", "128"), True)])
def test_journal_rend_l_inode_d_avant_suppression(kind, opts, csum):
    img = mkfs(SAMPLE, kind, opts, size="16M")
    kernel_delete(img, "docs/rapport.txt", csum=csum)
    data = load(img)
    vol, _ = open_ext(data)
    assert vol.usable(vol.read_inode(_ino_brut(vol, "docs/rapport.txt"))) is False
    ents = by_path(vol)
    e = ents["docs/rapport.txt"]                          # nom retrouvé dans la copie journalisée du répertoire
    assert e["deleted"] and e["status"] == "probable" and "journal" in e["note"]
    assert e["size"] == 9000 and content(data, e) == SAMPLE["docs/rapport.txt"]
    assert e["mtime"]


def _ino_brut(vol, path):
    """Numéro d'inode d'après les copies du journal (le nom n'est plus sur le disque)."""
    for blk in vol._journal_index():
        if vol._block_owner_itable(blk) is None:
            for _s, buf in vol.journal_copies(blk):
                live, stale = [], []
                if vol.parse_dir_block(buf, live, stale, strict=True):
                    for n, i in live + stale:
                        if n == path.rpartition("/")[2].encode():
                            return i
    raise AssertionError("absent du journal")


@need_e2fs
def test_journal_sans_nom_journalise_va_dans_orphelins_et_bitmap_verifiee():
    img = mkfs(SAMPLE, "ext4", size="16M")
    exts = kernel_delete(img, "lisez-moi.md")
    d = load(img)
    vol, _ = open_ext(d)
    e = by_path(vol)["lisez-moi.md"]
    assert content(d, e) == SAMPLE["lisez-moi.md"]
    debugfs(img, "setb %d" % exts[0][1])                  # bloc réattribué depuis
    vol, _ = open_ext(load(img))
    assert by_path(vol)["lisez-moi.md"]["status"] == "écrasé ?"


@need_e2fs
def test_journal_arbre_d_extents_vide_relu_dans_le_journal():
    img, big = _fragmente()
    vol, _ = open_ext(load(img))
    info = vol.read_inode(_ino(vol, "big"))
    leaf = int.from_bytes(info["iblock"][16:20], "little")
    kernel_delete(img, "big", wipe_name=False, extra_blocks=(leaf,))
    data = load(img)
    vol, _ = open_ext(data)
    e = by_path(vol)["big"]
    assert content(data, e) == big and "bloc d'extents relu dans le journal" in e["note"]


@need_e2fs
def test_inode_reutilise_ancienne_version_dans_orphelins():
    img = mkfs({"a.txt": rb(5000, 7)}, "ext4")
    kernel_delete(img, "a.txt")
    f = img + ".neuf"
    with open(f, "wb") as fh:
        fh.write(b"nouveau")
    debugfs(img, "write %s b.txt" % f, "sif b.txt generation 4242")
    data = load(img)
    vol, _ = open_ext(data)
    ents = by_path(vol, include_live=True)
    assert content(data, ents["b.txt"]) == b"nouveau"
    old = [e for p, e in ents.items() if p.endswith("_ancien")]   # même numéro d'inode réutilisé
    assert len(old) == 1 and "réutilisé" in old[0]["note"] and old[0]["size"] == 5000
    assert old[0]["status"] == "écrasé ?"                  # son premier bloc a servi au nouveau fichier
    assert content(data, old[0])[1024:] == rb(5000, 7)[1024:]


@need_e2fs
def test_echappement_du_journal():
    img = mkfs({"a.txt": b"abc"}, "ext4")
    blk = rb(1024, 5)
    blk = fs_ext.JBD2_MAGIC.to_bytes(4, "big") + blk[4:]
    f = img + ".esc"
    with open(f, "wb") as fh:
        fh.write(blk)
    debugfs(img, "jo -c", "jw -b 3000 %s" % f, "jc")
    vol, _ = open_ext(load(img))
    assert vol.journal_copies(3000)[0][1] == blk


# ───────────────────────── intégration ─────────────────────────

@need_e2fs
def test_recover_et_fs_detect():
    img = mkfs(SAMPLE, "ext4", size="16M")
    kernel_delete(img, "docs/rapport.txt")
    data = load(img)
    out = tempfile.mkdtemp()
    res = fs_undelete.recover(MemReader(data), [(0, "partition1")], out)
    assert [r["path"] for r in res] == ["docs/rapport.txt"]
    dest = os.path.join(out, "partition1_ext4", "docs", "rapport.txt")
    with open(dest, "rb") as f:
        assert f.read() == SAMPLE["docs/rapport.txt"]
    r = fs_detect.detect(img)
    assert r["cle"] == "ext4" and r["lecture_noms"]
    v = fs_detect.ouvrir_volume(r, img)
    try:
        assert {x["nom"] for x in v.lister("/")} >= {"docs", "lisez-moi.md", "_supprimes"}
        assert v.lire("/lisez-moi.md") == SAMPLE["lisez-moi.md"]
    finally:
        v.fermer()


@need_e2fs
def test_methode_extract_et_list_files():
    img = mkfs(SAMPLE, "ext3")
    data = load(img)
    vol, _ = open_ext(data)
    e = [x for x in vol.list_files() if x["path"] == "docs/rapport.txt"][0]
    dest = os.path.join(tempfile.mkdtemp(), "x", "r.txt")
    assert vol.extract(e, dest) == 9000
    with open(dest, "rb") as f:
        assert f.read() == SAMPLE["docs/rapport.txt"]
    assert len(vol.list_files(limit=2)) == 2
    assert vol.walk(include_live=True, stop=lambda: True) == []


@need_e2fs
def test_integration_run_scan_moteur_integre():
    import mosaik
    img = mkfs(SAMPLE, "ext4", size="16M")
    kernel_delete(img, "docs/rapport.txt")
    vol = load(img)
    tmp = tempfile.mkdtemp()
    disk = bytearray(1024 * 1024) + bytearray(vol)
    disk[0:512] = synth.mbr([(1024 * 1024, len(vol), 0x83)], len(disk))
    p = os.path.join(tmp, "disque.img")
    with open(p, "wb") as f:
        f.write(bytes(disk))
    with partitions.FileReader(p) as r:
        assert [x["fs"] for x in partitions.analyze(r)["partitions"]][0].startswith("ext")
    job = mosaik.Job()
    job.running = True
    mosaik.run_scan({"source": p, "out": os.path.join(tmp, "out"), "carve": False, "native": True}, job)
    assert job.phase == "termine", job.log
    found = [f for f in job.files if f["origin"] == "docs/rapport.txt"]
    assert found and "partition1_ext4" in found[0]["path"]
    with open(found[0]["path"], "rb") as f:
        assert f.read() == SAMPLE["docs/rapport.txt"]


# ───────────────────────── sans outil : superbloc, détails ─────────────────────────

def _sb(**kw):
    b = bytearray(64 * 1024)
    sb = bytearray(1024)
    vals = {"inodes": 64, "blocks": 64, "first": 1, "log": 0, "bpg": 8192, "ipg": 64, "rev": 1, "isize": 128}
    vals.update(kw)
    for off, key in ((0, "inodes"), (4, "blocks"), (20, "first"), (24, "log"), (32, "bpg"), (40, "ipg"),
                     (76, "rev")):
        sb[off:off + 4] = vals[key].to_bytes(4, "little")
    sb[56:58] = (0xEF53).to_bytes(2, "little")
    sb[88:90] = vals["isize"].to_bytes(2, "little")
    b[1024:2048] = sb
    gd = bytearray(32)
    gd[0:4], gd[4:8], gd[8:12] = (3).to_bytes(4, "little"), (4).to_bytes(4, "little"), (5).to_bytes(4, "little")
    b[2048:2080] = gd
    return b


@pytest.mark.parametrize("bad", [{"log": 9}, {"bpg": 0}, {"isize": 100}, {"isize": 4096}, {"blocks": 1},
                                 {"inodes": 1 << 30}, {"ipg": 1 << 20}])
def test_superbloc_invalide(bad):
    why = []
    assert fs_undelete.open_volume(MemReader(bytes(_sb(**bad))), 0, Issues("T"), why) is None
    assert why or not fs_ext.probe(MemReader(bytes(_sb(**bad))))


def test_volume_minimal_construit_a_la_main():
    vol = fs_undelete.open_volume(MemReader(bytes(_sb())), 0)
    assert vol.kind == "ext2" and vol.walk(include_live=True) == []


def test_rec_len_64k_et_dates():
    vol = fs_ext.ExtVolume(MemReader(bytes(_sb())))
    vol.bs = 65536
    assert vol._rec_len(0) == 65536 and vol._rec_len(65535) == 65536 and vol._rec_len(12) == 12
    assert fs_ext._ts(0, None) is None and fs_ext._ts(10, 4 << 2) == 10 + 4e-9
    assert fs_ext._ts(0x7FFFFFFF, 1) == 0x7FFFFFFF + (1 << 32)


def test_noms_effaces_dans_l_espace_libre():
    vol = fs_ext.ExtVolume(MemReader(bytes(_sb())))
    blk = bytearray(1024)
    blk[0:4], blk[4:6], blk[6], blk[7] = (12).to_bytes(4, "little"), (1024).to_bytes(2, "little"), 1, 1
    blk[8:9] = b"a"
    q = 12
    blk[q:q + 4], blk[q + 4:q + 6], blk[q + 6], blk[q + 7] = (13).to_bytes(4, "little"), (16).to_bytes(2, "little"), 5, 1
    blk[q + 8:q + 13] = b"perdu"
    live, stale = [], []
    vol.filetype = True
    assert vol.parse_dir_block(bytes(blk), live, stale)
    assert live == [(b"a", 12)] and stale == [(b"perdu", 13)]
    assert not vol.parse_dir_block(b"\xff" * 1024, [], [], strict=True)


# ───────────────────────── robustesse ─────────────────────────

_ROBUSTE = []


def _robuste_image():
    if not _ROBUSTE:
        img = mkfs(SAMPLE, "ext4", size="4M")
        kernel_delete(img, "docs/rapport.txt")
        debugfs(img, "rm lisez-moi.md")
        _ROBUSTE.append(load(img))
    return _ROBUSTE[0]


def _walk_all(data, **kw):
    r = MemReader(data, **kw)
    issues = Issues(fs_undelete.MODULE)
    vol = fs_undelete.open_volume(r, 0, issues)
    return vol, (within(30, vol.walk, include_live=True) if vol else []), issues


@need_e2fs
@pytest.mark.parametrize("cut", [1024, 2048, 4096, 64 * 1024, 300 * 1024, 1024 * 1024])
def test_image_tronquee_sans_plantage(cut):
    data = _robuste_image()[:cut]
    _vol, ents, _issues = _walk_all(data, size=cut)
    for e in ents:
        assert e["size"] >= 0 and all(o is None or o >= 0 for o, _ in e["runs"])


@need_e2fs
def test_secteurs_illisibles_journalises_sans_plantage():
    data = _robuste_image()
    vol0, _ = open_ext(data)
    it = vol0._gd(0)["itable"] * vol0.bs
    r = MemReader(data, bad=[(it, 4096)])
    issues = Issues(fs_undelete.MODULE)
    vol = fs_undelete.open_volume(r, 0, issues)
    within(30, vol.walk, include_live=True)
    assert "illisible" in issues


@need_e2fs
def test_fuzz_deterministe_aucun_plantage_ni_lecture_demesuree():
    base = bytearray(_robuste_image())
    vol0, _ = open_ext(bytes(base))
    it = vol0._gd(0)["itable"]
    meta = list(range(1024, 4 * 1024)) + list(range(it * 1024, (it + 64) * 1024))
    jn = vol0.block_map(vol0.read_inode(8), False)[0][0][1]
    meta += list(range(jn * 1024, (jn + 8) * 1024))
    rnd = random.Random(1234)
    for _k in range(150):
        data = bytearray(base)
        for _ in range(rnd.choice((1, 4, 16, 64))):
            data[rnd.choice(meta)] = rnd.randrange(256)
        try:
            _vol, ents, _issues = _walk_all(bytes(data), max_read=8 * 1024 * 1024)
        except HugeRead:
            raise
        for e in ents:
            assert e["size"] >= 0
            assert sum(n for _o, n in e["runs"]) <= max(e["size"], 0) + (1 << 24)


@need_e2fs
def test_recover_robuste_et_journal():
    data = _robuste_image()
    out = tempfile.mkdtemp()
    log = logger()
    res = within(30, fs_undelete.recover, MemReader(data), [(0, "volume")], out, logger=log)
    assert sorted(r["path"] for r in res) == ["docs/rapport.txt", "lisez-moi.md"]
    assert not [line for line in log.lines if "[ERR" in line], log.lines
