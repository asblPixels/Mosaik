"""Réparer des fichiers abîmés : fichiers synthétiques abîmés volontairement (coupure, octets aléatoires,
en-tête effacé). La copie réparée doit s'ouvrir et l'original rester intact."""
import hashlib
import io
import os
import random
import re
import shutil
import struct
import subprocess
import zipfile

import pytest

from mosaik_outils import plugin, reparation


def _ecrit(tmp_path, nom, data):
    p = tmp_path / nom
    p.write_bytes(data)
    return str(p)


def _sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _repare(fichier, **kw):
    avant = _sha(fichier)
    r = reparation.reparer(fichier, **kw)
    assert _sha(fichier) == avant                       # l'original n'est jamais modifié
    return r


# ---------------------------------------------------------------- JPEG
def _jpeg(graine, w=160, h=120):
    Image = pytest.importorskip("PIL.Image")
    rnd = random.Random(graine)
    img = Image.new("RGB", (w, h))
    img.putdata([(x * 255 // w, y * 255 // h, rnd.randrange(256)) for y in range(h) for x in range(w)])
    b = io.BytesIO()
    img.save(b, "JPEG", quality=85)
    return b.getvalue()


def _ouvre_image(p):
    Image = pytest.importorskip("PIL.Image")
    with Image.open(p) as im:
        im.load()
        return im.size


def _fin_entete_jpeg(data):
    i = data.find(b"\xff\xda")
    return i + 2 + struct.unpack(">H", data[i + 2:i + 4])[0]


def test_jpeg_coupe(tmp_path):
    j = _jpeg(1)
    f = _ecrit(tmp_path, "IMG_0001_partiel.jpg", j[:len(j) * 6 // 10])
    r = _repare(f)
    assert r["ok"], r
    assert r["sortie"].endswith("IMG_0001_repare.jpg") and os.path.isfile(r["rapport"])
    assert open(r["sortie"], "rb").read().endswith(b"\xff\xd9")
    assert _ouvre_image(r["sortie"]) == (160, 120)
    assert any("coupé" in x for x in r["lignes"])
    rap = open(r["rapport"], encoding="utf-8").read()
    assert "Corrigé" in rap and "Perdu" in rap and "n'a pas été modifié" in rap


def test_jpeg_octets_aleatoires_et_marqueurs_invalides(tmp_path):
    j = bytearray(_jpeg(2))
    a = _fin_entete_jpeg(j) + 200
    rnd = random.Random(7)
    j[a:a + 400] = bytes(rnd.randrange(256) for _ in range(400))
    j[a + 500:a + 502] = b"\xff\xc8"                     # marqueur interdit au milieu de l'image
    j[a + 900:a + 902] = b"\xff\x5a"
    f = _ecrit(tmp_path, "abime.jpg", bytes(j))
    r = _repare(f)
    assert r["ok"], r
    assert any("marqueur" in x for x in r["lignes"])
    assert _ouvre_image(r["sortie"]) == (160, 120)


def test_jpeg_entete_efface_avec_reference(tmp_path):
    j = bytearray(_jpeg(3))
    fin = _fin_entete_jpeg(j)
    j[:fin] = bytes(fin)                                 # en-tête effacé (zéros)
    f = _ecrit(tmp_path, "efface.jpg", bytes(j))
    sans = _repare(f)
    assert not sans["ok"] and "référence" in sans["message"]
    ref = _ecrit(tmp_path, "saine.jpg", _jpeg(4))
    r = _repare(f, reference=ref)
    assert r["ok"], r
    assert _ouvre_image(r["sortie"]) == (160, 120)
    assert any("référence" in x for x in r["lignes"]) and any("EXIF" in x for x in r["lignes"])


def test_jpeg_entete_absent_fragment(tmp_path):
    j = _jpeg(5)
    f = _ecrit(tmp_path, "fragment.jpg", j[_fin_entete_jpeg(j):])
    r = _repare(f, reference=_ecrit(tmp_path, "ref.jpg", _jpeg(6)))
    assert r["ok"] and _ouvre_image(r["sortie"]) == (160, 120)


def test_fichier_sain_rien_a_faire(tmp_path):
    f = _ecrit(tmp_path, "sain.jpg", _jpeg(8))
    r = _repare(f)
    assert r["ok"] and not r["sortie"] and "aucun dommage" in r["message"]
    assert os.listdir(str(tmp_path)) == ["sain.jpg"]


# ---------------------------------------------------------------- PNG
def _png(graine, w=120, h=90, **kw):
    Image = pytest.importorskip("PIL.Image")
    PngImagePlugin = pytest.importorskip("PIL.PngImagePlugin")
    rnd = random.Random(graine)
    img = Image.new("RGBA", (w, h))
    img.putdata([(x * 2 % 256, y * 2 % 256, rnd.randrange(256), 255) for y in range(h) for x in range(w)])
    info = PngImagePlugin.PngInfo()
    info.add_text("Commentaire", "Mosaïk")
    b = io.BytesIO()
    img.save(b, "PNG", pnginfo=info, **kw)
    return b.getvalue()


def _blocs_png(data):
    p, out = 8, []
    while p + 12 <= len(data):
        n = struct.unpack(">I", data[p:p + 4])[0]
        out.append((data[p + 4:p + 8], p, p + 12 + n))
        p += 12 + n
    return out


def test_png_crc_bloc_abime_et_iend_absent(tmp_path):
    d = bytearray(_png(1))
    blocs = _blocs_png(bytes(d))
    ihdr = [b for b in blocs if b[0] == b"IHDR"][0]
    d[ihdr[2] - 1] ^= 0xFF                               # CRC de l'en-tête faux
    txt = [b for b in blocs if b[0] == b"tEXt"][0]
    d[txt[1] + 10] ^= 0x55                               # bloc annexe abîmé
    iend = [b for b in blocs if b[0] == b"IEND"][0]
    f = _ecrit(tmp_path, "img.png", bytes(d[:iend[1]]))
    r = _repare(f)
    assert r["ok"], r
    lignes = "\n".join(r["lignes"])
    assert "CRC" in lignes and "IEND" in lignes and "tEXt" in lignes
    assert _ouvre_image(r["sortie"]) == (120, 90)


@pytest.mark.parametrize("entrelace", [False, True])
def test_png_coupe(tmp_path, entrelace):
    Image = pytest.importorskip("PIL.Image")
    img = Image.new("RGB", (100, 80))
    rnd = random.Random(3)
    img.putdata([(rnd.randrange(256), x, y) for y in range(80) for x in range(100)])
    b = io.BytesIO()
    img.save(b, "PNG", interlace=1 if entrelace else 0) if entrelace else img.save(b, "PNG")
    d = b.getvalue()
    f = _ecrit(tmp_path, "coupe.png", d[:len(d) // 2])
    r = _repare(f)
    assert r["ok"], r
    assert any("noir" in x for x in r["lignes"])
    assert _ouvre_image(r["sortie"]) == (100, 80)


def test_png_octets_aleatoires_dans_les_donnees(tmp_path):
    d = bytearray(_png(4))
    idat = [b for b in _blocs_png(bytes(d)) if b[0] == b"IDAT"][0]
    rnd = random.Random(9)
    a = idat[1] + 8 + (idat[2] - idat[1]) // 3
    d[a:a + 300] = bytes(rnd.randrange(256) for _ in range(300))
    f = _ecrit(tmp_path, "bruit.png", bytes(d))
    r = _repare(f)
    assert r["ok"], r
    assert _ouvre_image(r["sortie"]) == (120, 90)


def test_png_entete_efface_avec_reference(tmp_path):
    d = bytearray(_png(5))
    d[:33] = bytes(33)                                   # signature et IHDR effacés
    f = _ecrit(tmp_path, "sans_entete.png", bytes(d))
    assert not _repare(f)["ok"]
    r = _repare(f, reference=_ecrit(tmp_path, "ref.png", _png(6)))
    assert r["ok"], r
    assert _ouvre_image(r["sortie"]) == (120, 90)


# ---------------------------------------------------------------- MP4 / MOV
def _b(typ, payload):
    return struct.pack(">I4s", 8 + len(payload), typ) + payload


def _video(graine, images=40, son=True, moov_en_tete=False):
    """Vidéo synthétique : piste H.264 (unités NAL de 4 octets) et, en option, piste audio entrelacée."""
    rnd = random.Random(graine)
    sps, pps = b"\x67\x64\x00\x1f" + bytes(rnd.randrange(256) for _ in range(8)), b"\x68\xeb\xe3\xcb"
    nal = lambda t, n: struct.pack(">I", n) + bytes([t, 0x88 if t == 0x65 else 0x9a]) + \
        bytes(rnd.randrange(256) for _ in range(n - 2))   # noqa: E731
    vid = []
    for i in range(images):
        if i % 10 == 0:
            vid.append(struct.pack(">I", len(sps)) + sps + struct.pack(">I", len(pps)) + pps + nal(0x65, rnd.randrange(800, 1500)))
        else:
            vid.append(nal(0x41, rnd.randrange(150, 600)))
    aud = [bytes(rnd.randrange(256) for _ in range(rnd.randrange(200, 300))) for _ in range(images // 4)] if son else []

    def construit(base):
        corps, ov, oa = b"", [], []
        for i, v in enumerate(vid):
            ov.append(base + len(corps))
            corps += v
            if son and i % 4 == 3:
                oa.append(base + len(corps))
                corps += aud[i // 4]
        return corps, ov, oa

    def stbl(entree, tailles, offs, durees, sync=None):
        n = len(tailles)
        t = _b(b"stsd", struct.pack(">II", 0, 1) + entree)
        t += _b(b"stts", struct.pack(">IIII", 0, 1, n, durees))
        if sync:
            t += _b(b"stss", struct.pack(">II", 0, len(sync)) + b"".join(struct.pack(">I", s) for s in sync))
        t += _b(b"stsz", struct.pack(">III", 0, 0, n) + b"".join(struct.pack(">I", x) for x in tailles))
        t += _b(b"stsc", struct.pack(">IIIII", 0, 1, 1, 1, 1))
        t += _b(b"stco", struct.pack(">II", 0, n) + b"".join(struct.pack(">I", x) for x in offs))
        return _b(b"stbl", t)

    def trak(tid, hdlr, entree, tailles, offs, duree, sync=None):
        tkhd = struct.pack(">IIIII", 7, 0, 0, tid, 0) + struct.pack(">I", 0) + bytes(60)
        mdhd = struct.pack(">IIIIIHH", 0, 0, 0, 1000, 0, 0x55c4, 0)
        hd = _b(b"hdlr", struct.pack(">II4s", 0, 0, hdlr) + bytes(13))
        minf = _b(b"minf", _b(b"vmhd", bytes(12)) + _b(b"dinf", _b(b"dref", struct.pack(">II", 0, 1) + _b(b"url ", b"\0\0\0\1")))
                  + stbl(entree, tailles, offs, duree, sync))
        return _b(b"trak", _b(b"tkhd", tkhd) + _b(b"mdia", _b(b"mdhd", mdhd) + hd + minf))

    avcc = _b(b"avcC", bytes([1, 0x64, 0, 0x1f, 0xff, 0xe1]) + struct.pack(">H", len(sps)) + sps + b"\x01"
              + struct.pack(">H", len(pps)) + pps)
    avc1 = b"avc1" + bytes(6) + b"\0\1" + bytes(16) + struct.pack(">HH", 320, 240) + bytes(50) + avcc
    avc1 = struct.pack(">I", 4 + len(avc1)) + avc1
    mp4a = b"mp4a" + bytes(6) + b"\0\1" + bytes(20)
    mp4a = struct.pack(">I", 4 + len(mp4a)) + mp4a
    sync = [i + 1 for i in range(images) if i % 10 == 0]

    def moov(base):
        corps, ov, oa = construit(base)
        m = _b(b"mvhd", struct.pack(">IIIII", 0, 0, 0, 1000, images * 40) + bytes(80))
        m += trak(1, b"vide", avc1, [len(v) for v in vid], ov, 40, sync)
        if son:
            m += trak(2, b"soun", mp4a, [len(a) for a in aud], oa, 1024)
        return _b(b"moov", m), corps

    ftyp = _b(b"ftyp", b"isom\0\0\2\0isomavc1")
    if moov_en_tete:
        mv, corps = moov(0)
        mv, corps = moov(len(ftyp) + len(mv) + 8)
        return ftyp + mv + _b(b"mdat", corps), vid
    corps = construit(0)[0]
    mv, corps = moov(len(ftyp) + 8)
    return ftyp + _b(b"mdat", corps) + mv, vid


def _index_video(data):
    """Lecture simple du MP4 réparé : boîtes de premier niveau, puis (décalage, taille) des images vidéo."""
    p, top = 0, {}
    while p + 8 <= len(data):
        n, t = struct.unpack(">I4s", data[p:p + 8])
        if n == 1:
            n = struct.unpack(">Q", data[p + 8:p + 16])[0]
        assert n >= 8 and p + n <= len(data), (t, p, n)
        top[t] = (p, n)
        p += n
    assert p == len(data) and list(top)[:3] == [b"ftyp", b"moov", b"mdat"]
    moov = reparation._arbre(data, top[b"moov"][0] + 8, top[b"moov"][0] + top[b"moov"][1])
    pistes = [c for c in moov if c[0] == b"trak"]
    vid = [t for t in pistes if reparation._gestionnaire(t) == b"vide"][0]
    ech = reparation._echantillons(reparation._chemin(vid[1], b"mdia", b"minf", b"stbl"))
    m0, mn = top[b"mdat"]
    assert all(m0 + 8 <= e[0] and e[0] + e[1] <= m0 + mn for e in ech)
    return ech, len(pistes)


def test_mp4_moov_absent_reconstruit_avec_reference(tmp_path):
    data, vid = _video(1)
    coupe = data.find(b"moov") - 4 - 3000                # tournage interrompu : ni fin ni index
    f = _ecrit(tmp_path, "VID_0001.mp4", data[:coupe])
    sans = _repare(f)
    assert not sans["ok"] and "référence" in sans["message"]
    ref = _ecrit(tmp_path, "ref.mp4", _video(2)[0])
    r = _repare(f, reference=ref)
    assert r["ok"], r
    out = open(r["sortie"], "rb").read()
    ech, nb = _index_video(out)
    attendu = [v for v in vid if data.find(v) + len(v) <= coupe]
    assert nb == 1 and [out[e[0]:e[0] + e[1]] for e in ech] == attendu
    assert [i for i, e in enumerate(ech) if e[3]] == [i for i in range(len(attendu)) if i % 10 == 0]
    lignes = "\n".join(r["lignes"])
    assert "moov" in lignes and "son" in lignes


def test_mp4_moov_deplace(tmp_path):
    data, vid = _video(3)
    i = data.find(b"mdat") - 4
    rnd = random.Random(1)
    abime = data[:i] + bytes(rnd.randrange(256) for _ in range(64)) + data[i:]   # zone parasite avant mdat
    # les décalages d'origine ne correspondent plus : on corrige le moov pour la vidéo « déplacée »
    f = _ecrit(tmp_path, "deplace.mov", abime)
    r = _repare(f)
    assert r["ok"], r
    assert any("moov" in x for x in r["lignes"])
    out = open(r["sortie"], "rb").read()
    ech, nb = _index_video(out)
    assert nb == 2 and len(ech) == len(vid)


def test_mp4_index_en_tete_mdat_coupe(tmp_path):
    data, vid = _video(4, son=False, moov_en_tete=True)
    f = _ecrit(tmp_path, "rapide.mp4", data[:len(data) - 5000])
    r = _repare(f)
    assert r["ok"], r
    out = open(r["sortie"], "rb").read()
    ech, _ = _index_video(out)
    assert 0 < len(ech) < len(vid) and [out[e[0]:e[0] + e[1]] for e in ech] == vid[:len(ech)]
    assert any("coupure" in x for x in r["lignes"])


def test_mp4_sain(tmp_path):
    f = _ecrit(tmp_path, "sain.mp4", _video(5)[0])
    r = _repare(f)
    assert r["ok"] and not r["sortie"]


# ---------------------------------------------------------------- ZIP, Office, OpenDocument
def _docx():
    rnd, b = random.Random(1), io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>" * 20)
        z.writestr("_rels/.rels", "<Relationships/>" * 20)
        z.writestr("word/document.xml", "<w:document>" + "Bonjour Boussu " * 300 + "</w:document>")
        z.writestr("word/media/image1.bin", bytes(rnd.randrange(256) for _ in range(5000)))
        z.writestr("word/styles.xml", "<w:styles/>" * 50)
    return b.getvalue()


def test_docx_repertoire_central_perdu_et_entree_abimee(tmp_path):
    d = bytearray(_docx())
    cd = d.find(b"PK\x01\x02")
    img = d.find(b"word/media/image1.bin")
    d[img + 60:img + 80] = bytes(20)                     # données de l'image abîmées
    f = _ecrit(tmp_path, "rapport.docx", bytes(d[:cd + 10]))  # répertoire central coupé
    r = _repare(f)
    assert r["ok"], r
    assert r["sortie"].endswith(".docx")
    with zipfile.ZipFile(r["sortie"]) as z:
        assert z.testzip() is None
        noms = z.namelist()
        assert noms[0] == "[Content_Types].xml" and "word/document.xml" in noms and "word/media/image1.bin" not in noms
        assert b"Bonjour Boussu" in z.read("word/document.xml")
    lignes = "\n".join(r["lignes"])
    assert "image1.bin" in lignes and "répertoire central" in lignes


def test_odt_coupe_mimetype_en_tete(tmp_path):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        z.writestr("content.xml", "<office:document-content/>" * 30, zipfile.ZIP_DEFLATED)
        z.writestr("styles.xml", "<x/>" * 3000, zipfile.ZIP_DEFLATED)
    d = b.getvalue()
    f = _ecrit(tmp_path, "lettre.bin", d[:d.find(b"styles.xml") + 15])
    r = _repare(f)
    assert r["ok"] and r["sortie"].endswith(".odt"), r
    with zipfile.ZipFile(r["sortie"]) as z:
        i = z.infolist()[0]
        assert i.filename == "mimetype" and i.compress_type == zipfile.ZIP_STORED
        assert z.namelist() == ["mimetype", "content.xml"]


def test_zip_descripteur_de_donnees(tmp_path):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:      # écrit en flux : bit 3 + descripteur
        with z.open("a.txt", "w") as h:
            h.write(b"abc" * 1000)
        with z.open("b.txt", "w") as h:
            h.write(b"xyz" * 1000)
    d = b.getvalue()
    f = _ecrit(tmp_path, "flux.zip", d[:d.find(b"PK\x01\x02")])
    r = _repare(f)
    assert r["ok"], r
    with zipfile.ZipFile(r["sortie"]) as z:
        assert z.read("b.txt") == b"xyz" * 1000 and z.testzip() is None


# ---------------------------------------------------------------- PDF
def _pdf():
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            None,
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Producer (Mosaik) >>"]
    flux = b"BT /F1 12 Tf 20 100 Td (Bonjour Boussu) Tj ET"
    objs[3] = b"<< /Length %d >>\nstream\n" % len(flux) + flux + b"\nendstream"
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)
    return out


def _lit_pdf(data):
    """Lecture simple : startxref -> table xref -> chaque objet utilisé est bien à sa place ; catalogue -> pages."""
    s = data.rfind(b"startxref")
    off = int(data[s + 9:].split()[0])
    assert data[off:off + 4] == b"xref" and data.rstrip().endswith(b"%%EOF")
    m = re.match(rb"xref\s+0\s+(\d+)\s+", data[off:])
    n, p = int(m.group(1)), off + m.end()
    objs = {}
    for i in range(n):
        e = data[p + 20 * i:p + 20 * i + 20]
        assert len(e) == 20 and e.endswith(b" \n")
        if e[17:18] == b"n":
            o = int(e[:10])
            assert data[o:].startswith(b"%d %d obj" % (i, int(e[11:16])))
            objs[i] = data[o:data.find(b"endobj", o)]
    tr = data[data.find(b"trailer", p):s]
    racine = int(re.search(rb"/Root (\d+) 0 R", tr).group(1))
    assert b"/Catalog" in objs[racine]
    return objs


def test_pdf_fin_coupee(tmp_path):
    d = _pdf()
    f = _ecrit(tmp_path, "facture.pdf", d[:d.find(b"xref") + 30])
    r = _repare(f)
    assert r["ok"], r
    out = open(r["sortie"], "rb").read()
    objs = _lit_pdf(out)
    assert len(objs) == 6 and b"Bonjour Boussu" in objs[4]
    assert b"/Info 6 0 R" in out
    if shutil.which("qpdf"):
        assert subprocess.run(["qpdf", "--check", r["sortie"]], capture_output=True).returncode == 0


def test_pdf_longueur_fausse_et_objet_detruit(tmp_path):
    d = _pdf().replace(b"/Length 45", b"/Length 9999")
    i = d.find(b"6 0 obj")
    rnd = random.Random(2)
    d = d[:i + 10] + bytes(rnd.randrange(1, 256) for _ in range(40)).replace(b"endobj", b"x") + \
        d[d.find(b"endobj", i) + 6:]
    f = _ecrit(tmp_path, "abime.pdf", d)
    r = _repare(f)
    assert r["ok"], r
    lignes = "\n".join(r["lignes"])
    assert "Longueur de flux" in lignes and "objet" in lignes
    objs = _lit_pdf(open(r["sortie"], "rb").read())
    assert b"/Length 45" in objs[4] and 6 not in objs


def test_pdf_entete_efface(tmp_path):
    d = _pdf()
    f = _ecrit(tmp_path, "sans_entete.pdf", bytes(9) + d[9:d.find(b"xref")])
    r = _repare(f)
    assert r["ok"], r
    out = open(r["sortie"], "rb").read()
    assert out.startswith(b"%PDF-1.7") and len(_lit_pdf(out)) == 6


def test_pdf_sain(tmp_path):
    r = _repare(_ecrit(tmp_path, "sain.pdf", _pdf()))
    assert r["ok"] and not r["sortie"]


# ---------------------------------------------------------------- outil et sécurité
def test_outil_ecran_et_action(tmp_path):
    assert plugin.OUTILS["reparation"] is reparation
    code, e = plugin._ecran({"id": "reparation"})
    assert code == 200 and [c["id"] for c in e["champs"]] == ["fichier", "reference", "dossier"]
    assert {a["id"] for a in e["actions"]} == {"analyser", "reparer"}
    j = _jpeg(9)
    f = _ecrit(tmp_path, "x_partiel.jpg", j[:len(j) // 2])
    code, r = plugin._action({"id": "reparation", "action": "analyser", "valeurs": {"fichier": f}})
    assert code == 200 and r["ok"] and not r["sortie"] and os.listdir(str(tmp_path)) == ["x_partiel.jpg"]
    dest = tmp_path / "sortie"
    dest.mkdir()
    code, r = plugin._action({"id": "reparation", "action": "reparer", "valeurs": {"fichier": '"%s"' % f, "dossier": str(dest)}})
    assert r["ok"] and os.path.dirname(r["sortie"]) == str(dest)
    r2 = reparation.reparer(f, dossier=str(dest))
    assert r2["sortie"] != r["sortie"]                   # jamais d'écrasement d'une copie existante


def test_entrees_refusees(tmp_path):
    assert not reparation.reparer(str(tmp_path / "absent.jpg"))["ok"]
    f = _ecrit(tmp_path, "inconnu.xyz", b"rien de connu ici" * 10)
    assert "non pris en charge" in reparation.reparer(f)["message"]
    assert not reparation.reparer(_ecrit(tmp_path, "vide.jpg", b""))["ok"]
    j = _ecrit(tmp_path, "a.jpg", b"\0" * 100)
    assert not reparation.reparer(j, reference=j)["ok"]
    assert reparation.action("formater", {})["ok"] is False
