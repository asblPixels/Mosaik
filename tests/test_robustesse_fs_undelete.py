"""Robustesse de turbo/fs_undelete.py sur des volumes abîmés (FAT12/16/32, exFAT, NTFS).

Images tronquées, structures corrompues, secteurs illisibles et petit fuzzing déterministe :
aucun plantage, aucune boucle infinie, aucune lecture démesurée ; ce qui reste valide est
récupéré et les anomalies sont journalisées en WARN, agrégées par type.
"""
import functools
import os
import random
import struct
import tempfile

import pytest

from robust import MB, HugeRead, MemReader, files_under, logger, rand_bytes, warns, within
import synth
from turbo import fs_undelete as fu
from turbo.dense_logger import Issues


# ───────────────────────────── volumes de référence ─────────────────────────────

def _fat_files():
    return [
        {"name": "PHOTO~1", "ext": "JPG", "long": "Photo de vacances.jpg", "data": rand_bytes(3000, 1), "deleted": True},
        {"name": "GARDE", "ext": "TXT", "data": rand_bytes(1500, 2)},
        {"name": "RAPPOR~1", "ext": "PDF", "long": "Rapport.pdf", "data": rand_bytes(5000, 3), "deleted": True,
         "dir": "Docs"},
        {"name": "VIVANT", "ext": "BIN", "data": rand_bytes(4000, 4), "dir": "Docs"},
        {"name": "NOTES", "ext": "TXT", "data": rand_bytes(700, 5), "deleted": True},
    ]


@functools.lru_cache(maxsize=None)
def fat(bits):
    return synth.fat_volume(_fat_files(), bits=bits)


@functools.lru_cache(maxsize=None)
def exfat():
    return synth.exfat_volume([{"name": "Vidéo.mp4", "data": rand_bytes(50000, 6), "deleted": True},
                               {"name": "présent.txt", "data": rand_bytes(1000, 7)},
                               {"name": "court.txt", "data": rand_bytes(300, 8), "deleted": True}])


@functools.lru_cache(maxsize=None)
def ntfs(mirror=False):
    return synth.ntfs_volume([
        {"name": "lettre.txt", "data": rand_bytes(9000, 9), "deleted": True},
        {"name": "petit.txt", "data": b"bonjour " * 20, "deleted": True, "resident": True},
        {"name": "film.bin", "data": rand_bytes(40000, 10), "deleted": True, "fragmented": True, "dir": "Vidéos"},
        {"name": "compta.xls", "data": rand_bytes(12000, 11), "deleted": True},
    ], mirror=mirror)


def _walk(data, **kw):
    r = MemReader(data, **{k: v for k, v in kw.items() if k in ("bad", "size", "max_read")})
    issues = Issues(fu.MODULE)
    vol = fu.open_volume(r, 0, issues)
    ents = within(10, vol.walk, include_live=True) if vol else []
    return vol, ents, issues, r


def _content(data, e):
    if e.get("data") is not None:
        return e["data"]
    return b"".join(bytes(n) if o is None else data[o:o + n] for o, n in e["runs"])


def _check_sane(ents, reader_size, vol_size=None):
    """Invariants : fragments bornés, tailles positives, chemins exploitables."""
    for e in ents:
        assert e["size"] >= 0, e
        assert isinstance(e["path"], str), e
        for off, ln in e.get("runs") or []:
            assert ln >= 0, e
            assert off is None or off >= 0, e
        total = sum(n for _o, n in e.get("runs") or [])
        assert total <= max(e["size"], 0) + 4 * MB, e


def _recover(data, **kw):
    out = tempfile.mkdtemp()
    log = logger()
    r = MemReader(data, **kw)
    res = within(20, fu.recover, r, [(0, "volume")], out, logger=log)
    return res, out, log


# ───────────────────────────── FAT12 / FAT16 / FAT32 ─────────────────────────────

@pytest.mark.parametrize("bits", [12, 16, 32])
def test_fat_reference_intacte(bits):
    data, exp = fat(bits)
    vol, ents, issues, _r = _walk(data)
    assert vol.kind == "FAT%d" % bits
    got = {e["path"]: _content(data, e)[:e["size"]] for e in ents}
    assert got["Photo de vacances.jpg"] == exp["Photo de vacances.jpg"]
    assert got["Docs/Rapport.pdf"] == exp["Docs/Rapport.pdf"]
    assert got["Docs/VIVANT.BIN"] == exp["Docs/VIVANT"]
    assert len(issues) == 0, issues.lines()


