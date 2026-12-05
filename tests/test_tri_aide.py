"""Aide au tri des photos : doublons visuels (dHash), photos floues, EXIF, rangement en copie.

Toutes les images sont fabriquées par le test (PNG écrits à la main avec zlib ; JPEG par Pillow, présent en CI,
avec bloc EXIF écrit à la main). Rien n'est lu en dehors de tmp_path.
"""
import io
import os
import random
import struct
import time
import zlib

import pytest

from turbo import tri_aide as ta


# ───────────────────────────── fabrication d'images ─────────────────────────────

def scene(seed, w=160, h=120):
    """Image « photo » synthétique : fond uni + rectangles colorés (RGB, liste de lignes de tuples)."""
    r = random.Random(seed)
    fond = r.randrange(256)
    px = [[(fond, fond, fond)] * w for _ in range(h)]
    for _ in range(25):
        x0, y0 = r.randrange(w - 10), r.randrange(h - 10)
        x1, y1 = min(w, x0 + r.randrange(8, 50)), min(h, y0 + r.randrange(8, 50))
        c = (r.randrange(256), r.randrange(256), r.randrange(256))
        for y in range(y0, y1):
            for x in range(x0, x1):
                px[y][x] = c
    return px


def flou(px, passes=8):
    """Flou de boîte (séparable 3 + 3) répété : effondre la variance du Laplacien."""
    h, w = len(px), len(px[0])
    for _ in range(passes):
        mid = [[tuple(sum(px[y][min(w - 1, max(0, x + d))][c] for d in (-1, 0, 1)) // 3 for c in range(3))
                for x in range(w)] for y in range(h)]
        px = [[tuple(sum(mid[min(h - 1, max(0, y + d))][x][c] for d in (-1, 0, 1)) // 3 for c in range(3))
               for x in range(w)] for y in range(h)]
    return px


def png(px, filtre=0, gris=False, exif=None):
    """PNG 8 bits (RGB, ou gris) écrit à la main ; filtre PNG 0..4 appliqué à toutes les lignes."""
    h, w = len(px), len(px[0])
    bpp = 1 if gris else 3
    lignes, prec = [], bytes(w * bpp)
    for y in range(h):
        brut = bytes(p[0] for p in px[y]) if gris else bytes(c for p in px[y] for c in p)
        f = bytearray()
        for i in range(len(brut)):
            a = brut[i - bpp] if i >= bpp else 0
            b = prec[i]
            c = prec[i - bpp] if i >= bpp else 0
            if filtre == 0:
                pr = 0
            elif filtre == 1:
                pr = a
            elif filtre == 2:
                pr = b
            elif filtre == 3:
                pr = (a + b) >> 1
            else:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if pa <= pb and pa <= pc else b if pb <= pc else c
            f.append((brut[i] - pr) & 255)
        lignes.append(bytes([filtre]) + bytes(f))
        prec = brut

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0 if gris else 2, 0, 0, 0))
    if exif:
        out += chunk(b"eXIf", exif)
    return out + chunk(b"IDAT", zlib.compress(b"".join(lignes))) + chunk(b"IEND", b"")


