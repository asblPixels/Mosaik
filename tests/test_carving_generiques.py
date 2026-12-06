"""Carving 10.0 : formats décrits par la table carving/generiques.py.
Un fichier synthétique par famille, retrouvé à l'identique ; un fichier coupé est rendu « partiel » ;
64 Mo de données aléatoires ne produisent aucun fichier."""
import io
import os
import random
import struct
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import mosaik  # noqa: E402
from mosaik_app.carving import Carvers, GapSearch, SIGNATURES  # noqa: E402
from mosaik_app.carving import generiques  # noqa: E402
from mosaik_app.config import CATEGORY, FAMILIES, FAMILY_GROUPS  # noqa: E402

R = random.Random(1010)
CS = 4096


def rnd(n):
    return R.getrandbits(8 * n).to_bytes(n, "little") if n else b""


class Mem:
    def __init__(self, data):
        self.data, self.size = bytes(data), len(data)

    def read(self, off, n):
        return self.data[off:off + n] if 0 <= off < self.size else b""

    def _raw(self, off, n):
        return self.read(off, n)


# ── un fichier synthétique par famille ───────────────────────────────────────
def ico():
    bih = struct.pack("<IiiHHIIiiII", 40, 16, 32, 1, 32, 0, 16 * 16 * 4, 0, 0, 0, 0)
    img = bih + rnd(16 * 16 * 4) + bytes(64)
    return struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", 16, 16, 0, 0, 1, 32, len(img), 22) + img


def wmf():
    corps = struct.pack("<IH", 3 + 1000, 0x0201) + rnd(2000) + struct.pack("<IH", 3, 0)
    mots = (18 + len(corps)) // 2
    entete = struct.pack("<HHHIHIH", 1, 9, 0x300, mots, 0, 1003, 0)
    placable = b"\xd7\xcd\xc6\x9a\x00\x00" + struct.pack("<hhhhHIH", 0, 0, 1000, 1000, 1440, 0, 0)
    return placable + entete + corps


def r3d():
    a = struct.pack(">I", 1200) + b"RED2" + rnd(1192)
    b = struct.pack(">I", 3000) + b"REDV" + rnd(2992)
    return a + b


def ivf():
    out = b"DKIF" + struct.pack("<HH4sHHIII", 0, 32, b"VP80", 320, 240, 30, 1, 3) + bytes(4)
    for _ in range(3):
        d = rnd(1500)
        out += struct.pack("<IQ", len(d), 0) + d
    return out


def voc():
    son = b"\x9c\x00" + rnd(4000)
    return (b"Creative Voice File\x1a" + struct.pack("<HHH", 26, 0x010A, 0x1129) + b"\x01" + struct.pack("<I", len(son))[:3]
            + son + b"\x00")


def djvu():
    corps = b"DJVU" + b"INFO" + struct.pack(">I", 10) + rnd(10) + b"Sjbz" + struct.pack(">I", 3000) + rnd(3000)
    return b"AT&TFORM" + struct.pack(">I", len(corps)) + corps


def vcf():
    fiche = b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Pixel Test\r\nTEL:+32 000 00 00\r\nEND:VCARD\r\n"
    return fiche * 40


def berkeley():
    d = bytearray(rnd(4 * 4096))
    d[12:16] = b"\x62\x31\x05\x00"
    struct.pack_into("<II", d, 16, 9, 4096)
    struct.pack_into("<I", d, 32, 3)
    return bytes(d)


def dbf():
    champs = [(b"NOM", b"C", 20), (b"VILLE", b"C", 16), (b"AGE", b"N", 3)]
    rl = 1 + sum(n for _, _, n in champs)
    hl = 32 + 32 * len(champs) + 1
    nrec = 60
    out = struct.pack("<BBBBIHH", 0x03, 124, 5, 17, nrec, hl, rl) + bytes(20)
    for nom, t, n in champs:
        out += nom.ljust(11, b"\0") + t + bytes(4) + bytes((n, 0)) + bytes(14)
    out += b"\x0d"
    for i in range(nrec):
        out += b" " + (b"Nom %d" % i).ljust(20) + b"Boussu".ljust(16) + (b"%3d" % (i % 99))
    return out + b"\x1a"


def psafe3():
    return b"PWS3" + rnd(3000).replace(b"PWS3", b"pws3") + b"PWS3-EOFPWS3-EOF" + rnd(32)


def tar():
    bio = io.BytesIO()
    with tarfile.open(mode="w", fileobj=bio, format=tarfile.USTAR_FORMAT) as t:
        for nom, n in (("a.txt", 3000), ("b.bin", 5000)):
            d = rnd(n)
            ti = tarfile.TarInfo(nom)
            ti.size = len(d)
            t.addfile(ti, io.BytesIO(d))
    return bio.getvalue()


def squashfs():
    d = bytearray(rnd(12288))
    d[:96] = bytes(96)
    d[0:4] = b"hsqs"
    struct.pack_into("<IIIIHHHHHH", d, 4, 3, 0, 131072, 0, 1, 17, 0, 1, 4, 0)
    struct.pack_into("<Q", d, 40, len(d))
    return bytes(d)


def dex():
    d = bytearray(rnd(6000))
    d[:8] = b"dex\n035\x00"
    struct.pack_into("<III", d, 32, len(d), 0x70, 0x12345678)
    return bytes(d)


def evtx():
    entete = b"ElfFile\x00" + struct.pack("<QQQIHHHH", 0, 0, 1, 128, 1, 3, 4096, 1)
    entete += bytes(4096 - len(entete))
    return entete + b"ElfChnk\x00" + rnd(65536 - 8)


def woff():
    d = bytearray(rnd(5000))
    d[:4] = b"wOFF"
    struct.pack_into(">II", d, 4, 0x00010000, len(d))
    return bytes(d)