@pytest.mark.parametrize("bits", [12, 16, 32])
def test_fat_tronquee_au_milieu_de_la_fat(bits):
    data, _ = fat(bits)
    lay = synth.fat_layout(data)
    cut = data[:lay["fat"] + lay["fatsz"] // 2]
    res, out, log = _recover(cut)
    w = warns(log, "UNDEL")
    assert w and any("tronqué" in l for l in w), log.lines
    assert not [l for l in log.lines if "[ERR" in l], log.lines


@pytest.mark.parametrize("bits", [12, 16, 32])
def test_fat_tronquee_dans_une_entree_de_repertoire(bits):
    data, exp = fat(bits)
    lay = synth.fat_layout(data)
    # dossier « Docs » : dernier cluster écrit ; on coupe au milieu de sa 3e entrée
    docs = data.rfind(b".          ")
    assert docs > lay["data"]
    cut = data[:docs + 2 * 32 + 16]
    vol, ents, issues, _r = _walk(cut)
    got = {e["path"]: _content(cut, e)[:e["size"]] for e in ents}
    # ce qui est avant la coupure est intact
    assert got["Photo de vacances.jpg"] == exp["Photo de vacances.jpg"]
    assert "tronque" in issues


@pytest.mark.parametrize("bits", [12, 16, 32])
def test_fat_chaine_cyclique_et_hors_volume(bits):
    data, exp = fat(bits)
    lay = synth.fat_layout(data)
    vol, ents, _i, _r = _walk(data)
    live = {e["path"]: e for e in ents}
    start = live["Docs/VIVANT.BIN"]["runs"][0][0]
    c = (start - lay["data"]) // lay["cs"] + 2
    g = (live["GARDE.TXT"]["runs"][0][0] - lay["data"]) // lay["cs"] + 2
    b = bytearray(data)
    for copy in (0, 1):
        base = lay["fat"] + copy * lay["fatsz"]
        f = bytearray(b[base:base + lay["fatsz"]])
        synth._fat_set(f, bits, c, c)                           # boucle : c → c
        synth._fat_set(f, bits, g, 0xFF0 if bits == 12 else 0xFFF0 if bits == 16 else 0x0FFFFFF0)
        b[base:base + lay["fatsz"]] = f
    vol, ents, issues, _r = _walk(bytes(b))
    e = {x["path"]: x for x in ents}["Docs/VIVANT.BIN"]
    assert e["status"] == "partiel"
    assert "fat_cycle" in issues and "fat_cassee" in issues, issues.lines()
    _check_sane(ents, len(b))


@pytest.mark.parametrize("bits", [16, 32])
def test_fat_entree_vers_cluster_hors_volume_et_taille_geante(bits):
    data, exp = fat(bits)
    lay = synth.fat_layout(data)
    b = bytearray(data)
    root = lay["root"]
    # entrée « NOTES.TXT » (supprimée) : taille 4 Gio - 1 ; « GARDE » : cluster hors du volume
    i = b.find(b"\xe5OTES   TXT", root)
    struct.pack_into("<I", b, i + 28, 0xFFFFFFFF)
    j = b.find(b"GARDE   TXT", root)
    struct.pack_into("<H", b, j + 26, 0xFFF0)
    struct.pack_into("<H", b, j + 20, 0x0FFF if bits == 32 else 0)
    res, out, log = _recover(bytes(b))
    sizes = files_under(out)
    assert all(s <= len(b) for s in sizes.values()), sizes          # pas de fichier géant
    big = [r for r in res if r["path"].endswith("OTES.TXT")]
    assert big and big[0]["status"] == "partiel"
    assert any("hors du volume" in l for l in warns(log)), log.lines
    photo = [r for r in res if r["path"] == "Photo de vacances.jpg"][0]
    with open(photo["dest"], "rb") as f:
        assert f.read() == exp["Photo de vacances.jpg"]


def test_fat_boot_sector_aberrant_sur_un_disque_de_2_to():
    data, _ = fat(32)
    b = bytearray(data)
    struct.pack_into("<I", b, 32, 0xFFFFFFFF)                   # 2 To annoncés
    struct.pack_into("<I", b, 36, 0x00FFFFFF)                   # FAT de 8 Go
    r = MemReader(bytes(b), size=len(b), max_read=16 * MB)
    vol = fu.open_volume(r, 0, Issues(fu.MODULE))
    assert vol is not None
    within(10, vol.walk, include_live=True)
    assert r.asked < 4 * len(b), r.asked                         # rien de lu au-delà du support


def test_fat32_repertoire_corrompu_geant_sans_boucle_infinie():
    """3 200 entrées supprimées de 4 Gio chacune : le parcours reste borné (budget de clusters)."""
    data, _ = fat(32)
    lay = synth.fat_layout(data)
    b = bytearray(data)
    garbage = b"".join(synth.dir_entry("X%06d" % k, "BIN", 0x20, 3, 0xFFFFFFFF, deleted=True) for k in range(16))
    first = 60000
    for copy in (0, 1):
        base = lay["fat"] + copy * lay["fatsz"]
        f = bytearray(b[base:base + lay["fatsz"]])
        synth._fat_set(f, 32, 2, first)
        for k in range(200):
            synth._fat_set(f, 32, first + k, first + k + 1 if k < 199 else 0x0FFFFFFF)
        b[base:base + lay["fatsz"]] = f
    for c in [2] + list(range(first, first + 200)):
        o = lay["data"] + (c - 2) * lay["cs"]
        b[o:o + len(garbage)] = garbage
    vol, ents, issues, _r = _walk(bytes(b))
    assert len(ents) >= 3200, len(ents)
    assert "budget" in issues, issues.lines()
    _check_sane(ents, len(b))


def test_fat_parametres_nuls_refuses_proprement():
    data, _ = fat(16)
    for off, val, fmt in ((11, 0, "<H"), (13, 3, "<B"), (14, 0, "<H"), (22, 0, "<H"), (19, 5, "<H")):
        b = bytearray(data)
        struct.pack_into(fmt, b, off, val)
        if off == 19:
            struct.pack_into("<I", b, 32, 0)
        why = []
        assert fu.open_volume(MemReader(bytes(b)), 0, Issues(fu.MODULE), why) is None
        assert why, off
    res, out, log = _recover(bytes(b))
    assert res == [] and any("volume ignoré" in l for l in warns(log)), log.lines


def test_fat_noms_invalides_restent_dans_le_dossier_de_sortie():
    files = [{"name": "A", "ext": "TXT", "long": n, "data": rand_bytes(600, k), "deleted": True}
             for k, n in enumerate(["../../evasion.txt", "CON", "nul.txt", "a\x01b:c*?.txt", "x" * 150, " . "])]
    data, _ = synth.fat_volume(files, bits=16)
    res, out, log = _recover(data)
    assert len(res) == len(files), res
    real = os.path.realpath(out)
    for r in res:
        assert os.path.realpath(r["dest"]).startswith(real + os.sep), r["dest"]
        base = os.path.basename(r["dest"])
        assert base.split(".")[0].upper() not in ("CON", "NUL"), base
        assert not set(base) & set('<>:"|?*\x01'), base


@pytest.mark.parametrize("bits", [12, 16, 32])
def test_fat_secteurs_illisibles(bits):
    data, exp = fat(bits)
    lay = synth.fat_layout(data)
    vol, ents, _i, _r = _walk(data)
    photo = {e["path"]: e for e in ents}["Photo de vacances.jpg"]
    bad = [(lay["fat"] + 512, 512),                                 # FAT n°1 : la copie n°2 prend le relais
           (photo["runs"][0][0] + 1024, 512)]                       # un secteur du fichier supprimé
    res, out, log = _recover(data, bad=bad)
    got = {r["path"]: r for r in res}
    with open(got["Docs/Rapport.pdf"]["dest"], "rb") as f:
        assert f.read() == exp["Docs/Rapport.pdf"]
    with open(got["Photo de vacances.jpg"]["dest"], "rb") as f:
        rec = f.read()
    assert len(rec) == len(exp["Photo de vacances.jpg"])           # zone illisible remplacée par des zéros
    w = [l for l in warns(log) if "illisible" in l]
    assert len(w) == 1 and "copie de secours utilisée" in w[0], log.lines


# ───────────────────────────────────── exFAT ─────────────────────────────────────

def test_exfat_tronque_au_milieu_de_la_fat_et_du_tas():
    data, exp = exfat()
    for cut in (24 * 512 + 1000, 32 * 512 + 4096 * 3 + 100, len(data) // 2):
        vol, ents, issues, _r = _walk(data[:cut])
        _check_sane(ents, cut)
    vol, ents, issues, _r = _walk(data[:len(data) // 2])
    got = {e["path"]: _content(data, e)[:e["size"]] for e in ents}
    assert got["Vidéo.mp4"] == exp["Vidéo.mp4"]


def test_exfat_parametres_aberrants():
    data, _ = exfat()
    for off, val in ((108, 255), (109, 40), (108, 3)):
        b = bytearray(data)
        b[off] = val
        why = []
        assert fu.open_volume(MemReader(bytes(b)), 0, None, why) is None and why
    b = bytearray(data)
    struct.pack_into("<I", b, 96, 0xFFFFFF00)                        # racine hors du volume
    assert fu.open_volume(MemReader(bytes(b))) is None


def test_exfat_taille_geante_chaine_cyclique_bitmap_aberrant():
    data, exp = exfat()
    b = bytearray(data)
    root = 32 * 512 + 2 * 4096                                       # cluster 4
    struct.pack_into("<Q", b, root + 20 + 4, 1 << 60)                # bitmap de 1 Eo annoncée
    # fichier « Vidéo.mp4 » : taille 2^60, avec chaîne FAT (pas NoFatChain) qui boucle
    se = root + 32 + 32
    assert b[se] in (0x40, 0xC0)
    struct.pack_into("<Q", b, se + 8, 1 << 60)
    struct.pack_into("<Q", b, se + 24, 1 << 60)
    b[se + 1] = 0x01
    fc = struct.unpack_from("<I", b, se + 20)[0]
    struct.pack_into("<I", b, 24 * 512 + fc * 4, fc)                 # fc → fc
    r = MemReader(bytes(b), max_read=16 * MB)
    issues = Issues(fu.MODULE)
    vol = fu.open_volume(r, 0, issues)
    ents = within(10, vol.walk)
    _check_sane(ents, len(b))
    v = {e["path"]: e for e in ents}["Vidéo.mp4"]
    assert v["status"] == "partiel" and sum(n for _o, n in v["runs"]) <= len(b)
    res, out, log = _recover(bytes(b))
    assert all(s <= len(b) for s in files_under(out).values())


def test_exfat_secteurs_illisibles():
    data, exp = exfat()
    bad = [(24 * 512, 512), (32 * 512 + 5 * 4096 + 512, 512)]        # FAT et données de la vidéo
    res, out, log = _recover(data, bad=bad)
    got = {r["path"]: r for r in res}
    assert "Vidéo.mp4" in got and "court.txt" in got
    with open(got["court.txt"]["dest"], "rb") as f:
        assert f.read() == exp["court.txt"]
    assert any("illisible" in l for l in warns(log)), log.lines


# ───────────────────────────────────── NTFS ──────────────────────────────────────

MFT = synth.NTFS_MFT


def _rec(n):
    return MFT + n * synth.REC


def test_ntfs_tronque_au_milieu_de_la_mft():
    data, exp = ntfs()
    cut = data[:_rec(19) + 300]                                       # coupe dans l'enregistrement 19
    vol, ents, issues, _r = _walk(cut)
    got = {e["path"]: e for e in ents}
    assert got["petit.txt"]["data"] == exp["petit.txt"]              # résident : récupéré
    assert "tronque" in issues


def test_ntfs_fixup_invalide_une_entree_perdue_les_autres_recuperees():
    data, exp = ntfs()
    b = bytearray(data)
    b[_rec(18) + 510] ^= 0xFF                                         # petit.txt : correctif de fin de secteur faux
    b[_rec(20):_rec(20) + 4] = b"BAAD"                                # compta.xls : marqué BAAD
    res, out, log = _recover(bytes(b))
    paths = {r["path"] for r in res}
    assert paths == {"lettre.txt", "Vidéos/film.bin"}, paths
    with open([r for r in res if r["path"] == "lettre.txt"][0]["dest"], "rb") as f:
        assert f.read() == exp["lettre.txt"]
    w = [l for l in warns(log) if "MFT" in l]
    assert len(w) == 1 and "#18" in w[0] and "#20" in w[0], log.lines   # une seule ligne, agrégée


def test_ntfs_runlist_hors_limites_negative_et_bouclee():
    data, exp = ntfs()
    vol, ents, _i, _r = _walk(data)
    by = {e["path"]: e for e in ents}
    for name, runs in (("lettre.txt", [(10 ** 9, 3)]),               # au-delà du volume
                       ("compta.xls", [(-50, 3)]),                   # LCN négatif
                       ("Vidéos/film.bin", [(64, 2), (64, 2), (64, 1 << 40)])):   # boucle + longueur géante
        n = by[name]["rec"]
        b = bytearray(data)
        size = by[name]["size"]
        parent = 5 if "/" not in name else 16
        b[_rec(n):_rec(n) + synth.REC] = synth._record(
            [synth._attr_resident(0x10, synth._stdinfo(1700000000)),
             synth._attr_resident(0x30, synth._fname(parent, name.split("/")[-1], 5 if parent == 5 else 1, size)),
             synth._attr_nonres(0x80, runs, size)], 0)
        v2, ents2, issues, r = _walk(bytes(b), max_read=16 * MB)
        e = {x["path"]: x for x in ents2}[name]
        assert e["status"] == "partiel", (name, e)
        assert sum(k for _o, k in e["runs"]) <= len(b), (name, e["runs"])
        assert "runs_hors" in issues or "taille" in issues, (name, issues.lines())


def _with_fixups(rec):
    r = bytearray(rec)
    uso, usn = struct.unpack_from("<HH", r, 4)
    usn_val = r[uso:uso + 2]
    for i in range(1, usn):
        end = i * 512 - 2
        r[uso + 2 * i:uso + 2 * i + 2] = r[end:end + 2]
        r[end:end + 2] = usn_val
    return bytes(r)


def test_ntfs_taille_geante_et_mft_aberrante():
    data, _ = ntfs()
    vol, ents, _i, _r = _walk(data)
    b = bytearray(data)
    # $MFT : taille de 2^60 octets annoncée
    rec0 = bytearray(vol.record_at(_rec(0)))
    p = rec0.find(b"\x80\x00\x00\x00")
    struct.pack_into("<QQ", rec0, p + 0x30, 1 << 60, 1 << 60)
    b[_rec(0):_rec(1)] = _with_fixups(rec0)
    # lettre.txt : taille de données 2^62
    n = {e["path"]: e for e in ents}["lettre.txt"]["rec"]
    rec = bytearray(vol.record_at(_rec(n)))
    p = rec.find(b"\x80\x00\x00\x00")
    struct.pack_into("<QQ", rec, p + 0x30, 1 << 62, 1 << 62)
    b[_rec(n):_rec(n + 1)] = _with_fixups(rec)
    res, out, log = _recover(bytes(b))
    assert all(s <= len(b) for s in files_under(out).values())
    text = "\n".join(warns(log))
    assert "taille de MFT aberrante" in text and "taille de fichier aberrante" in text, log.lines


def test_ntfs_mft_abimee_copie_miroir():
    data, exp = ntfs(mirror=True)
    b = bytearray(data)
    b[_rec(0) + 1022] ^= 0x55                                         # $MFT déchiré
    res, out, log = _recover(bytes(b))
    assert {"lettre.txt", "compta.xls", "petit.txt"} <= {r["path"] for r in res}
    assert any("copie miroir" in l for l in warns(log)), log.lines
    data2, _ = ntfs(mirror=False)
    b2 = bytearray(data2)
    b2[_rec(0) + 1022] ^= 0x55
    res, out, log = _recover(bytes(b2))
    assert res == [] and any("volume ignoré" in l and "fixup" in l for l in warns(log)), log.lines


def test_ntfs_attribut_de_longueur_invalide():
    data, _ = ntfs()
    vol, ents, _i, _r = _walk(data)
    b = bytearray(data)
    for e in ents[:2]:
        rec = bytearray(vol.record_at(_rec(e["rec"])))
        p = rec.find(b"\x80\x00\x00\x00")
        struct.pack_into("<I", rec, p + 4, 0xFFFFFF00)
        q = rec.find(b"\x30\x00\x00\x00")
        struct.pack_into("<H", rec, q + 0x14, 0xFFF0)                 # valeur résidente hors limites ? (nom)
        b[_rec(e["rec"]):_rec(e["rec"] + 1)] = _with_fixups(rec)
    vol2, ents2, issues, _r = _walk(bytes(b))
    _check_sane(ents2, len(b))
    assert len(ents2) >= len(ents) - 2


def test_ntfs_secteurs_illisibles_dans_la_mft():
    data, exp = ntfs()
    res, out, log = _recover(data, bad=[(_rec(17), 1024), (_rec(6), 512)])
    paths = {r["path"] for r in res}
    assert "petit.txt" in paths and "compta.xls" in paths, paths
    text = "\n".join(warns(log))
    assert "MFT illisible" in text and "#17" in text, log.lines


# ───────────────────────────── journal agrégé ─────────────────────────────

def test_issues_agregation_sans_inonder():
    iss = Issues("UNDEL")
    for n in range(1532):
        iss.add("mft", "entrée MFT illisible", "entrées MFT illisibles", "#%d" % (n * 7 + 12), "fixup invalide")
    iss.add("fat_cycle", "chaîne FAT cyclique", "chaînes FAT cycliques", "cluster 9", "boucle")
    log = logger()
    assert iss.emit(log) == 2
    assert len(log.lines) == 2
    assert "[WARN] [UNDEL] 1 532 entrées MFT illisibles (premières : #12, #19, #26, #33, #40…)" in log.lines[0]
    assert 'raison="fixup invalide"' in log.lines[0]
    assert "1 chaîne FAT cyclique (position : cluster 9)" in log.lines[1]
    seen = []
    iss.emit(log=seen.append, prefix="volume : ")
    assert seen[0].startswith("Avertissement : volume : 1 532 entrées")


def test_recover_sans_logger_passe_par_log():
    data, _ = fat(16)
    b = bytearray(data)
    lay = synth.fat_layout(data)
    msgs = []
    out = tempfile.mkdtemp()
    within(20, fu.recover, MemReader(bytes(b[:lay["fat"] + 100])), [(0, "vol")], out, log=msgs.append)
    assert any(m.startswith("Avertissement : vol : ") for m in msgs), msgs


# ───────────────────────────── fuzzing déterministe ─────────────────────────────

def _fuzz(base, zones, n, seed, with_recover=0):
    rng = random.Random(seed)
    tmp = tempfile.mkdtemp()

    def run():
        for i in range(n):
            data = synth.mutate(base, rng, zones)
            r = MemReader(data, max_read=32 * MB)
            vol = fu.open_volume(r, 0, Issues(fu.MODULE))
            if vol is None:
                continue
            ents = vol.walk(include_live=True)
            _check_sane(ents, len(data))
            if i < with_recover:
                out = os.path.join(tmp, str(i))
                fu.recover(r, [(0, "v")], out, logger=logger())
                assert all(s <= len(data) for s in files_under(out).values())
            assert r.asked < 4 * len(base) + 8 * MB, r.asked
    within(50, run)


@pytest.mark.parametrize("bits", [12, 16, 32])
def test_fuzz_fat(bits):
    data, _ = fat(bits)
    lay = synth.fat_layout(data)
    end_meta = lay["data"] + 40 * lay["cs"]
    zones = [(0, 512), (lay["fat"], lay["fat"] + 2048), (lay["root"], lay["root"] + 1024), (lay["data"], end_meta)]
    _fuzz(data, zones, 200, 1000 + bits, with_recover=4 if bits == 32 else 10)


def test_fuzz_exfat():
    data, _ = exfat()
    zones = [(0, 512), (24 * 512, 25 * 512), (32 * 512 + 2 * 4096, 32 * 512 + 2 * 4096 + 512)]
    _fuzz(data, zones, 400, 2024, with_recover=10)


def test_fuzz_ntfs():
    data, _ = ntfs()
    zones = [(0, 512), (MFT, MFT + 7 * synth.REC), (_rec(16), _rec(22))]
    _fuzz(data, zones, 400, 4242, with_recover=10)


def test_lecture_demesuree_detectee():
    """Garde-fou du banc d'essai lui-même : une lecture géante fait échouer le test."""
    with pytest.raises(HugeRead):
        MemReader(b"", size=1 << 40).read(0, 1 << 30)