def tiff(date=None, make=None, model=None, miniature=None, big=False):
    """Bloc TIFF/EXIF minimal (petit ou grand boutiste) avec Make, Model, DateTimeOriginal, miniature."""
    e = ">" if big else "<"
    ascii_ = lambda s: s.encode() + b"\x00"  # noqa: E731
    ifd0 = []                                   # (tag, type, nombre, donnée brute)
    if make:
        ifd0.append((0x010F, 2, ascii_(make)))
    if model:
        ifd0.append((0x0110, 2, ascii_(model)))
    if date:
        ifd0.append((0x8769, 4, None))
    ifd0.sort(key=lambda t: t[0])
    n0 = len(ifd0)
    base = 8
    taille_ifd0 = 2 + 12 * n0 + 4
    sub_off = base + taille_ifd0
    sub = b""
    data_area = b""
    ifd1_off = 0
    # position des données hors-ligne : après l'IFD0, le sous-IFD, puis l'IFD1
    sub_size = 2 + 12 + 4 if date else 0
    ifd1_size = 2 + 12 * 2 + 4 if miniature else 0
    cursor = base + taille_ifd0 + sub_size + ifd1_size
    entries = b""
    for tag, typ, raw in ifd0:
        if tag == 0x8769:
            entries += struct.pack(e + "HHII", tag, 4, 1, sub_off)
        elif len(raw) <= 4:
            entries += struct.pack(e + "HHI", tag, typ, len(raw)) + raw.ljust(4, b"\x00")
        else:
            entries += struct.pack(e + "HHII", tag, typ, len(raw), cursor)
            data_area += raw
            cursor += len(raw)
    if miniature:
        ifd1_off = base + taille_ifd0 + sub_size
    ifd0_b = struct.pack(e + "H", n0) + entries + struct.pack(e + "I", ifd1_off)
    if date:
        raw = ascii_(date)
        sub = struct.pack(e + "H", 1) + struct.pack(e + "HHII", 0x9003, 2, len(raw), cursor) + struct.pack(e + "I", 0)
        data_area += raw
        cursor += len(raw)
    ifd1_b = b""
    if miniature:
        ifd1_b = struct.pack(e + "H", 2) + struct.pack(e + "HHII", 0x0201, 4, 1, cursor) \
            + struct.pack(e + "HHII", 0x0202, 4, 1, len(miniature)) + struct.pack(e + "I", 0)
        data_area += miniature
    return (b"II" if not big else b"MM") + struct.pack(e + "HI", 42, 8) + ifd0_b + sub + ifd1_b + data_area


def jpeg(px, qualite=90, exif=None, **kw):
    PIL = pytest.importorskip("PIL.Image")
    im = PIL.new("RGB", (len(px[0]), len(px)))
    im.putdata([c for ligne in px for c in ligne])
    b = io.BytesIO()
    im.save(b, "JPEG", quality=qualite, **kw)
    d = b.getvalue()
    if exif:                                   # insère l'APP1 Exif juste après SOI
        seg = b"Exif\x00\x00" + exif
        d = d[:2] + b"\xff\xe1" + struct.pack(">H", len(seg) + 2) + seg + d[2:]
    return d


def ecrire(chemin, octets):
    os.makedirs(os.path.dirname(str(chemin)), exist_ok=True)
    with open(str(chemin), "wb") as f:
        f.write(octets)
    return str(chemin)


# ───────────────────────────── EXIF ─────────────────────────────

def test_parse_date_exif():
    assert ta.parse_date_exif("2023:07:14 18:30:05") == (2023, 7, 14)
    assert ta.parse_date_exif("2023-07-14T18:30:05") == (2023, 7, 14)
    assert ta.parse_date_exif("0000:00:00 00:00:00") is None
    assert ta.parse_date_exif("2023:13:01 00:00:00") is None
    assert ta.parse_date_exif("n'importe quoi") is None and ta.parse_date_exif(None) is None


@pytest.mark.parametrize("big", [False, True])
def test_lire_tiff_date_appareil_miniature(big):
    t = tiff("2021:03:09 10:11:12", "Canon", "Canon EOS 80D", miniature=b"\xff\xd8MINI\xff\xd9", big=big)
    r = ta.lire_tiff(t)
    assert r["date"] == (2021, 3, 9) and r["make"] == "Canon" and r["model"] == "Canon EOS 80D"
    assert r["miniature"] == b"\xff\xd8MINI\xff\xd9"


def test_lire_tiff_robuste():
    assert ta.lire_tiff(b"")["date"] is None
    assert ta.lire_tiff(b"XX\x2a\x00\x08\x00\x00\x00")["date"] is None
    t = tiff("2021:03:09 10:11:12", "A", "B")
    rng = random.Random(3)
    for _ in range(200):                       # TIFF corrompu : jamais d'exception
        m = bytearray(t)
        for _ in range(4):
            m[rng.randrange(len(m))] = rng.randrange(256)
        ta.lire_tiff(bytes(m[:rng.randrange(8, len(m) + 1)]))


