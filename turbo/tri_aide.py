# -*- coding: utf-8 -*-
"""Aide au tri des photos retrouvées : doublons visuels, photos floues, date et appareil.

Bibliothèque standard uniquement, lecture seule sur les sources :
  - décodage minimal en Python pur : PNG (tous types non entrelacés) et JPEG « baseline » (Huffman
    séquentiel, décodé en demi-résolution : luminance seule) ; la miniature EXIF d'un JPEG trop grand
    sert de repli. Ce qui ne peut pas être décodé est signalé « non analysé » avec la raison ;
  - empreinte perceptuelle dHash 64 bits (distance de Hamming) pour les doublons visuels ;
  - netteté = variance du Laplacien sur une miniature de 128 pixels au plus ;
  - EXIF lu à la main : DateTimeOriginal, Make, Model, miniature ;
  - rangement en COPIE dans Année/Mois : les originaux ne sont jamais déplacés ni supprimés.
"""
import os
import re
import shutil
import struct
import time
import zlib

MAX_LECTURE = 40 * 1024 * 1024        # octets lus au plus par image
MAX_PIXELS_JPEG = 2500000             # au-delà : miniature EXIF (ou « non analysé »)
MAX_PIXELS_PNG = 2500000
DELAI_IMAGE = 8.0                     # secondes au plus par image
TAILLE_MINIATURE = 128                # côté maximal de la miniature de netteté
SEUIL_FLOU = 30.0                     # variance du Laplacien en dessous de laquelle une photo est « floue »
SEUIL_DOUBLON = 5                     # distance de Hamming maximale (sur 64 bits) pour un doublon visuel
EXTENSIONS = ("jpg", "jpeg", "png")
MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
        "novembre", "décembre")


class NonAnalysable(Exception):
    """L'image ne peut pas être décodée avec la bibliothèque standard (raison en clair)."""


# ───────────────────────────── EXIF (lecture à la main) ─────────────────────────────

_DATE_RE = re.compile(r"^(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})")


def parse_date_exif(texte):
    """« 2023:07:14 18:30:05 » → (2023, 7, 14), ou None si absente ou invraisemblable."""
    m = _DATE_RE.match((texte or "").strip())
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1900 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return y, mo, d


def _texte(b):
    return b.split(b"\x00")[0].decode("latin-1", "replace").strip()[:80]


def lire_tiff(tiff):
    """Analyse un bloc TIFF/EXIF : {'date', 'make', 'model', 'miniature'} (valeurs None si absentes)."""
    res = {"date": None, "make": None, "model": None, "miniature": None}
    if len(tiff) < 8 or tiff[:2] not in (b"II", b"MM"):
        return res
    e = "<" if tiff[:2] == b"II" else ">"
    if struct.unpack(e + "H", tiff[2:4])[0] != 42:
        return res
    n = len(tiff)

    def ifd(off):
        """Entrées d'un IFD : {tag: (type, nombre, position de la valeur)} et décalage de l'IFD suivant."""
        if off < 8 or off + 2 > n:
            return {}, 0
        cnt = min(struct.unpack(e + "H", tiff[off:off + 2])[0], 512)
        out = {}
        for i in range(cnt):
            p = off + 2 + 12 * i
            if p + 12 > n:
                break
            tag, typ, num = struct.unpack(e + "HHI", tiff[p:p + 8])
            out[tag] = (typ, num, p + 8)
        pn = off + 2 + 12 * cnt
        nxt = struct.unpack(e + "I", tiff[pn:pn + 4])[0] if pn + 4 <= n else 0
        return out, nxt

    def valeur(ent):
        typ, num, p = ent
        taille = {1: 1, 2: 1, 3: 2, 4: 4, 7: 1}.get(typ)
        if taille is None or num > 1 << 20:
            return None
        if taille * num > 4:
            p = struct.unpack(e + "I", tiff[p:p + 4])[0]
        if p < 0 or p + taille * num > n:
            return None
        if typ == 2 or typ == 7:
            return tiff[p:p + num]
        if typ == 3:
            return struct.unpack(e + "H", tiff[p:p + 2])[0]
        if typ == 4:
            return struct.unpack(e + "I", tiff[p:p + 4])[0]
        return tiff[p:p + num]

    ifd0, ifd1_off = ifd(struct.unpack(e + "I", tiff[4:8])[0])
    for tag, cle in ((0x010F, "make"), (0x0110, "model")):
        if tag in ifd0 and ifd0[tag][0] == 2:
            v = valeur(ifd0[tag])
            res[cle] = _texte(v) if isinstance(v, bytes) and _texte(v) else None
    exif_ptr = valeur(ifd0[0x8769]) if 0x8769 in ifd0 and ifd0[0x8769][0] == 4 else None
    candidats = []
    if isinstance(exif_ptr, int):
        sub, _ = ifd(exif_ptr)
        for tag in (0x9003, 0x9004):               # DateTimeOriginal puis DateTimeDigitized
            if tag in sub and sub[tag][0] == 2:
                candidats.append(valeur(sub[tag]))
    if 0x0132 in ifd0 and ifd0[0x0132][0] == 2:     # DateTime (dernier recours)
        candidats.append(valeur(ifd0[0x0132]))
    for c in candidats:
        d = parse_date_exif(_texte(c)) if isinstance(c, bytes) else None
        if d:
            res["date"] = d
            break
    if ifd1_off:
        ifd1, _ = ifd(ifd1_off)
        if 0x0201 in ifd1 and 0x0202 in ifd1:
            o, ln = valeur(ifd1[0x0201]), valeur(ifd1[0x0202])
            if isinstance(o, int) and isinstance(ln, int) and 0 < ln <= 512 * 1024 and 0 < o and o + ln <= n:
                res["miniature"] = tiff[o:o + ln]
    return res


