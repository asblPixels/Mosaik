"""Banc : récupération de fichiers supprimés sur ext4 / FAT32 / exFAT / NTFS (vrais systèmes de fichiers
créés par mkfs sur une loop, alimentés par un vrai montage), puis comparaison fichier par fichier avec
les originaux. La loop est lue en lecture seule par le moteur de Mosaïk (mosaik.run_scan)."""
import hashlib
import os
import shutil
import struct
import zipfile
import zlib

import pytest

from tests_bench.outils_bench import MIB, exiger_outils, exiger_root, lancer, octets

pytestmark = pytest.mark.bench

# type -> (outil mkfs, arguments avant le périphérique, type(s) de montage, options de montage)
FS = {
    "ext4": ("mkfs.ext4", ["-q", "-F", "-L", "BENCH"], None, None),
    "fat32": ("mkfs.vfat", ["-F", "32", "-n", "BENCH"], ("vfat",), "iocharset=utf8"),
    "exfat": ("mkfs.exfat", ["-L", "BENCH"], ("exfat",), None),
    "ntfs": ("mkfs.ntfs", ["-Q", "-F", "-L", "BENCH"], ("ntfs-3g", "ntfs3"), None),
}


def _png(seed, n):
    def chunk(k, b):
        return struct.pack(">I", len(b)) + k + b + struct.pack(">I", zlib.crc32(k + b) & 0xFFFFFFFF)
    w = 160
    raw = b"".join(b"\x00" + octets(w * 3, seed * 1000 + y) for y in range(n // (w * 3)))
    h = len(raw) // (w * 3 + 1)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 0)) + chunk(b"IEND", b""))


def _zip(seed, n):
    import io
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_STORED) as z:
        z.writestr("donnees/a.bin", octets(n // 2, seed))
        z.writestr("donnees/b.bin", octets(n // 2, seed + 1))
    return b.getvalue()


# chemin relatif -> (contenu, supprimé ?, carvable par signature ?)
def _jeu():
    return {
        "Documents/Rapport annuel 2025.pdf": (b"%PDF-1.4\n" + octets(150000, 51) + b"\n%%EOF\n", True, True),
        "Photos/vacances été.png": (_png(52, 80000), True, True),
        "Archives/projet.zip": (_zip(53, 200000), True, True),
        "Documents/lettre.txt": ("Chère Marie,\nÀ bientôt !\n".encode("utf-8") * 120, True, False),
        "petit.txt": (b"tout petit fichier " * 15, True, False),
        "garde/conserve.pdf": (b"%PDF-1.4\n" + octets(60000, 54) + b"\n%%EOF\n", False, True),
    }


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _preparer(banc, fs):
    """Loop + mkfs + fichiers écrits via un vrai montage, certains supprimés. Renvoie (dev, jeu)."""
    exiger_root()
    mkfs, args, types, options = FS[fs]
    exiger_outils(mkfs, "losetup")
    dev = banc.loop("%s.img" % fs, 128 * MIB)
    lancer([mkfs] + args + [banc.garde(dev)])
    point = banc.monter(dev, types, options)
    jeu = _jeu()
    for rel, (data, _s, _c) in jeu.items():
        chemin = os.path.join(point, *rel.split("/"))
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    lancer(["sync"], verifier=False)
    for rel, (_d, supprime, _c) in jeu.items():
        if supprime:
            os.remove(os.path.join(point, *rel.split("/")))
    lancer(["sync"], verifier=False)
    banc.demonter(point)
    return dev, jeu


def _scan(cfg):
    import mosaik
    job = mosaik.Job()
    job.running = True
    mosaik.run_scan(cfg, job)
    assert job.phase == "termine", (job.phase, job.message, job.log[-5:])
    return job


def _contenus(job):
    """sha256 -> fichiers trouvés ; lus sur disque (les copies écrites par Mosaïk)."""
    trouves = {}
    for f in job.files:
        with open(f["path"], "rb") as fh:
            trouves.setdefault(_sha(fh.read()), []).append(f)
    return trouves


def test_recuperation_mixte_sur_image(tmp_path, note):
    """Mesure le contenu exact et les noms sur une image synthétique sans privilèges."""
    from tests.synth import fat16_volume

    jeu = _jeu()
    fichiers = [
        {"name": "FICH%04d" % i, "ext": "BIN", "long": os.path.basename(rel), "data": data,
         "deleted": supprime, "dir": os.path.dirname(rel)}
        for i, (rel, (data, supprime, _)) in enumerate(jeu.items())
    ]
    image, _ = fat16_volume(fichiers)
    source = tmp_path / "source.img"
    source.write_bytes(image)
    job = _scan({"source": str(source), "out": str(tmp_path / "out"), "native": True,
                 "carve": True, "include_live": True, "min_size": 0})
    trouves = _contenus(job)
    pourcentage = {}
    for etat, supprime in [("supprimés", True), ("encore présents", False)]:
        attendus = {rel: _sha(data) for rel, (data, s, _) in jeu.items() if s == supprime}
        exacts = sum(sha in trouves for sha in attendus.values())
        nommes = sum(any(f["origin"].lstrip("/") == rel for f in trouves.get(sha, []))
                     for rel, sha in attendus.items())
        note(etat, f"{exacts}/{len(attendus)} contenus exacts, {nommes}/{len(attendus)} avec le nom exact")
        pourcentage[etat] = exacts / len(attendus)
    assert source.read_bytes() == image
    assert pourcentage == {"supprimés": 1.0, "encore présents": 1.0}


@pytest.mark.parametrize("fs", ["ntfs", "fat32", "exfat"])
def test_recuperation_par_noms(banc, tmp_path, fs, note):
    """FAT32 / exFAT / NTFS : moteur intégré, noms d'origine, contenu identique à l'original."""
    dev, jeu = _preparer(banc, fs)
    job = _scan({"source": dev, "out": str(tmp_path / "out"), "native": True, "carve": False})
    par_origine = {f["origin"].lstrip("/"): f for f in job.files}
    trouves = _contenus(job)
    manque, nom_faux, ok = [], [], 0
    for rel, (data, supprime, _c) in jeu.items():
        if not supprime:
            assert rel not in par_origine, "un fichier non supprimé est listé : " + rel
            continue
        f = par_origine.get(rel)
        if f is None:
            (nom_faux if _sha(data) in trouves else manque).append(rel)
            continue
        with open(f["path"], "rb") as fh:
            assert fh.read() == data, "contenu différent : " + rel
        ok += 1
    note("supprimés retrouvés avec nom et contenu exacts", "%d / %d" % (ok, sum(1 for v in jeu.values() if v[1])))
    note("noms d'origine trouvés", sorted(par_origine))
    assert not manque, "fichiers supprimés non retrouvés : %s (trouvés : %s)" % (manque, sorted(par_origine))
    assert not nom_faux, "contenu retrouvé mais nom d'origine différent : %s (trouvés : %s)" % (nom_faux, sorted(par_origine))


def test_recuperation_ext4_par_signature(banc, tmp_path, note):
    """ext4 efface les pointeurs : recherche profonde (sans noms), contenu identique à l'original."""
    dev, jeu = _preparer(banc, "ext4")
    job = _scan({"source": dev, "out": str(tmp_path / "out"), "tsk": False, "min_size": 0})
    trouves = _contenus(job)
    attendus = {rel: d for rel, (d, s, c) in jeu.items() if s and c}
    manque = [rel for rel, d in attendus.items() if _sha(d) not in trouves]
    tous_supprimes = [d for d, s, _ in jeu.values() if s]
    exacts = sum(_sha(d) in trouves for d in tous_supprimes)
    note("contenus exacts parmi tous les fichiers supprimés", "%d / %d" % (exacts, len(tous_supprimes)))
    note("contenus exacts parmi les formats ciblés", "%d / %d" % (len(attendus) - len(manque), len(attendus)))
    note("fichiers écrits par la recherche profonde", len(job.files))
    assert not manque, "non retrouvés : %s" % manque


def test_recuperation_ext4_noms_sleuthkit(banc, tmp_path, note, monkeypatch):
    """ext4 + The Sleuth Kit : ext4 remet la taille du fichier à zéro à la suppression, donc fls/icat ne
    peuvent généralement plus rien rendre (limite connue, la recherche profonde prend le relais).
    Ce test vérifie surtout qu'un fichier rendu par ce chemin n'est JAMAIS faux."""
    exiger_outils("fls", "icat", "mmls", "fsstat")
    monkeypatch.setenv("MOSAIK_TSK", "1")
    dev, jeu = _preparer(banc, "ext4")
    job = _scan({"source": dev, "out": str(tmp_path / "out"), "carve": False})
    faux = []
    for f in job.files:
        with open(f["path"], "rb") as fh:
            rendu = fh.read()
        attendu = jeu.get(f["origin"].lstrip("/"), (None,))[0]
        if attendu is not None and rendu != attendu:
            faux.append(f["origin"])
    note("fichiers rendus par TSK sur ext4 (0 attendu : taille remise à zéro)", len(job.files))
    assert not faux, "contenu faux rendu pour : %s" % faux


def test_source_intacte_apres_recuperation(banc, tmp_path):
    """La récupération ne modifie jamais le disque source (SHA-256 avant/après)."""
    from tests_bench.outils_bench import sha256_fichier
    exiger_outils("losetup")
    if not shutil.which("mkfs.ext4"):
        pytest.skip("outil absent : mkfs.ext4")
    dev, _ = _preparer(banc, "ext4")
    avant = sha256_fichier(dev)
    _scan({"source": dev, "out": str(tmp_path / "out"), "tsk": False, "min_size": 0})
    assert sha256_fichier(dev) == avant