# ───────────────────────────── décodage ─────────────────────────────

@pytest.mark.parametrize("f", [0, 1, 2, 3, 4])
def test_png_tous_les_filtres(f):
    px = scene(1, 40, 30)
    w, h, lignes = ta.decoder_png(png(px, filtre=f))
    assert (w, h) == (40, 30)
    for y in (0, 7, 29):
        for x in (0, 13, 39):
            r, g, b = px[y][x]
            assert lignes[y][x] == (r * 299 + g * 587 + b * 114) // 1000


def test_png_gris_et_refus():
    px = [[(v, v, v) for v in range(0, 200, 5)] for _ in range(6)]
    w, h, lignes = ta.decoder_png(png(px, gris=True))
    assert lignes[2][3] == 15
    with pytest.raises(ta.NonAnalysable):
        ta.decoder_png(b"pas un png")
    with pytest.raises(ta.NonAnalysable):
        ta.decoder_png(png(px)[:-30])          # tronqué
    with pytest.raises(ta.NonAnalysable):
        ta.decoder_png(png(scene(1, 40, 30)), max_pixels=100)


def test_png_entrelace_non_pris_en_charge():
    d = bytearray(png(scene(1, 20, 20)))
    d[8 + 8 + 12] = 1                          # octet « interlace » du IHDR
    with pytest.raises(ta.NonAnalysable):
        ta.decoder_png(bytes(d))


def test_jpeg_decode_proche_de_pillow():
    PIL = pytest.importorskip("PIL.Image")
    px = scene(2, 160, 120)
    for sous in (0, 2):                        # 4:4:4 puis 4:2:0
        d = jpeg(px, subsampling=sous)
        w, h, lignes = ta.decoder_jpeg(d)
        assert (w, h) == (80, 60)
        ref = PIL.open(io.BytesIO(d)).convert("L").resize((80, 60), PIL.BOX)
        ecart = sum(abs(ref.getpixel((x, y)) - lignes[y][x]) for y in range(0, 60, 2) for x in range(0, 80, 2)) / (30 * 40)
        assert ecart < 4, ecart


def test_jpeg_gris_et_dimensions_impaires():
    PIL = pytest.importorskip("PIL.Image")
    im = PIL.new("L", (53, 37), 90)
    for x in range(53):
        im.putpixel((x, 5), 250)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=95)
    w, h, lignes = ta.decoder_jpeg(b.getvalue())
    assert (w, h) == (27, 19) and len(lignes) == 19 and len(lignes[0]) == 27