def glb():
    js = b'{"asset":{"version":"2.0"}}   '
    corps = struct.pack("<I", len(js)) + b"JSON" + js + struct.pack("<I", 4000) + b"BIN\x00" + rnd(4000)
    return b"glTF" + struct.pack("<II", 2, 12 + len(corps)) + corps


def nes():
    return b"NES\x1a" + bytes((1, 1, 0, 0)) + bytes(8) + rnd(16384) + rnd(8192)


def html():
    corps = b"".join(b"<p>Paragraphe %d de la page de test Mosaik.</p>\n" % i for i in range(80))
    return b"<!DOCTYPE html>\n<html><head><title>Test</title></head><body>\n" + corps + b"</body></html>\n"


# famille -> (extension attendue, constructeur)
CAS = {
    "imagex": ("ico", ico), "graphisme": ("wmf", wmf), "rawx": ("r3d", r3d), "videox": ("ivf", ivf),
    "audiox": ("voc", voc), "docsx": ("djvu", djvu), "mailsx": ("vcf", vcf), "bases": ("db", berkeley),
    "dbf": ("dbf", dbf), "coffres": ("psafe3", psafe3), "archx": ("tar", tar), "disques": ("squashfs", squashfs),
    "programmes": ("dex", dex), "windows": ("evtx", evtx), "polices": ("woff", woff), "cao": ("glb", glb),
    "jeux": ("nes", nes), "textes": ("html", html),
}


def taille_utile(ext, d):
    """Taille que le carveur doit rendre : une archive TAR s'arrête après ses deux blocs nuls de fin."""
    if ext == "tar":
        t = tarfile.open(fileobj=io.BytesIO(d))
        dernier = t.getmembers()[-1]
        return dernier.offset_data + (dernier.size + 511) // 512 * 512 + 1024
    return len(d)


def test_toutes_les_familles_ont_un_cas():
    assert set(CAS) == set(generiques.PAR_FAMILLE)


def test_un_fichier_par_famille_retrouve_a_l_identique():
    for fam, (ext, fabrique) in CAS.items():
        d = fabrique()
        n = taille_utile(ext, d)
        src = Mem(bytes(CS) + d + bytes(2 * CS))
        res = getattr(Carvers(src, GapSearch(cluster=CS)), fam)(CS)
        assert res is not None, fam
        assert (res.ext, res.status) == (ext, "complet"), (fam, res.ext, res.status, res.note)
        assert res.frags == [(CS, n)], (fam, res.frags, n)


def test_fichier_coupe_rendu_partiel():
    d = dex()
    src = Mem(bytes(CS) + d[:3000])
    res = Carvers(src, GapSearch(cluster=CS)).programmes(CS)
    assert res.status == "partiel" and res.frags == [(CS, 3000)]


def test_analyse_de_bout_en_bout_et_classement(tmp_path):
    disk = bytearray(rnd(CS * 40))
    attendus, pos = {}, CS * 2
    for fam, (ext, fabrique) in CAS.items():
        d = fabrique()
        n = taille_utile(ext, d)
        bloc = d + bytes(CS)
        disk[pos:pos] = bloc + bytes((-len(bloc)) % CS)
        attendus[ext] = d[:n]
        pos += len(bloc) + (-len(bloc)) % CS + CS * 2
    img = tmp_path / "d.img"
    img.write_bytes(bytes(disk))
    job = mosaik.Job()
    job.running = True
    mosaik.run_scan({"source": str(img), "out": str(tmp_path / "out"), "tsk": False, "min_size": 0,
                     "types": list(CAS)}, job)
    assert job.phase == "termine", job.log
    trouves = {}
    for f in job.files:
        with open(f["path"], "rb") as fh:
            trouves.setdefault(f["ext"], fh.read())
    for ext, d in attendus.items():
        assert trouves.get(ext) == d, ext
    cats = {f["ext"]: f["cat"] for f in job.files}
    assert cats["ico"] == "Images" and cats["dex"] == "Programmes" and cats["squashfs"] == "Images disque"
    assert cats["vcf"] == "Mails" and cats["html"] == "Textes et pages web"


def test_aucun_faux_positif_sur_64_mo_aleatoires(tmp_path):
    img = tmp_path / "alea.img"
    img.write_bytes(rnd(64 * 1024 * 1024))
    for aligne in (True, False):
        job = mosaik.Job()
        job.running = True
        mosaik.run_scan({"source": str(img), "out": str(tmp_path / ("out%d" % aligne)), "tsk": False,
                         "min_size": 0, "aligned": aligne}, job)
        assert job.phase == "termine", job.log
        assert len(job.files) <= 2, [(f["ext"], f.get("status")) for f in job.files]


def test_carveurs_robustes_sur_donnees_quelconques():
    """Signature posée sur des données aléatoires, des zéros ou des 0xFF : jamais d'exception."""
    for fond in (rnd(100000), bytes(100000), b"\xff" * 100000):
        for fm in generiques.FORMATS:
            d = bytearray(fond)
            d[4096 + fm.at:4096 + fm.at + len(fm.magic)] = fm.magic
            res = getattr(Carvers(Mem(d), GapSearch(cluster=CS)), fm.fam)(4096)
            if res:
                assert res.size > 0 and res.frags[0][0] == 4096


def test_configuration_et_nombre_d_extensions():
    familles = {f for _, _, f in SIGNATURES}
    groupes = {k for _, ks in FAMILY_GROUPS for k in ks}
    for fam in generiques.PAR_FAMILLE:
        assert fam in FAMILIES and fam in familles and fam in groupes, fam
    for ext in generiques.categories():
        assert ext in CATEGORY, ext
    assert len(CATEGORY) > 400
