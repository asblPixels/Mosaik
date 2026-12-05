"""Carving 8.0 : caméras, photos, audio, mails, bases SQLite, sauvegardes, PDF recollé.
Chaque format est construit synthétiquement ; des contrôles de faux positifs vérifient que les
données aléatoires et les textes ordinaires ne produisent rien."""
import io
import os
import random
import sqlite3
import struct
import sys
import types
import zipfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import mosaik  # noqa: E402
from mosaik_app import lanceur  # noqa: E402
from mosaik_app.carving import Carvers, GapSearch, SIGNATURES, detecter_chiffre  # noqa: E402
from mosaik_app.config import CATEGORY, FAMILIES, FAMILY_GROUPS  # noqa: E402
from mosaik_app.recuperation import save_file  # noqa: E402

R = random.Random(80)
CS = 4096


def rnd(n, lo=0, hi=255):
    return bytes(R.randint(lo, hi) for _ in range(n))


class Mem:
    """Source en mémoire (mêmes méthodes que Source : read, size)."""

    def __init__(self, data):
        self.data, self.size = bytes(data), len(data)

    def read(self, off, n):
        return self.data[off:off + n] if 0 <= off < self.size else b""

    def _raw(self, off, n):
        return self.read(off, n)


def carve(data, fam, off=0, pad=0):
    src = Mem(bytes(off) + data + (rnd(pad) if pad else b""))
    return getattr(Carvers(src, GapSearch(cluster=CS)), fam)(off)


def disque(data, fam):
    return Mem(data), getattr(Carvers(Mem(data), GapSearch(cluster=CS)), fam)


# ── constructeurs synthétiques ──────────────────────────────────────────────
def ts(n=200, stride=192):
    pk = b""
    for i in range(n):
        body = b"\x47\x40\x00" + bytes([0x10 | i & 15]) + rnd(184)
        pk += (struct.pack(">I", i * 1000) + body) if stride == 192 else body
    return pk


def mpg():
    pack = b"\x00\x00\x01\xba\x44\x00\x04\x00\x04\x01\x00\x00\x03\xf8"
    out = b""
    for _ in range(6):
        out += pack + b"\x00\x00\x01\xe0" + struct.pack(">H", 2000) + rnd(2000)
    return out + b"\x00\x00\x01\xb9"


def box(t, payload):
    return struct.pack(">I", 8 + len(payload)) + t + payload


def mp4(brand, marker=b""):
    return box(b"ftyp", brand + b"\0\0\0\0" + brand) + box(b"moov", box(b"udta", marker + rnd(100))) + box(b"mdat", rnd(5000))


def x3f():
    body = rnd(3000)
    head = b"FOVb" + struct.pack("<I", 0x00020003) + rnd(16) + struct.pack("<III", 0, 64, 48)
    head += bytes(28 - len(head)) if len(head) < 28 else b""
    head = head[:28]
    pos = 28 + len(body)
    ents = struct.pack("<II", 28, len(body)) + b"IMA2"
    d = b"SECd" + struct.pack("<II", 0x00020000, 1) + ents
    return head + body + d + struct.pack("<I", pos)