def test_jpeg_refus_progressif_tronque_et_grand():
    px = scene(2, 96, 96)
    with pytest.raises(ta.NonAnalysable):
        ta.decoder_jpeg(jpeg(px, progressive=True))
    d = jpeg(px)
    with pytest.raises(ta.NonAnalysable):
        ta.decoder_jpeg(d[:len(d) // 2])
    with pytest.raises(ta.NonAnalysable):
        ta.decoder_jpeg(d, max_pixels=100)
    with pytest.raises(ta.NonAnalysable):
        ta.decoder_jpeg(b"\xff\xd8\xff\xd9")


def test_jpeg_donnees_corrompues_sans_exception_inattendue():
    d = jpeg(scene(4, 64, 64))
    rng = random.Random(9)
    for _ in range(60):
        m = bytearray(d)
        for _ in range(6):
            m[rng.randrange(2, len(m))] = rng.randrange(256)
        try:
            ta.decoder_jpeg(bytes(m))
        except ta.NonAnalysable:
            pass
        except (struct.error, ValueError, IndexError):
            pass                               # attrapées par analyser_image


# ───────────────────────────── empreinte, netteté, doublons ─────────────────────────────

def gris_de(px):
    return [bytearray((p[0] * 299 + p[1] * 587 + p[2] * 114) // 1000 for p in ligne) for ligne in px], len(px[0]), len(px)


def test_nettete_nette_contre_floue():
    px = scene(5)
    n, w, h = gris_de(px)
    f, _, _ = gris_de(flou(px))
    vn, vf = ta.nettete_laplacien(n, w, h), ta.nettete_laplacien(f, w, h)
    assert vn > ta.SEUIL_FLOU * 5 and vf < ta.SEUIL_FLOU and vn > vf * 10
    assert ta.nettete_laplacien([bytearray(4)] * 4, 4, 4) is None      # trop petite


def test_dhash_stable_et_discriminant():
    a, w, h = gris_de(scene(6))
    b, _, _ = gris_de(scene(7))
    ha, hb = ta.dhash(a, w, h), ta.dhash(b, w, h)
    assert ha == ta.dhash(a, w, h) and 0 <= ha < 1 << 64
    assert ta.distance(ha, hb) > 12
    # même image réduite de moitié : proche
    petit = [bytearray(r[0::2]) for r in a[0::2]]
    assert ta.distance(ha, ta.dhash(petit, w // 2, h // 2)) <= ta.SEUIL_DOUBLON


def test_distance():
    assert ta.distance(0b1011, 0b0001) == 2 and ta.distance(5, 5) == 0


def test_grouper_doublons():
    base = 0x0F0F_3C3C_A5A5_1234
    h = {"a": base, "b": base ^ 0b11, "c": base ^ (1 << 40) ^ (1 << 3), "loin": ~base & (2 ** 64 - 1),
         "x": 0x1234_5678_9ABC_DEF0}
    groupes = ta.grouper_doublons(h)
    assert groupes == [["a", "b", "c"]]
    assert ta.grouper_doublons({"a": base, "b": base ^ 0b111111}, seuil=5) == []
    assert ta.grouper_doublons({"a": base, "b": base ^ 0b111111}, seuil=7) == [["a", "b"]]


def test_grouper_doublons_images_pauvres_exact_seulement():
    pauvre = 0
    h = {"n1": pauvre, "n2": pauvre, "n3": 0b1, "n4": 0b11}
    assert ta.grouper_doublons(h) == [["n1", "n2"]]      # identiques : oui ; proches mais vides : non
    assert ta.grouper_doublons({}) == []


# ───────────────────────────── analyse de fichiers ─────────────────────────────

def test_analyser_image_png_flou_et_date(tmp_path):
    ex = tiff("2019:12:25 08:00:00", "Nikon", "Nikon D90")
    net = ecrire(tmp_path / "net.png", png(scene(8), exif=ex))
    flo = ecrire(tmp_path / "flou.png", png(flou(scene(8))))
    a, b = ta.analyser_image(net), ta.analyser_image(flo)
    assert a["ok"] and a["format"] == "png" and a["flou"] is False and a["nettete_source"] == "image"
    assert a["date"] == "2019-12-25" and a["appareil"] == "Nikon D90"
    assert b["ok"] and b["flou"] is True and b["date"] is None and b["appareil"] is None
    assert len(a["dhash"]) == 16


def test_analyser_image_jpeg_exif_et_extension_trompeuse(tmp_path):
    ex = tiff("2020:01:02 03:04:05", "SONY", "ILCE-7M3")
    p = ecrire(tmp_path / "IMG.dat", jpeg(scene(9), exif=ex))     # l'extension ne compte pas : les octets décident
    r = ta.analyser_image(p)
    assert r["ok"] and r["format"] == "jpeg" and r["date"] == "2020-01-02" and r["appareil"] == "SONY ILCE-7M3"


def test_jpeg_grand_repli_sur_miniature_exif(tmp_path, monkeypatch):
    mini = jpeg(scene(10, 96, 72))
    p = ecrire(tmp_path / "grand.jpg", jpeg(scene(10, 160, 120), exif=tiff("2018:06:01 00:00:00", miniature=mini)))
    monkeypatch.setattr(ta, "MAX_PIXELS_JPEG", 8000)               # force « trop grande »
    r = ta.analyser_image(p)
    assert r["ok"] and r["nettete_source"] == "miniature" and r["date"] == "2018-06-01"
    sans = ecrire(tmp_path / "sans.jpg", jpeg(scene(10, 160, 120)))
    r2 = ta.analyser_image(sans)
    assert not r2["ok"] and "trop grande" in r2["raison"] and r2["dhash"] is None


def test_non_analysees_raisons_claires(tmp_path):
    assert "format non reconnu" in ta.analyser_image(ecrire(tmp_path / "a.jpg", b"GIF89a...."))["raison"]
    d = jpeg(scene(11))
    r = ta.analyser_image(ecrire(tmp_path / "t.jpg", d[:len(d) // 2]))
    assert not r["ok"] and "tronqu" in r["raison"]
    assert "illisible" in ta.analyser_image(str(tmp_path / "absent.jpg"))["raison"]
    prog = ta.analyser_image(ecrire(tmp_path / "p.jpg", jpeg(scene(11), progressive=True)))
    assert not prog["ok"] and "progressif" in prog["raison"]
    assert "illisible" in ta.analyser_image(str(tmp_path))["raison"]          # un dossier n'est pas une image


def test_analyse_lot_doublons_visuels(tmp_path):
    s = scene(12)
    chemins = [("orig", ecrire(tmp_path / "o.jpg", jpeg(s, 95))),
               ("recomp", ecrire(tmp_path / "r.jpg", jpeg(s, 35))),
               ("png", ecrire(tmp_path / "p.png", png(s))),
               ("autre", ecrire(tmp_path / "x.png", png(scene(13)))),
               ("casse", ecrire(tmp_path / "c.jpg", b"\xff\xd8\xff\xe0 pas une image"))]
    vus = []
    res = ta.analyser_lot(chemins, progression=lambda f, t, k, i: vus.append((f, t, k)))
    assert [v[0] for v in vus] == [1, 2, 3, 4, 5] and vus[-1][1] == 5
    assert res["orig"]["groupe"] == res["recomp"]["groupe"] == res["png"]["groupe"] and res["orig"]["groupe"]
    assert res["autre"]["groupe"] is None and res["casse"]["groupe"] is None and not res["casse"]["ok"]
    assert ta.a_verifier(res["orig"]) and not ta.a_verifier(res["autre"])
    arret = ta.analyser_lot(chemins, arret=lambda: True)
    assert arret == {}


# ───────────────────────────── filtres et regroupement ─────────────────────────────

def infos_test():
    def i(date, app, flou_=False, groupe=None, ok=True):
        return {"ok": ok, "date": date, "appareil": app, "flou": flou_, "groupe": groupe}
    return {"1": i("2021-05-01", "Canon"), "2": i("2021-06-10", "Canon", True), "3": i("2022-05-02", "Sony", groupe=1),
            "4": i("2022-05-09", "Sony", groupe=1), "5": i(None, None, ok=False)}


def test_filtrer_et_regrouper():
    inf = infos_test()
    assert sorted(ta.filtrer(inf)) == ["1", "2", "3", "4", "5"]
    assert ta.filtrer(inf, "floues") == ["2"] and sorted(ta.filtrer(inf, "doublons")) == ["3", "4"]
    assert sorted(ta.filtrer(inf, "verifier")) == ["2", "3", "4"] and ta.filtrer(inf, "non_analysees") == ["5"]
    assert sorted(ta.filtrer(inf, annee=2022)) == ["3", "4"] and ta.filtrer(inf, annee="2021", mois=6) == ["2"]
    assert ta.filtrer(inf, appareil="Canon", mois="5") == ["1"]
    r = ta.regrouper(inf)
    assert r["annees"] == {"2021": 2, "2022": 2} and r["mois"]["2022-05"] == 2 and r["appareils"] == {"Canon": 2, "Sony": 2}


# ───────────────────────────── rangement en copie ─────────────────────────────

def test_dossier_date():
    assert ta.dossier_date("2023-07-14") == ("2023", "07 - juillet")
    assert ta.dossier_date("2023-12-01") == ("2023", "12 - décembre")
    assert ta.dossier_date(None) == ("Date inconnue", "") and ta.dossier_date("2023-99-01") == ("Date inconnue", "")


def test_ranger_par_date_copie_sans_toucher_aux_originaux(tmp_path):
    src = tmp_path / "src"
    a = ecrire(src / "a.jpg", b"AAA")
    b = ecrire(src / "autre" / "a.jpg", b"BBB")                    # même nom, autre contenu
    c = ecrire(src / "c.png", b"CCC")
    os.utime(a, (1_000_000_000, 1_000_000_000))
    dest = tmp_path / "rangees"
    res = ta.ranger_par_date([(a, {"date": "2020-02-03"}), (b, {"date": "2020-02-20"}), (c, {"date": None})], str(dest))
    assert res["copies"] == 3 and not res["erreurs"]
    assert (dest / "2020" / "02 - février" / "a.jpg").read_bytes() == b"AAA"
    assert (dest / "2020" / "02 - février" / "a (2).jpg").read_bytes() == b"BBB"
    assert (dest / "Date inconnue" / "c.png").read_bytes() == b"CCC"
    assert os.path.getmtime(dest / "2020" / "02 - février" / "a.jpg") == 1_000_000_000      # date conservée
    assert [open(p, "rb").read() for p in (a, b, c)] == [b"AAA", b"BBB", b"CCC"]           # originaux intacts
    # relance : rien n'est écrasé, les copies précédentes sont conservées
    res2 = ta.ranger_par_date([(a, {"date": "2020-02-03"})], str(dest))
    assert res2["copies"] == 1 and (dest / "2020" / "02 - février" / "a (3).jpg").exists()
    assert (dest / "2020" / "02 - février" / "a.jpg").read_bytes() == b"AAA"


def test_ranger_ne_copie_pas_sur_lui_meme_et_signale_les_erreurs(tmp_path):
    dest = tmp_path / "d"
    sur_place = ecrire(dest / "2020" / "01 - janvier" / "z.jpg", b"Z")
    res = ta.ranger_par_date([(sur_place, {"date": "2020-01-05"}), (str(tmp_path / "absent.jpg"), {"date": "2020-01-05"})],
                             str(dest))
    assert res["ignores"] == 1 and res["copies"] == 0 and len(res["erreurs"]) == 1
    assert open(sur_place, "rb").read() == b"Z" and sorted(os.listdir(dest / "2020" / "01 - janvier")) == ["z.jpg"]


def test_ranger_arret_et_lien_symbolique(tmp_path):
    a = ecrire(tmp_path / "s" / "a.jpg", b"A")
    assert ta.ranger_par_date([(a, {"date": "2020-01-05"})], str(tmp_path / "d1"), arret=lambda: True)["copies"] == 0
    cible = tmp_path / "vrai"
    cible.mkdir()
    lien = tmp_path / "lien"
    try:
        os.symlink(str(cible), str(lien))
    except (OSError, NotImplementedError):
        pytest.skip("liens symboliques indisponibles")
    with pytest.raises(OSError):
        ta.ranger_par_date([(a, {"date": "2020-01-05"})], str(lien))
    assert os.listdir(cible) == []


def test_nom_sur():
    assert ta._nom_sur("../../etc/passwd") == "passwd" and ta._nom_sur("a:b*c?.jpg") == "a_b_c_.jpg"
    assert ta._nom_sur("...") == "photo" and len(ta._nom_sur("x" * 400 + ".jpg")) <= 150


# ───────────────────────────── API (contrôleur) ─────────────────────────────

def attendre(fn, delai=20):
    t = time.time()
    while time.time() - t < delai:
        code, rep = fn()
        if not rep["running"]:
            return rep
        time.sleep(0.05)
    raise AssertionError("délai dépassé")


def test_api_analyse_puis_rangement_depuis_la_galerie(tmp_path):
    from mosaik_app.api import tri_aide as api
    from mosaik_app.job import JOB
    api._ETAT.clear()
    JOB.reset()
    try:
        s = scene(20)
        specs = [("n1.jpg", jpeg(s, 90, exif=tiff("2022:08:15 12:00:00", "Canon", "EOS"))),
                 ("n2.jpg", jpeg(s, 40)), ("flou.png", png(flou(scene(21)))), ("doc.pdf", b"%PDF-1.4")]
        for k, (nom, octets) in enumerate(specs):
            p = ecrire(tmp_path / "out" / nom, octets)
            JOB.files.append({"id": k, "name": nom, "ext": nom.rsplit(".", 1)[1], "path": p})
        JOB.out_dir = str(tmp_path / "out")
        assert api._analyse({"source": "inconnue"})[0] == 400
        assert api._status({"source": ["inconnue"]})[0] == 400
        assert api._ranger({"source": "job"})[0] == 400                    # pas encore analysé
        code, rep = api._analyse({"source": "job"})
        assert code == 200 and rep["total"] == 3                           # le PDF est ignoré
        st = attendre(lambda: api._status({"source": ["job"]}))
        assert st["final"] and st["done"] == 3 and len(st["items"]) == 3 and "chemin" not in str(st["items"])
        assert len(st["groupes"]) == 2 and st["regroupement"]["annees"] == {"2022": 1}
        flous = [i["k"] for i in st["items"] if i["flou"]]
        assert flous == ["2"]
        # rangement : seules les photos « Doublons visuels », le dossier est choisi par le client
        assert api._ranger({"source": "job", "annee": "abc"})[0] == 400
        assert api._ranger({"source": "job", "filtre": "floues", "annee": "1999"})[0] == 400      # rien ne correspond
        dest = str(tmp_path / "rangees")
        code, rep = api._ranger({"source": "job", "filtre": "doublons", "dossier": dest})
        assert code == 200 and rep["total"] == 2
        st = attendre(lambda: api._status({"source": ["job"]}))
        assert st["rangement"]["copies"] == 2 and not st["rangement"]["erreurs"]
        assert os.path.isfile(os.path.join(dest, "2022", "08 - août", "n1.jpg"))
        assert os.path.isfile(os.path.join(dest, "Date inconnue", "n2.jpg"))
        assert os.path.isfile(str(tmp_path / "out" / "n1.jpg")) and os.path.isfile(str(tmp_path / "out" / "n2.jpg"))
        # lecture incrémentale
        assert api._status({"source": ["job"], "since": ["2"]})[1]["items"][0]["k"] == st["items"][2]["k"]
    finally:
        JOB.reset()
        api._ETAT.clear()


def test_api_index_sans_index_et_destination_invalide(tmp_path):
    from mosaik_app.api import tri_aide as api
    api._ETAT.clear()
    try:
        code, rep = api._analyse({"source": "index", "dest": str(tmp_path / "vide")})
        assert code == 400 and "index" in rep["erreur"].lower()
        from turbo.index_locator import Index
        from turbo.pipeline import INDEX_NAME
        p = ecrire(tmp_path / "t" / "Images" / "jpg" / "a.jpg", jpeg(scene(30), exif=tiff("2017:04:04 04:04:04")))
        idx = Index(os.path.join(str(tmp_path / "t"), INDEX_NAME))
        idx.add({"current_path": p, "category": "Images"})
        idx.close()
        assert api._analyse({"source": "index", "dest": str(tmp_path / "t")})[0] == 200
        st = attendre(lambda: api._status({"source": ["index"]}))
        assert st["final"] and st["items"][0]["date"] == "2017-04-04" and st["items"][0]["k"] == p
        fichier = ecrire(tmp_path / "fichier", b"x")
        assert api._ranger({"source": "index", "dossier": fichier})[0] == 400
        code, rep = api._ranger({"source": "index"})                          # destination par défaut
        assert code == 200 and rep["dossier"] == str(tmp_path / "t" / "Photos par date")
        attendre(lambda: api._status({"source": ["index"]}))
        assert os.path.isfile(str(tmp_path / "t" / "Photos par date" / "2017" / "04 - avril" / "a.jpg"))
        assert os.path.isfile(p)
    finally:
        api._ETAT.clear()