def _tiff_jpeg(data):
    """Bloc TIFF de l'APP1 « Exif » d'un JPEG, ou None."""
    i, n = 2, len(data)
    while i + 4 <= n and data[i] == 0xFF:
        m = data[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        if m in (0xD9, 0xDA):
            break
        ln = struct.unpack(">H", data[i + 2:i + 4])[0]
        if ln < 2:
            break
        if m == 0xE1 and data[i + 4:i + 10] == b"Exif\x00\x00":
            return data[i + 10:i + 2 + ln]
        i += 2 + ln
    return None


def _tiff_png(data):
    i, n = 8, len(data)
    while i + 8 <= n:
        ln, typ = struct.unpack(">I4s", data[i:i + 8])
        if typ == b"eXIf":
            return data[i + 8:i + 8 + ln]
        if typ in (b"IDAT", b"IEND"):
            break
        i += 12 + ln
    return None


# ───────────────────────────── PNG ─────────────────────────────

def decoder_png(data, max_pixels=None, delai=None):
    """PNG → (largeur, hauteur, lignes de luminance 0-255 [bytearray]). Lève NonAnalysable."""
    max_pixels = MAX_PIXELS_PNG if max_pixels is None else max_pixels
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise NonAnalysable("signature PNG invalide")
    i, n = 8, len(data)
    ihdr, plte, idat = None, None, []
    while i + 8 <= n:
        ln, typ = struct.unpack(">I4s", data[i:i + 8])
        corps = data[i + 8:i + 8 + ln]
        if len(corps) < ln:
            raise NonAnalysable("fichier PNG tronqué")
        if typ == b"IHDR" and ln == 13:
            ihdr = struct.unpack(">IIBBBBB", corps)
        elif typ == b"PLTE":
            plte = corps
        elif typ == b"IDAT":
            idat.append(corps)
        elif typ == b"IEND":
            break
        i += 12 + ln
    if not ihdr or not idat:
        raise NonAnalysable("PNG incomplet")
    w, h, prof, typ_c, _comp, _filt, entrelace = ihdr
    if entrelace:
        raise NonAnalysable("PNG entrelacé non pris en charge")
    if w < 1 or h < 1 or w * h > max_pixels:
        raise NonAnalysable("image trop grande pour l'analyse en Python pur")
    canaux = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(typ_c)
    if canaux is None or prof not in (1, 2, 4, 8, 16) or (typ_c in (2, 4, 6) and prof < 8) \
            or (typ_c == 3 and prof == 16):
        raise NonAnalysable("type de PNG non pris en charge")
    bpp = max(1, canaux * prof // 8)                      # octets par pixel pour les filtres
    ligne = (w * canaux * prof + 7) // 8
    attendu = h * (ligne + 1)
    do = zlib.decompressobj()
    try:
        brut = do.decompress(b"".join(idat), attendu + 1)
    except zlib.error:
        raise NonAnalysable("flux PNG corrompu")
    if len(brut) < attendu:
        raise NonAnalysable("fichier PNG tronqué")
    pal = None
    if typ_c == 3:
        if not plte:
            raise NonAnalysable("palette PNG absente")
        pal = [(plte[3 * k] * 299 + plte[3 * k + 1] * 587 + plte[3 * k + 2] * 114) // 1000
               for k in range(len(plte) // 3)]
    lignes, prec = [], bytearray(ligne)
    for y in range(h):
        if delai and time.time() > delai:
            raise NonAnalysable("analyse trop longue")
        debut = y * (ligne + 1)
        f = brut[debut]
        cur = bytearray(brut[debut + 1:debut + 1 + ligne])
        if f == 1:
            for x in range(bpp, ligne):
                cur[x] = (cur[x] + cur[x - bpp]) & 255
        elif f == 2:
            cur = bytearray((a + b) & 255 for a, b in zip(cur, prec))
        elif f == 3:
            for x in range(ligne):
                g = cur[x - bpp] if x >= bpp else 0
                cur[x] = (cur[x] + ((g + prec[x]) >> 1)) & 255
        elif f == 4:
            for x in range(ligne):
                a = cur[x - bpp] if x >= bpp else 0
                b = prec[x]
                c = prec[x - bpp] if x >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                cur[x] = (cur[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif f != 0:
            raise NonAnalysable("filtre PNG inconnu")
        prec = cur
        lignes.append(_luminance_png(cur, w, typ_c, prof, pal))
    return w, h, lignes


def _luminance_png(cur, w, typ_c, prof, pal):
    if prof == 8:
        if typ_c == 0:
            return bytearray(cur[:w])
        if typ_c == 4:
            return bytearray(cur[0:2 * w:2])
        if typ_c == 3:
            return bytearray(pal[v] if v < len(pal) else 0 for v in cur[:w])
        pas = 3 if typ_c == 2 else 4
        r, g, b = cur[0::pas][:w], cur[1::pas][:w], cur[2::pas][:w]
        return bytearray((a * 299 + c * 587 + d * 114) // 1000 for a, c, d in zip(r, g, b))
    if prof == 16:
        pas = {0: 1, 2: 3, 4: 2, 6: 4}[typ_c] * 2
        if typ_c in (0, 4):
            return bytearray(cur[0:pas * w:pas])
        r, g, b = cur[0::pas][:w], cur[2::pas][:w], cur[4::pas][:w]
        return bytearray((a * 299 + c * 587 + d * 114) // 1000 for a, c, d in zip(r, g, b))
    # 1, 2 ou 4 bits (niveaux de gris ou palette)
    out, masque, par_octet = bytearray(), (1 << prof) - 1, 8 // prof
    for x in range(w):
        v = (cur[x // par_octet] >> (8 - prof * (x % par_octet + 1))) & masque
        out.append(pal[v] if pal is not None and v < len(pal) else 0 if pal is not None
                   else v * 255 // masque)
    return out


# ───────────────────────────── JPEG (baseline, demi-résolution) ─────────────────────────────

_ZZ = (0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7,
       14, 21, 28, 35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58, 59, 52, 45, 38, 31, 39,
       46, 53, 60, 61, 54, 47, 55, 62, 63)
# Position (ligne*4 + colonne) dans le bloc 4x4 conservé, ou -1, pour chaque rang du zigzag.
_ZZ4 = tuple((z >> 3) * 4 + (z & 7) if (z >> 3) < 4 and (z & 7) < 4 else -1 for z in _ZZ)


def _base_idct4():
    import math
    m = []
    for n in range(4):
        m.append([(0.5 if k == 0 else math.sqrt(0.5)) * math.cos((2 * n + 1) * k * math.pi / 8) for k in range(4)])
    return m


_M4 = _base_idct4()
_TABLES_HUFF = {}


def _table_huffman(comptes, symboles):
    """Table de décodage sur 16 bits : entrée = (longueur << 8) | symbole, 0 si invalide."""
    cle = (bytes(comptes), bytes(symboles))
    t = _TABLES_HUFF.get(cle)
    if t is not None:
        return t
    t = [0] * 65536
    code, k = 0, 0
    for ln in range(1, 17):
        for _ in range(comptes[ln - 1]):
            if k >= len(symboles) or code >= (1 << ln):
                raise NonAnalysable("table de Huffman invalide")
            debut = code << (16 - ln)
            e = (ln << 8) | symboles[k]
            for v in range(debut, debut + (1 << (16 - ln))):
                t[v] = e
            code += 1
            k += 1
        code <<= 1
    if len(_TABLES_HUFF) > 16:
        _TABLES_HUFF.clear()
    _TABLES_HUFF[cle] = t
    return t


class _Bits:
    __slots__ = ("d", "p", "acc", "n")

    def __init__(self, d):
        self.d, self.p, self.acc, self.n = d, 0, 0, 0

    def _remplir(self):
        self.acc &= (1 << self.n) - 1
        d, ld = self.d, len(self.d)
        while self.n < 32:
            if self.p >= ld + 4:
                raise NonAnalysable("fichier JPEG tronqué")
            self.acc = (self.acc << 8) | (d[self.p] if self.p < ld else 0)
            self.p += 1
            self.n += 8

    def huff(self, tab):
        if self.n < 16:
            self._remplir()
        e = tab[(self.acc >> (self.n - 16)) & 0xFFFF]
        if not e:
            raise NonAnalysable("données JPEG corrompues")
        self.n -= e >> 8
        return e & 255

    def bits(self, k):
        if self.n < k:
            self._remplir()
        self.n -= k
        return (self.acc >> self.n) & ((1 << k) - 1)


def _segments_balayage(data, pos):
    segs, debut, i = [], pos, pos
    while True:
        j = data.find(b"\xff", i)
        if j < 0 or j + 1 >= len(data):
            segs.append(data[debut:])
            break
        m = data[j + 1]
        if m == 0:
            i = j + 2
        elif 0xD0 <= m <= 0xD7:
            segs.append(data[debut:j])
            debut = i = j + 2
        elif m == 0xFF:
            i = j + 1
        else:
            segs.append(data[debut:j])
            break
    return [bytes(s).replace(b"\xff\x00", b"\xff") for s in segs]


def decoder_jpeg(data, max_pixels=None, delai=None):
    """JPEG baseline → (largeur, hauteur, lignes de luminance) en DEMI-résolution. Lève NonAnalysable."""
    max_pixels = MAX_PIXELS_JPEG if max_pixels is None else max_pixels
    if data[:2] != b"\xff\xd8":
        raise NonAnalysable("signature JPEG invalide")
    i, n = 2, len(data)
    qt, dc, ac, comps, dri, w, h = {}, {}, {}, [], 0, 0, 0
    sos = None
    while i + 4 <= n:
        if data[i] != 0xFF:
            raise NonAnalysable("structure JPEG invalide")
        m = data[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if m == 0xD8 or 0xD0 <= m <= 0xD7 or m == 0x01:
            i += 2
            continue
        if m == 0xD9:
            break
        ln = struct.unpack(">H", data[i + 2:i + 4])[0]
        seg = data[i + 4:i + 2 + ln]
        if ln < 2 or len(seg) < ln - 2:
            raise NonAnalysable("fichier JPEG tronqué")
        if m == 0xDB:
            p = 0
            while p < len(seg):
                pq, tq = seg[p] >> 4, seg[p] & 15
                p += 1
                nb = 128 if pq else 64
                if p + nb > len(seg) or pq > 1:
                    raise NonAnalysable("table de quantification invalide")
                qt[tq] = list(struct.unpack(">64H", seg[p:p + 128])) if pq else list(seg[p:p + 64])
                p += nb
        elif m in (0xC0, 0xC1):
            if len(seg) < 6 or seg[0] != 8:
                raise NonAnalysable("précision JPEG non prise en charge")
            h, w, nc = struct.unpack(">HHB", seg[1:6])
            if nc not in (1, 3) or len(seg) < 6 + 3 * nc:
                raise NonAnalysable("composantes JPEG non prises en charge (ni gris ni YCbCr)")
            comps = [{"id": seg[6 + 3 * k], "h": seg[7 + 3 * k] >> 4, "v": seg[7 + 3 * k] & 15,
                      "tq": seg[8 + 3 * k]} for k in range(nc)]
            if any(not (1 <= c["h"] <= 4 and 1 <= c["v"] <= 4) for c in comps):
                raise NonAnalysable("échantillonnage JPEG invalide")
        elif m in (0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            raise NonAnalysable("JPEG progressif ou arithmétique non pris en charge")
        elif m == 0xC4:
            p = 0
            while p + 17 <= len(seg):
                tc, th = seg[p] >> 4, seg[p] & 15
                comptes = seg[p + 1:p + 17]
                tot = sum(comptes)
                symb = seg[p + 17:p + 17 + tot]
                if len(symb) < tot:
                    raise NonAnalysable("table de Huffman tronquée")
                (ac if tc else dc)[th] = _table_huffman(comptes, symb)
                p += 17 + tot
        elif m == 0xDD and len(seg) >= 2:
            dri = struct.unpack(">H", seg[:2])[0]
        elif m == 0xDA:
            sos = seg
            i += 2 + ln
            break
        i += 2 + ln
    if not comps or sos is None or w < 1 or h < 1:
        raise NonAnalysable("JPEG incomplet")
    if w * h > max_pixels:
        raise NonAnalysable("image trop grande pour l'analyse en Python pur")
    ns = sos[0]
    if ns != len(comps) or len(sos) < 1 + 2 * ns:
        raise NonAnalysable("JPEG à plusieurs balayages non pris en charge")
    for k in range(ns):
        sel = sos[1 + 2 * k]
        c = next((c for c in comps if c["id"] == sel), None)
        if c is None or comps[k] is not c:
            raise NonAnalysable("ordre des composantes JPEG non pris en charge")
        c["td"], c["ta"] = sos[2 + 2 * k] >> 4, sos[2 + 2 * k] & 15
        if c["td"] not in dc or c["ta"] not in ac or c["tq"] not in qt:
            raise NonAnalysable("tables JPEG manquantes")
    hmax, vmax = max(c["h"] for c in comps), max(c["v"] for c in comps)
    if len(comps) == 1:
        comps[0]["h"] = comps[0]["v"] = hmax = vmax = 1
        mcux, mcuy = (w + 7) // 8, (h + 7) // 8
    else:
        mcux, mcuy = (w + 8 * hmax - 1) // (8 * hmax), (h + 8 * vmax - 1) // (8 * vmax)
    y = comps[0]
    pw4, ph4 = mcux * y["h"] * 4, mcuy * y["v"] * 4
    plan = [bytearray(pw4) for _ in range(ph4)]
    q = [qt[comps[0]["tq"]][k] * 0.5 for k in range(64)]
    segs = _segments_balayage(data, i)
    par_seg = dri if dri else mcux * mcuy
    total = mcux * mcuy
    m4 = _M4
    for s in range(0, (total + par_seg - 1) // par_seg):
        if s >= len(segs):
            raise NonAnalysable("fichier JPEG tronqué")
        br = _Bits(segs[s])
        preds = [0] * len(comps)
        for mcu in range(s * par_seg, min(total, (s + 1) * par_seg)):
            mx, my = mcu % mcux, mcu // mcux
            if mx == 0 and delai and time.time() > delai:
                raise NonAnalysable("analyse trop longue")
            for ci, c in enumerate(comps):
                tdc, tac = dc[c["td"]], ac[c["ta"]]
                for by in range(c["v"]):
                    for bx in range(c["h"]):
                        t = br.huff(tdc)
                        diff = br.bits(t) if t else 0
                        if t and diff < (1 << (t - 1)):
                            diff -= (1 << t) - 1
                        preds[ci] += diff
                        coef = [0.0] * 16
                        garde = ci == 0
                        if garde:
                            coef[0] = preds[ci] * q[0]
                        k = 1
                        while k < 64:
                            rs = br.huff(tac)
                            r, sz = rs >> 4, rs & 15
                            if sz == 0:
                                if r == 15:
                                    k += 16
                                    continue
                                break
                            k += r
                            if k > 63:
                                break
                            v = br.bits(sz)
                            if v < (1 << (sz - 1)):
                                v -= (1 << sz) - 1
                            if garde and _ZZ4[k] >= 0:
                                coef[_ZZ4[k]] = v * q[k]
                            k += 1
                        if not garde:
                            continue
                        x0, y0 = (mx * c["h"] + bx) * 4, (my * c["v"] + by) * 4
                        if not any(coef[1:]):
                            val = coef[0] * 0.25 + 128.0
                            val = 0 if val < 0 else 255 if val > 255 else int(val + 0.5)
                            for r in range(4):
                                plan[y0 + r][x0:x0 + 4] = bytes((val, val, val, val))
                            continue
                        tmp = [[sum(coef[v * 4 + u] * m4[nn][u] for u in range(4)) for nn in range(4)]
                               for v in range(4)]
                        for mm in range(4):
                            fila = []
                            for nn in range(4):
                                val = sum(tmp[v][nn] * m4[mm][v] for v in range(4)) + 128.0
                                fila.append(0 if val < 0 else 255 if val > 255 else int(val + 0.5))
                            plan[y0 + mm][x0:x0 + 4] = bytes(fila)
    pw, ph = (w + 1) // 2, (h + 1) // 2
    return pw, ph, [bytearray(r[:pw]) for r in plan[:ph]]


# ───────────────────────────── Empreinte et netteté ─────────────────────────────

def _integrale(lignes, w, h):
    """Image intégrale (sommes cumulées) pour moyenner des rectangles en O(1)."""
    I = [[0] * (w + 1)]
    for y in range(h):
        prev, row, s = I[-1], [0], 0
        src = lignes[y]
        for x in range(w):
            s += src[x]
            row.append(prev[x + 1] + s)
        I.append(row)
    return I


def reduire(lignes, w, h, tw, th):
    """Réduction par moyenne de blocs (boîte) vers tw x th ; renvoie une liste de lignes de nombres."""
    I = _integrale(lignes, w, h)
    out = []
    for j in range(th):
        y0 = j * h // th
        y1 = max(y0 + 1, (j + 1) * h // th)
        ligne = []
        for k in range(tw):
            x0 = k * w // tw
            x1 = max(x0 + 1, (k + 1) * w // tw)
            x1, y1c = min(x1, w), min(y1, h)
            x0, y0c = min(x0, w - 1), min(y0, h - 1)
            aire = (x1 - x0) * (y1c - y0c)
            ligne.append((I[y1c][x1] - I[y0c][x1] - I[y1c][x0] + I[y0c][x0]) / float(aire))
        out.append(ligne)
    return out


def dhash(lignes, w, h):
    """Empreinte dHash 64 bits (entier) : comparaison horizontale sur une grille 9x8."""
    g = reduire(lignes, w, h, 9, 8)
    v = 0
    for r in g:
        for k in range(8):
            v = (v << 1) | (1 if r[k] > r[k + 1] else 0)
    return v


def nettete_laplacien(lignes, w, h):
    """Variance du Laplacien sur une miniature de TAILLE_MINIATURE pixels au plus ; None si trop petite."""
    ech = min(1.0, float(TAILLE_MINIATURE) / max(w, h))
    tw, th = max(1, int(w * ech)), max(1, int(h * ech))
    if tw < 8 or th < 8:
        return None
    g = reduire(lignes, w, h, tw, th)
    vals = []
    for y in range(1, th - 1):
        a, b, c = g[y - 1], g[y], g[y + 1]
        for x in range(1, tw - 1):
            vals.append(a[x] + c[x] + b[x - 1] + b[x + 1] - 4 * b[x])
    moy = sum(vals) / len(vals)
    return sum((v - moy) ** 2 for v in vals) / len(vals)


def distance(a, b):
    return bin(a ^ b).count("1")


def grouper_doublons(hashes, seuil=SEUIL_DOUBLON):
    """{clé: dhash (int)} → liste de groupes (listes de clés, ≥ 2) d'images visuellement proches.

    Empreintes identiques : toujours groupées. Distance ≤ seuil : seulement pour des empreintes riches
    (ni quasi uniformes), pour éviter de rapprocher des images sombres ou vides. Seuil ≤ 7 : 8 seaux de
    8 bits, deux empreintes à distance ≤ 7 partagent au moins un seau.
    """
    seuil = max(0, min(7, int(seuil)))
    par_hash = {}
    for k, hv in hashes.items():
        par_hash.setdefault(hv, []).append(k)
    uniques = list(par_hash)
    parent = {hv: hv for hv in uniques}

    def racine(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    riches = [hv for hv in uniques if 8 <= bin(hv).count("1") <= 56]
    seaux = {}
    for hv in riches:
        for s in range(8):
            seaux.setdefault((s, (hv >> (8 * s)) & 255), []).append(hv)
    deja = set()
    for lst in seaux.values():
        if len(lst) > 2000:
            lst = lst[:2000]
        for ia in range(len(lst)):
            for ib in range(ia + 1, len(lst)):
                a, b = lst[ia], lst[ib]
                if (a, b) in deja:
                    continue
                deja.add((a, b))
                if distance(a, b) <= seuil:
                    ra, rb = racine(a), racine(b)
                    if ra != rb:
                        parent[ra] = rb
    groupes = {}
    for hv in uniques:
        groupes.setdefault(racine(hv), []).extend(par_hash[hv])
    return [sorted(g, key=str) for g in groupes.values() if len(g) > 1]


# ───────────────────────────── Analyse d'une image ─────────────────────────────

def _lire(chemin):
    st = os.lstat(chemin)
    import stat
    if not stat.S_ISREG(st.st_mode):
        raise NonAnalysable("pas un fichier ordinaire")
    with open(chemin, "rb") as f:
        return f.read(MAX_LECTURE), st.st_size


def analyser_image(chemin, delai=DELAI_IMAGE):
    """Analyse un fichier image (lecture seule). Renvoie un dict :

    ok (analysé), raison (si non analysé), format, dhash (hex 16), nettete (variance du Laplacien),
    nettete_source ('image' ou 'miniature'), flou (bool ou None), date ('AAAA-MM-JJ' ou None),
    appareil ('Marque Modèle' ou None).
    """
    r = {"ok": False, "raison": "", "format": None, "dhash": None, "nettete": None, "nettete_source": None,
         "flou": None, "date": None, "appareil": None}
    try:
        data, taille = _lire(chemin)
    except (OSError, NonAnalysable) as e:
        r["raison"] = "illisible : %s" % (e if isinstance(e, NonAnalysable) else e.__class__.__name__)
        return r
    limite = time.time() + delai
    exif = {"date": None, "make": None, "model": None, "miniature": None}
    try:
        if data[:2] == b"\xff\xd8":
            r["format"] = "jpeg"
            tiff = _tiff_jpeg(data)
            if tiff:
                exif = lire_tiff(tiff)
            decodeurs = [("image", lambda: decoder_jpeg(data, delai=limite))] if taille <= MAX_LECTURE else []
            if exif["miniature"]:
                mini = exif["miniature"]
                decodeurs.append(("miniature", lambda: decoder_jpeg(mini, delai=limite)))
        elif data[:8] == b"\x89PNG\r\n\x1a\n":
            r["format"] = "png"
            tiff = _tiff_png(data)
            if tiff:
                exif = lire_tiff(tiff)
            decodeurs = [("image", lambda: decoder_png(data, delai=limite))]
        else:
            r["raison"] = "format non reconnu (ni JPEG ni PNG)"
            return r
    except (struct.error, ValueError, IndexError) as e:
        r["raison"] = "structure illisible (%s)" % e.__class__.__name__
        return r
    d = exif["date"]
    r["date"] = "%04d-%02d-%02d" % d if d else None
    r["appareil"] = " ".join(x for x in (exif["make"], exif["model"]) if x) or None
    if r["appareil"] and exif["make"] and exif["model"] and exif["model"].lower().startswith(exif["make"].lower()):
        r["appareil"] = exif["model"]
    raison = "aucun décodeur disponible"
    for source, dec in decodeurs:
        try:
            w, h, lignes = dec()
            r["dhash"] = "%016x" % dhash(lignes, w, h)
            nt = nettete_laplacien(lignes, w, h)
            if nt is not None:
                r["nettete"], r["nettete_source"] = round(nt, 2), source
                r["flou"] = nt < SEUIL_FLOU
            r["ok"], r["raison"] = True, ""
            return r
        except NonAnalysable as e:
            raison = str(e)
        except (struct.error, ValueError, IndexError, ZeroDivisionError, MemoryError, zlib.error) as e:
            raison = "décodage impossible (%s)" % e.__class__.__name__
    r["raison"] = raison
    return r


def analyser_lot(elements, progression=None, arret=None, seuil=SEUIL_DOUBLON):
    """[(clé, chemin)] → {clé: info} avec, pour les doublons visuels, info['groupe'] (entier ≥ 1).

    progression(fait, total, clé, info) est appelée après chaque image ; arret() → True pour interrompre.
    """
    res = {}
    for k, (cle, chemin) in enumerate(elements, 1):
        if arret and arret():
            break
        info = analyser_image(chemin)
        info["groupe"] = None
        res[cle] = info
        if progression:
            progression(k, len(elements), cle, info)
    marquer_doublons(res, seuil)
    return res


def marquer_doublons(res, seuil=SEUIL_DOUBLON):
    hashes = {k: int(v["dhash"], 16) for k, v in res.items() if v.get("dhash")}
    for v in res.values():
        v["groupe"] = None
    for gid, g in enumerate(grouper_doublons(hashes, seuil), 1):
        for k in g:
            res[k]["groupe"] = gid
    return res


def a_verifier(info):
    """Photo à revoir : floue, ou membre d'un groupe de doublons visuels."""
    return bool(info.get("flou")) or bool(info.get("groupe"))


def filtrer(infos, filtre="toutes", annee=None, mois=None, appareil=None):
    """Clés des photos correspondant à un filtre (toutes | verifier | floues | doublons | non_analysees),
    éventuellement restreintes à une année / un mois ('AAAA', 'MM') / un appareil."""
    out = []
    for k, v in infos.items():
        if filtre == "verifier" and not a_verifier(v):
            continue
        if filtre == "floues" and not v.get("flou"):
            continue
        if filtre == "doublons" and not v.get("groupe"):
            continue
        if filtre == "non_analysees" and v.get("ok"):
            continue
        d = v.get("date") or ""
        if annee and d[:4] != str(annee):
            continue
        if mois and d[5:7] != "%02d" % int(mois):
            continue
        if appareil and (v.get("appareil") or "") != appareil:
            continue
        out.append(k)
    return out


def regrouper(infos):
    """Comptes par année, par mois (AAAA-MM) et par appareil, pour alimenter les filtres."""
    ans, mois, app = {}, {}, {}
    for v in infos.values():
        d = v.get("date")
        if d:
            ans[d[:4]] = ans.get(d[:4], 0) + 1
            mois[d[:7]] = mois.get(d[:7], 0) + 1
        a = v.get("appareil")
        if a:
            app[a] = app.get(a, 0) + 1
    return {"annees": ans, "mois": mois, "appareils": app}


# ───────────────────────────── Rangement en copie ─────────────────────────────

def dossier_date(date):
    """'2023-07-14' → ('2023', '07 - juillet') ; sans date : ('Date inconnue', '')."""
    if date and re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        m = int(date[5:7])
        if 1 <= m <= 12:
            return date[:4], "%02d - %s" % (m, MOIS[m - 1])
    return "Date inconnue", ""


def _nom_sur(nom):
    nom = re.sub(r"[\x00-\x1f<>:\"/\\|?*]", "_", os.path.basename(nom)).strip(" .") or "photo"
    return nom[:150]


def _ouvrir_exclusif(dossier, nom):
    """Crée un fichier neuf (jamais d'écrasement) : « nom.jpg », puis « nom (2).jpg »…"""
    base, ext = os.path.splitext(nom)
    for k in range(1, 10000):
        cible = os.path.join(dossier, nom if k == 1 else "%s (%d)%s" % (base, k, ext))
        try:
            return cible, open(cible, "xb")
        except FileExistsError:
            continue
    raise OSError("trop de fichiers de même nom")


def ranger_par_date(elements, dest, progression=None, arret=None):
    """Copie [(chemin, info)] vers dest/Année/Mois. Ne déplace ni ne supprime jamais l'original.

    Renvoie {'copies', 'erreurs', 'ignores', 'dossier'}. Un fichier déjà présent n'est jamais écrasé.
    """
    dest = os.path.abspath(dest)
    res = {"copies": 0, "erreurs": [], "ignores": 0, "dossier": dest}
    os.makedirs(dest, exist_ok=True)
    if os.path.islink(dest):
        raise OSError("destination invalide (lien symbolique)")
    for k, (chemin, info) in enumerate(elements, 1):
        if arret and arret():
            break
        try:
            an, mo = dossier_date((info or {}).get("date"))
            dossier = os.path.join(dest, an, mo) if mo else os.path.join(dest, an)
            os.makedirs(dossier, exist_ok=True)
            if any(os.path.islink(p) for p in (os.path.join(dest, an), dossier)):
                raise OSError("dossier de destination invalide (lien symbolique)")
            src_real = os.path.realpath(chemin)
            if os.path.dirname(src_real) == os.path.realpath(dossier) and \
                    os.path.basename(src_real) == _nom_sur(chemin):
                res["ignores"] += 1
                continue
            cible, out = _ouvrir_exclusif(dossier, _nom_sur(chemin))
            try:
                with open(chemin, "rb") as src, out:
                    shutil.copyfileobj(src, out, 1 << 20)
                try:
                    shutil.copystat(chemin, cible)
                except OSError:
                    pass
            except BaseException:
                try:
                    os.remove(cible)             # supprime seulement NOTRE copie incomplète
                except OSError:
                    pass
                raise
            res["copies"] += 1
        except OSError as e:
            res["erreurs"].append("%s : %s" % (os.path.basename(chemin), e.__class__.__name__))
        if progression:
            progression(k, len(elements))
    return res