def mrw():
    prd = b"27730001" + struct.pack(">HHHH", 64, 96, 64, 96) + bytes([12, 12, 89]) + bytes(12)
    blocks = b"\x00PRD" + struct.pack(">I", len(prd)) + prd + b"\x00WBG" + struct.pack(">I", 8) + rnd(8)
    return b"\x00MRM" + struct.pack(">I", len(blocks)) + blocks + rnd(64 * 96 * 3 // 2)


def amr(frames=120):
    return b"#!AMR\n" + b"".join(bytes([0x3C]) + rnd(31) for _ in range(frames))


def midi():
    tr = b"\x00\xff\x51\x03\x07\xa1\x20\x00\xff\x2f\x00"
    return b"MThd\x00\x00\x00\x06\x00\x01\x00\x02\x01\xe0" + (b"MTrk" + struct.pack(">I", len(tr)) + tr) * 2


def mpa(n=150):
    return b"".join(b"\xff\xfb\x90\x00" + rnd(413) for _ in range(n))


def eml(sujet="Facture"):
    return (b"Return-Path: <a@example.org>\r\nReceived: from mx.example.org by pop; Mon, 1 Jan 2024 10:00:00 +0100\r\n"
            b"From: Alice <a@example.org>\r\nTo: Bob <b@example.org>\r\nSubject: " + sujet.encode() +
            b"\r\nDate: Mon, 1 Jan 2024 10:00:00 +0100\r\nMessage-ID: <1@example.org>\r\n\r\nBonjour,\r\nVoici le texte du mail.\r\n" * 1 +
            b"Cordialement.\r\n" * 20)


def mbox():
    m = (b"From a@example.org Mon Jan  1 10:00:00 2024\nFrom: a@example.org\nTo: b@example.org\nSubject: un\n"
         b"Date: Mon, 1 Jan 2024 10:00:00 +0100\nMessage-ID: <1@x>\n\nPremier message.\n" + b"ligne\n" * 30)
    m2 = m.replace(b"un\n", b"deux\n")
    return m + b"\n" + m2


def wal_somme(data, s0, s1, gros=False):
    w = struct.unpack((">" if gros else "<") + "%dI" % (len(data) // 4), data)
    for i in range(0, len(w), 2):
        s0 = (s0 + w[i] + s1) & 0xFFFFFFFF
        s1 = (s1 + w[i + 1] + s0) & 0xFFFFFFFF
    return s0, s1


def wal(frames=3, ps=512):
    h = b"\x37\x7f\x06\x82" + struct.pack(">IIIII", 3007000, ps, 1, 0xAAAA5555, 0x12345678)
    s0, s1 = wal_somme(h, 0, 0)
    out = h + struct.pack(">II", s0, s1)
    for i in range(frames):
        fh = struct.pack(">II", i + 1, i + 1 if i == frames - 1 else 0) + h[16:24]
        pg = rnd(ps)
        c0, c1 = wal_somme(fh[:8], s0, s1)
        c0, c1 = wal_somme(pg, c0, c1)
        s0, s1 = c0, c1
        out += fh + struct.pack(">II", c0, c1) + pg
    return out


def bplist(extra=b"IsEncrypted"):
    obj = b"\xd1\x51\x52" + extra
    otab = 8 + len(obj)
    return b"bplist00" + obj + b"\x08" + bytes(5) + b"\x00\x01\x01" + struct.pack(">QQQ", 1, 0, otab)


def mbdb():
    def s(x):
        return struct.pack(">H", len(x)) + x

    def rec(dom, path):
        return s(dom) + s(path) + b"\xff\xff" + b"\xff\xff" + b"\xff\xff" + struct.pack(">HQIIIIIQBB", 0x81A4, 1, 501, 501, 1, 1, 1, 100, 4, 0)
    return b"mbdb\x05\x00" + rec(b"CameraRollDomain", b"Media/DCIM/100APPLE/IMG_0001.JPG") + rec(b"HomeDomain", b"Library/SMS/sms.db")


def kdbx(v=4, bloc=3000):
    h = b"\x03\xd9\xa2\x9a\x67\xfb\x4b\xb5" + struct.pack("<HH", 0, v)
    champs = [(2, rnd(16)), (3, b"\x03\0\0\0"), (4, rnd(32)), (0, b"\r\n\r\n")]
    for i, d in champs:
        h += bytes([i]) + (struct.pack("<I", len(d)) if v == 4 else struct.pack("<H", len(d))) + d
    if v == 4:
        return h + rnd(64) + b"".join(rnd(32) + struct.pack("<I", len(b)) + b for b in (rnd(bloc), rnd(bloc))) + rnd(32) + struct.pack("<I", 0)
    return h + rnd(2000, 1, 255)


def vraie_base(path, lignes=400):
    c = sqlite3.connect(path)
    c.execute("PRAGMA page_size=1024")
    c.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, texte TEXT)")
    c.execute("CREATE TABLE chat_list (id INTEGER PRIMARY KEY, nom TEXT)")
    c.executemany("INSERT INTO messages(texte) VALUES (?)", [("message numéro %d " % i + "x" * 60,) for i in range(lignes)])
    c.execute("INSERT INTO chat_list(nom) VALUES ('Alice')")
    c.commit()
    c.close()
    with open(path, "rb") as f:
        return f.read()


def job_pour(tmp_path):
    job = mosaik.Job()
    job.running = True
    return job


def contenu(res, src, tmp_path):
    chemin = save_file_tmp(res, src, tmp_path)
    with open(chemin, "rb") as f:
        return f.read()


def save_file_tmp(res, src, tmp_path):
    job = job_pour(tmp_path)
    save_file(res, 0, src, str(tmp_path), job, False)
    return job.files[-1]["path"]


# ── vidéos de caméras, drones ───────────────────────────────────────────────
def test_mts_m2ts_et_ts():
    d = ts(200, 192)
    r = carve(d, "mts", pad=5000)
    assert r.ext == "mts" and r.frags == [(0, len(d))] and r.status == "complet"
    d = ts(150, 188)
    r = carve(d, "mts", off=512, pad=3000)
    assert r.ext == "ts" and r.frags == [(512, len(d))]
    assert carve(ts(10, 192), "mts", pad=3000) is None            # trop court
    assert carve(rnd(40000), "mts") is None


def test_mpg_vob():
    d = mpg()
    r = carve(d, "mpg", pad=2000)
    assert r.ext == "mpg" and r.size == len(d) and r.status == "complet"
    r = carve(d[:-4], "mpg", pad=0)
    assert r is None or r.status == "partiel"
    assert carve(b"\x00\x00\x01\xba" + rnd(9000), "mpg") is None


def test_mov_sans_ftyp_et_marques_gopro_dji_heic():
    d = box(b"wide", b"") + box(b"mdat", rnd(6000)) + box(b"moov", rnd(500))
    r = carve(d, "mov", pad=500)
    assert r.ext == "mov" and r.size == len(d) and r.status == "complet"
    assert carve(box(b"moov", rnd(500)) + rnd(300), "mov") is None   # sans mdat
    lrv = carve(mp4(b"avc1", b"GoPro MET"), "mp4")
    assert lrv.ext == "lrv" and "GoPro" in lrv.note
    gp = carve(mp4(b"mp41", b"GoPro"), "mp4")
    assert gp.ext == "mp4" and gp.note == "GoPro"
    dji = carve(mp4(b"isom", b"DJI Mavic"), "mp4")
    assert dji.ext == "mp4" and "DJI" in dji.note
    seq = carve(box(b"ftyp", b"msf1\0\0\0\0msf1heic") + box(b"meta", rnd(300)) + box(b"mdat", rnd(900)), "mp4")
    assert seq.ext == "heic"


# ── photos ──────────────────────────────────────────────────────────────────
def test_x3f_et_mrw():
    d = x3f()
    r = carve(d, "x3f", off=1024, pad=4000)
    assert r.ext == "x3f" and r.frags == [(1024, len(d))]
    abime = carve(d[:-4] + b"\0\0\0\0", "x3f")                      # pointeur de répertoire faux : gardé, partiel
    assert abime.ext == "x3f" and abime.status == "partiel"
    assert carve(b"FOVb" + rnd(5000), "x3f") is None
    m = mrw()
    r = carve(m, "mrw", pad=100)
    assert r.ext == "mrw" and r.size == len(m)
    assert carve(m[:200], "mrw").status == "partiel"
    assert carve(b"\x00MRM" + rnd(300), "mrw") is None


# ── audio ───────────────────────────────────────────────────────────────────
def test_amr_midi_mpa():
    d = amr()
    r = carve(d, "amr", pad=500)
    assert r.ext == "amr" and r.size == len(d)
    assert carve(d + bytes(4096), "amr").size == len(d)           # le remplissage de zéros n'est pas de l'AMR
    assert carve(b"#!AMR\n" + bytes(1000), "amr") is None
    d = midi()
    r = carve(d, "midi", pad=100)
    assert r.ext == "mid" and r.size == len(d) and r.status == "complet"
    assert carve(d[:30], "midi").status == "partiel"
    d = mpa()
    r = carve(d, "mpa", pad=2000)
    assert r.ext == "mp3" and r.size == len(d)
    assert carve(mpa(20), "mpa") is None
    assert carve(b"\xff\xfb\x90\x00" + rnd(5000), "mpa") is None


# ── mails ───────────────────────────────────────────────────────────────────
def test_eml_mbox():
    d = eml()
    r = carve(d + b"\0" * 2000, "eml")
    assert r.ext == "eml" and r.size == len(d)
    # deux mails collés, le second à une frontière de secteur : coupure au mail suivant
    a = d + b"\n" * (1024 - len(d) % 512 - 1) + b"\n"
    assert len(a) % 512 == 0
    r = carve(a + eml("Autre") + b"\0" * 600, "eml")
    assert r.size == len(a)
    assert carve(b"Received: du texte quelconque\nsans en-tetes\n\n" + b"abc " * 100, "eml") is None
    assert carve(b"From: moi\nTo: toi\n\nsalut " * 5, "eml") is None
    m = mbox()
    r = carve(m + b"\0" * 100, "mbox")
    assert r.ext == "mbox" and r.size == len(m) and "2 message" in r.note
    assert carve(b"From the desk of someone\nlorem ipsum\n" * 20, "mbox") is None


# ── SQLite : WAL, pages écrasées ────────────────────────────────────────────
def test_wal():
    d = wal(3)
    r = carve(d + rnd(900), "sqlwal")
    assert r.ext == "wal" and r.size == len(d) and "3 page" in r.note
    cass = bytearray(d)
    cass[32 + 24 + 512 + 30] ^= 0xFF                             # 2e trame corrompue
    r = carve(bytes(cass), "sqlwal")
    assert r.size == 32 + 24 + 512
    assert carve(b"\x37\x7f\x06\x82" + rnd(600), "sqlwal") is None   # en-tête faux : pas un WAL
    assert carve(d[:32] + rnd(600), "sqlwal").status == "partiel"        # en-tête juste, trames perdues
    assert carve(b"#!AMR\n" + bytes([0x3C]) + rnd(31) + bytes(500), "amr").status == "partiel"
    assert carve(b"%PDF-1.4\n" + rnd(3000, 0x41, 0x7A) + bytes(512), "pdf").status == "partiel"


def test_sqlite_pages_ecrasees_reconstruites(tmp_path):
    chemin = str(tmp_path / "w.db")
    base = vraie_base(chemin)
    ps = 1024
    assert len(base) % ps == 0 and len(base) // ps > 20
    src, c = disque(base + rnd(5000), "sqlite")
    ok = c(0)
    assert ok.status == "complet" and "WhatsApp" in ok.note and not ok.patches
    n_pages = len(base) // ps
    abime = bytearray(base)
    for i in (5, 6, 9):
        abime[i * ps:(i + 1) * ps] = rnd(ps, 0x30, 0x7A)           # pages remplacées par autre chose
    src, c = disque(bytes(abime), "sqlite")
    res = c(0)
    assert res.status == "reconstruit" and "3 page" in res.note and len(res.patches) == 3
    sortie = tmp_path / "s"
    sortie.mkdir()
    out = contenu(res, src, sortie)
    assert len(out) == n_pages * ps
    p2 = str(tmp_path / "r.db")
    with open(p2, "wb") as f:
        f.write(out)
    conn = sqlite3.connect(p2)
    lignes = conn.execute("SELECT COUNT(*) FROM chat_list").fetchone()[0]
    assert lignes == 1
    try:
        restant = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    except sqlite3.DatabaseError:
        restant = 0
    conn.close()
    # lecture directe des pages feuilles intactes : la base reconstruite s'ouvre sans erreur
    assert 250 < restant < 400          # les lignes des pages intactes sont sauvées, celles des pages écrasées perdues


def test_sqlite_coupee_par_la_fin_du_support(tmp_path):
    base = vraie_base(str(tmp_path / "c.db"))
    coupe = base[:len(base) * 2 // 3]
    src, c = disque(coupe, "sqlite")
    res = c(0)
    assert res.status in ("reconstruit", "partiel") and res.patches
    assert res.size == (len(coupe) // 1024) * 1024
    assert struct.unpack(">I", res.patches[0][1][:4])[0] == res.size // 1024
    assert carve(b"SQLite format 3\x00" + rnd(200), "sqlite") is None


# ── sauvegardes ─────────────────────────────────────────────────────────────
def test_ibackup_plist_mbdb():
    d = bplist()
    r = carve(d, "ibackup", off=512, pad=1000)
    assert r.ext == "plist" and r.frags == [(512, len(d))] and "Manifest.plist" in r.note
    x = (b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "u">\n'
         b'<plist version="1.0"><dict><key>iTunes Version</key><string>12</string></dict></plist>\n')
    r = carve(x + rnd(200), "ibackup")
    assert r.ext == "plist" and r.size == len(x) and "Info.plist" in r.note
    assert carve(b'<?xml version="1.0"?><svg></svg>' + bytes(100), "ibackup") is None
    abime = carve(b"bplist00" + rnd(3000) + bytes(1024), "ibackup")    # sans fin lisible : gardé, partiel
    assert abime.status == "partiel" and 3008 <= abime.size <= 3008 + 512
    m = mbdb()
    r = carve(m + rnd(100), "ibackup")
    assert r.ext == "mbdb" and r.size == len(m)


def test_kdbx_v4_exact_v3_estime():
    d = kdbx(4)
    r = carve(d, "kdbx", pad=3000)
    assert r.ext == "kdbx" and r.size == len(d) and r.status == "complet"
    d3 = kdbx(3)
    r = carve(d3 + bytes(2048), "kdbx")
    assert r.status == "partiel" and r.size <= len(d3) + 512 and (r.size - (len(d3) - 2000)) % 16 == 0
    assert carve(b"\x03\xd9\xa2\x9a\x67\xfb\x4b\xb5" + rnd(400), "kdbx") is None


def test_volumes_chiffres_detectes():
    assert detecter_chiffre(Mem(b"LUKS\xba\xbe\x00\x01" + bytes(300000)))[0].startswith("Volume chiffré LUKS")
    assert "BitLocker" in detecter_chiffre(Mem(b"\xeb\x52\x90-FVE-FS-" + bytes(300000)))[0]
    vc = Mem(rnd(300000))
    assert "VeraCrypt" in detecter_chiffre(vc)[0]
    assert detecter_chiffre(Mem(b"MZ" + bytes(300000))) == []
    texte = (b"Bonjour le monde. " * 20000)[:300000]
    assert detecter_chiffre(Mem(texte)) == []
    debut_seul = rnd(512) + bytes(300000)                          # copie de secours absente : pas d'alerte
    assert detecter_chiffre(Mem(debut_seul)) == []


# ── Office moderne, PDF recollé ─────────────────────────────────────────────
def fabrique_zip(entries, stored_first=None):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        if stored_first:
            z.writestr(zipfile.ZipInfo("mimetype"), stored_first, zipfile.ZIP_STORED)
        for n, c in entries:
            z.writestr(n, c)
    return b.getvalue()


def test_zip_extensions_office_et_odf():
    cas = {"docm": [("[Content_Types].xml", b"x"), ("word/document.xml", b"y"), ("word/vbaProject.bin", rnd(50))],
           "xlsm": [("xl/workbook.xml", b"y"), ("xl/vbaProject.bin", rnd(50))],
           "vsdx": [("visio/document.xml", b"y")], "xlsb": [("xl/workbook.bin", rnd(40))],
           "pptx": [("ppt/presentation.xml", b"z")]}
    for ext, ent in cas.items():
        r = carve(fabrique_zip(ent), "zip", pad=100)
        assert r.ext == ext, (ext, r.ext)
    for ext, mime in (("ods", b"application/vnd.oasis.opendocument.spreadsheet"),
                      ("odp", b"application/vnd.oasis.opendocument.presentation"),
                      ("odt", b"application/vnd.oasis.opendocument.text")):
        r = carve(fabrique_zip([("content.xml", b"<a/>" * 50)], mime), "zip", pad=100)
        assert r.ext == ext, (ext, r.ext)


def pdf_synth(objets=40):
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for i in range(1, objets + 1):
        offs.append(len(out))
        out += b"%d 0 obj\n<< /Length 900 >>\nstream\n" % i + rnd(900, 0x41, 0x7A) + b"\nendstream\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (objets + 1)
    for o in offs:
        out += b"%010d 00000 n \n" % o
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (objets + 1, x)
    return bytes(out)


def test_pdf_contigu_fragmente_et_incoherent():
    d = pdf_synth()
    r = carve(d, "pdf", pad=2000)
    assert r.status == "complet" and r.size == len(d) and not r.note
    # fragmenté : 3 clusters, 9 clusters d'autre chose, puis la suite
    cut = 3 * CS
    disk = bytearray(rnd(CS * 60))
    disk[0:cut] = d[:cut]
    disk[cut + 9 * CS:cut + 9 * CS + len(d) - cut] = d[cut:]
    src = Mem(bytes(disk))
    carv = Carvers(src, GapSearch(cluster=CS, budget=5.0))
    res = carv.pdf(0)
    assert res and res.status == "reconstruit" and len(res.frags) == 2
    rebuilt = b"".join(src.read(a, ln) for a, ln in res.frags)
    assert rebuilt == d
    # table xref qui ne correspond à rien et aucun recollage possible : signalé, pas « complet » muet
    faux = bytearray(d)
    faux[CS:CS + 3 * CS] = rnd(3 * CS, 0x41, 0x7A)
    res = carve(bytes(faux), "pdf", pad=100)
    assert res and "xref" in res.note


# ── faux positifs, cohérence de la configuration ────────────────────────────
NOUVELLES = ["mts", "mpg", "mov", "x3f", "mrw", "amr", "midi", "mpa", "eml", "mbox", "sqlwal", "ibackup", "kdbx"]


def test_faux_positifs_donnees_aleatoires_et_texte():
    texte = b"Ceci est un texte ordinaire.\nFrom the beginning, Date: today, Received: nothing.\n" * 400
    blobs = [rnd(60000), texte, bytes(60000), b"\xff" * 60000]
    for blob in blobs:
        src = Mem(blob)
        carv = Carvers(src, GapSearch(cluster=CS))
        for fam in NOUVELLES:
            for off in (0, 512, 4096, 20000):
                try:
                    res = getattr(carv, fam)(off)
                except Exception as e:      # un carveur ne doit jamais lever sur des données quelconques
                    pytest.fail("%s a levé %r" % (fam, e))
                assert res is None, (fam, off, res.ext if res else None)


def test_configuration_coherente():
    carvers = {f for _, _, f in SIGNATURES}
    for fam in NOUVELLES:
        assert fam in FAMILIES and fam in carvers and hasattr(Carvers, fam)
    groupes = {k for _, ks in FAMILY_GROUPS for k in ks}
    assert set(FAMILIES) <= groupes | {"sevenz"} or not (set(FAMILIES) - groupes - {"sevenz"})
    for f in carvers:
        assert f in FAMILIES, f
    for ext in ("mts", "ts", "mpg", "lrv", "x3f", "mrw", "amr", "mid", "eml", "mbox", "wal", "plist", "mbdb", "kdbx",
                "docm", "xlsm", "xlsb", "pptm", "odg", "vsdx"):
        assert ext in CATEGORY, ext


def test_ligne_de_commande_refuse_un_type_inconnu(tmp_path):
    args = types.SimpleNamespace(cli=str(tmp_path / "x.img"), sortie=str(tmp_path / "o"), types="eml,zzz", cloner=False,
                                 profond=False, sans_tsk=True, sans_signatures=False, hachages=None)
    with pytest.raises(SystemExit) as e:
        lanceur.cli(args)
    assert "zzz" in str(e.value)


def test_analyse_complete_de_bout_en_bout(tmp_path):
    fichiers = {"video.mts": ts(300, 192), "voix.amr": amr(), "mail.eml": eml(), "coffre.kdbx": kdbx(4),
                "photo.x3f": x3f(), "chanson.mid": midi(), "journal.wal": wal(3)}
    disk = bytearray(rnd(CS * 400))
    pos = CS * 4
    for n, d in fichiers.items():
        disk[pos:pos + len(d)] = d
        disk[pos + len(d):pos + len(d) + CS] = bytes(CS)
        pos += ((len(d) + CS - 1) // CS + 2) * CS
    assert pos < len(disk)
    img = tmp_path / "d.img"
    img.write_bytes(bytes(disk))
    job = mosaik.Job()
    job.running = True
    mosaik.run_scan({"source": str(img), "out": str(tmp_path / "out"), "tsk": False, "min_size": 0,
                     "types": ["mts", "amr", "eml", "kdbx", "x3f", "midi", "sqlwal"]}, job)
    assert job.phase == "termine", job.log
    trouves = {}
    for f in job.files:
        with open(f["path"], "rb") as fh:
            trouves[f["ext"]] = fh.read()
    assert trouves["mts"] == fichiers["video.mts"] and trouves["amr"] == fichiers["voix.amr"]
    assert trouves["kdbx"] == fichiers["coffre.kdbx"] and trouves["x3f"] == fichiers["photo.x3f"]
    assert trouves["mid"] == fichiers["chanson.mid"] and trouves["wal"] == fichiers["journal.wal"]
    assert trouves["eml"].startswith(b"Return-Path:") and fichiers["mail.eml"] in trouves["eml"]
    cats = {f["ext"]: f["cat"] for f in job.files}
    assert cats["mts"] == "Vidéos" and cats["eml"] == "Mails" and cats["kdbx"] == "Sauvegardes"
