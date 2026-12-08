# -*- coding: utf-8 -*-
"""Formats reconnus par table : signature, fin du fichier, contrôle léger.

Chaque format est décrit par une ligne de FORMATS : famille, extension, catégorie, signature(s),
décalage de la signature et fonction qui donne la taille. Les fonctions sont écrites d'après les
spécifications publiques des formats (en-têtes, tailles inscrites dans l'en-tête, marqueurs de fin).

Une fonction de taille reçoit (carveurs, position, en-tête lu, ligne, paramètres…) et renvoie None
(ce n'est pas ce format) ou (taille, statut, note[, extension]). Un fichier dont la fin dépasse le
disque est rendu « partiel », jamais écarté."""

import re
import struct
import zlib

from .decompression import ArretDecompression, MEMOIRE_LZMA, blocs
from .fragments import Carved, fin_estimee

K = 1024
M = 1024 * 1024
G = 1024 * 1024 * 1024

ESTIMEE = "taille estimée : le format n'inscrit pas sa fin"

# ── catégories (dossier de sortie) ──────────────────────────────────────────
IMG, RAW, VID, AUD, DOC, MAIL, ARC = "Images", "Photos RAW", "Vidéos", "Audio", "Documents", "Mails", "Archives"
SAV, BASES, DISQ, PROG, WIN = "Sauvegardes", "Bases de données", "Images disque", "Programmes", "Traces Windows"
POL, CAO, JEUX, TXT = "Polices", "CAO et 3D", "Jeux", "Textes et pages web"


def _be(b, o, n):
    return int.from_bytes(b[o:o + n], "big")


def _le(b, o, n):
    return int.from_bytes(b[o:o + n], "little")


def _ascii4(t):
    return len(t) == 4 and all(0x20 <= x < 0x7F for x in t)


# ═════════════════════════════════════════════════════════════════════════════
#  Fonctions de taille génériques
# ═════════════════════════════════════════════════════════════════════════════
def champ(c, off, h, f, pos, fmt, add=0, mul=1, mini=16, maxi=4 * G):
    """Taille lue dans l'en-tête : valeur * mul + add."""
    n = struct.calcsize(fmt)
    if len(h) < pos + n:
        return None
    v = struct.unpack_from(fmt, h, pos)[0] * mul + add
    if not mini <= v <= maxi:
        return None
    return v, "complet", ""


def estime(c, off, h, f, maxi=64 * M):
    """Fin inconnue : premier secteur vide ou début d'un autre fichier connu."""
    end = fin_estimee(c.src, off, maxi)
    return (end - off, "complet", ESTIMEE) if end > off else None


def si(c, off, h, f, test, maxi=64 * M):
    """Fin inconnue, mais l'en-tête doit d'abord passer le contrôle test(en-tête)."""
    return estime(c, off, h, f, maxi) if test(h) else None


def fin(c, off, h, f, motif, maxi=64 * M, apres=0, depuis=0):
    """Marqueur de fin : le fichier s'arrête après la première occurrence de motif (+ apres octets)."""
    s, p, lim, prev = c.src, off + depuis, off + maxi, b""
    while p < lim:
        if c.stop and c.stop():
            return None
        blk = s.read(p, 256 * K)
        if not blk:
            break
        buf = prev + blk
        i = buf.find(motif)
        if i >= 0:
            return p - len(prev) + i + len(motif) + apres - off, "complet", ""
        prev = buf[-len(motif):]
        p += len(blk)
    end = fin_estimee(s, off, maxi)
    return (end - off, "partiel", "marqueur de fin introuvable") if end - off > 64 else None


_NON_TEXTE = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1a\x1c-\x1f\x7f]")


def fin_texte(src, off, maxi):
    """Fin d'une zone de texte : premier octet de contrôle (NUL, binaire…)."""
    p, lim = off, off + maxi
    while p < lim:
        blk = src.read(p, 64 * K)
        if not blk:
            break
        m = _NON_TEXTE.search(blk)
        if m:
            return p + m.start()
        p += len(blk)
    return min(p, lim)


def texte(c, off, h, f, motif=None, maxi=32 * M, casse=False, dernier=False, ext=None):
    """Fichier texte : jusqu'au marqueur de fin (motif) s'il est dans le texte, sinon fin du texte."""
    end = fin_texte(c.src, off, maxi)
    if end - off < 16:
        return None
    if motif:
        zone = c.src.read(off, end - off)
        z = zone.lower() if casse else zone
        m = motif.lower() if casse else motif
        i = z.rfind(m) if dernier else z.find(m)
        if i >= 0:
            j = i + len(m)
            while j < len(zone) and zone[j:j + 1] in (b"\r", b"\n") and j < i + len(m) + 2:
                j += 1
            return j, "complet", "", ext
        return end - off, "partiel", "fin du texte sans marqueur de fin", ext
    return end - off, "complet", "", ext


def boites(c, off, h, f, finales=(), maxi=4 * G, debut=0):
    """Suite de boîtes « taille 32 bits gros-boutiste + type » (JPEG 2000, JPEG XL, MJ2)."""
    s, p, vu, ext = c.src, off + debut, set(), None
    while p < off + maxi:
        b = s.read(p, 16)
        if len(b) < 8 or not _ascii4(b[4:8]):
            break
        n, t = _be(b, 0, 4), b[4:8]
        if n == 1:
            if len(b) < 16:
                break
            n = _be(b, 8, 8)
        elif n == 0:
            n = s.size - p
        if n < 8:
            break
        if t == b"ftyp" and ext is None:
            ext = {b"jp2 ": "jp2", b"jpx ": "jpx", b"jpm ": "jpm", b"mjp2": "mj2", b"mj2s": "mj2"}.get(s.read(p + 8, 4))
        vu.add(t)
        p += n
    if p == off + debut:
        return None
    st = "complet" if (not finales or vu & set(finales)) else "partiel"
    if p > s.size:
        p, st = s.size, "partiel"
    return p - off, st, "", ext


def morceaux(c, off, h, f, debut, entete=8, gros=True, taille64=False, ajout=0, pair=False, maxi=4 * G,
             types=None, fin_type=None):
    """Suite de blocs « type (4) + taille » (IFF, RIFF, Wwise, CAF…)."""
    s, p, n_ok = c.src, off + debut, 0
    while p < off + maxi:
        b = s.read(p, entete)
        if len(b) < entete or not _ascii4(b[:4]) or (types and b[:4] not in types):
            break
        n = int.from_bytes(b[4:entete], "big" if gros else "little")
        if taille64 and n == (1 << 64) - 1:
            return s.size - off, "complet", "dernier bloc jusqu'à la fin"
        p += entete + n + ajout + (n & 1 if pair else 0)
        n_ok += 1
        if fin_type and b[:4] == fin_type:
            break
    return (p - off, "complet", "") if n_ok else None


def pages(c, off, ps, valide, maxi=16 * G, vides=64):
    """Base de données à pages fixes : on avance tant que les pages ont un type connu ;
    quelques pages vides sont admises si une page valide suit."""
    s, p, last, zeros = c.src, off, off, 0
    while p < off + maxi:
        if c.stop and c.stop():
            break
        pg = s.read(p, ps)
        if len(pg) < ps:
            break
        if valide(pg):
            last, zeros = p + ps, 0
        elif not pg.strip(b"\0"):
            zeros += 1
            if zeros > vides:
                break
        else:
            break
        p += ps
    return last - off


# ═════════════════════════════════════════════════════════════════════════════
#  Images
# ═════════════════════════════════════════════════════════════════════════════
def ico(c, off, h, f):
    n = _le(h, 4, 2)
    if not 1 <= n <= 64 or len(h) < 6 + 16 * n:
        return None
    end = 6 + 16 * n
    for i in range(n):
        e = h[6 + 16 * i:22 + 16 * i]
        size, at = _le(e, 8, 4), _le(e, 12, 4)
        if e[3] not in (0, 255) or size < 12 or at < 6 + 16 * n or size > 16 * M:
            return None
        if h[2] == 1 and (_le(e, 4, 2) > 1 or _le(e, 6, 2) not in (0, 1, 4, 8, 16, 24, 32)):
            return None
        end = max(end, at + size)
    first = _le(h, 18, 4)
    d = c.src.read(off + first, 8)
    if d[:4] not in (b"\x28\x00\x00\x00", b"\x89PNG", b"\x6c\x00\x00\x00", b"\x7c\x00\x00\x00"):
        return None
    return end, "complet", ""


def icns(c, off, h, f):
    n = _be(h, 4, 4)
    if n < 16 or n > 64 * M or not _ascii4(h[8:12]) or _be(h, 12, 4) > n:
        return None
    return n, "complet", ""


_DXGI8 = set(range(70, 73)) | set(range(79, 82))
_DXGI16 = set(range(73, 79)) | set(range(82, 85)) | set(range(94, 100))


def dds(c, off, h, f):
    if len(h) < 148:
        return None
    ht, wd, mips, pff, cc, bits = _le(h, 12, 4), _le(h, 16, 4), _le(h, 28, 4), _le(h, 80, 4), h[84:88], _le(h, 88, 4)
    if not (0 < ht <= 32768 and 0 < wd <= 32768 and _le(h, 76, 4) == 32):
        return None
    hdr, bloc = 128, None
    if pff & 4:
        if cc == b"DXT1" or cc == b"ATI1" or cc == b"BC4U":
            bloc = 8
        elif cc in (b"DXT2", b"DXT3", b"DXT4", b"DXT5", b"ATI2", b"BC5U"):
            bloc = 16
        elif cc == b"DX10":
            hdr, fmt = 148, _le(h, 128, 4)
            bloc = 8 if fmt in _DXGI8 else 16 if fmt in _DXGI16 else None
    faces = 6 if _le(h, 112, 4) & 0x200 else 1
    total = 0
    for lv in range(max(1, min(mips, 16))):
        w, hh = max(1, wd >> lv), max(1, ht >> lv)
        if bloc:
            total += ((w + 3) // 4) * ((hh + 3) // 4) * bloc
        elif bits in (8, 16, 24, 32, 64, 128) and not pff & 4:
            total += w * hh * bits // 8
        else:
            return estime(c, off, h, f)
    return hdr + total * faces, "complet", ""


def pnm(c, off, h, f):
    m = re.match(rb"P([1-7fF])\s+(?:#[^\n]*\n\s*)*(\d+)\s+(?:#[^\n]*\n\s*)*(\d+)\s+(?:(\d+)\s)?", h[:256])
    k = h[1:2]
    if k == b"7":
        m7 = re.search(rb"WIDTH (\d+)\s+HEIGHT (\d+)\s+DEPTH (\d+)\s+MAXVAL (\d+)[\s\S]*?ENDHDR\n", h[:512])
        if not m7:
            return None
        w, hh, d, mx = (int(x) for x in m7.groups())
        return m7.end() + w * hh * d * (2 if mx > 255 else 1), "complet", "", "pam"
    if not m:
        return None
    w, hh = int(m.group(2)), int(m.group(3))
    if not (0 < w <= 65535 and 0 < hh <= 65535):
        return None
    ext = {b"1": "pbm", b"4": "pbm", b"2": "pgm", b"5": "pgm", b"3": "ppm", b"6": "ppm", b"f": "pfm", b"F": "pfm"}[k]
    if k in (b"1", b"2", b"3"):
        r = texte(c, off, h, f)
        return r and (r[0], r[1], r[2], ext)
    if k == b"4":
        return m.end(3) + 1 + (w + 7) // 8 * hh, "complet", "", ext
    if m.group(4) is None:
        return None
    mx = m.group(4)
    if k in (b"f", b"F"):
        return m.end(), "complet", "", ext
    mxv = int(mx)
    if not 0 < mxv < 65536:
        return None
    return m.end() + w * hh * (3 if k == b"6" else 1) * (2 if mxv > 255 else 1), "complet", "", ext


def pnm_pfm(c, off, h, f):
    m = re.match(rb"P[fF]\n(\d+) (\d+)\n(-?[0-9.]+)\n", h[:128])
    if not m:
        return None
    w, hh = int(m.group(1)), int(m.group(2))
    return m.end() + w * hh * (3 if h[1:2] == b"F" else 1) * 4, "complet", "", "pfm"


def sgi(c, off, h, f):
    rle, bpc, dim = h[2], h[3], _be(h, 4, 2)
    x, y, z = _be(h, 6, 2), _be(h, 8, 2), _be(h, 10, 2)
    if dim not in (1, 2, 3) or not (0 < x <= 16384 and 0 < y <= 16384 and 0 < z <= 4):
        return None
    if not rle:
        return 512 + x * y * z * bpc, "complet", ""
    n = y * z
    t = c.src.read(off + 512, 8 * n)
    if len(t) < 8 * n:
        return None
    st, ln = struct.unpack_from(">%dI" % n, t), struct.unpack_from(">%dI" % n, t, 4 * n)
    return max(a + b for a, b in zip(st, ln)), "complet", ""


def ras(c, off, h, f):
    w, hh, d, ln, typ, mapt, mapl = struct.unpack_from(">7I", h, 4)
    if d not in (1, 8, 24, 32) or not (0 < w <= 32768 and 0 < hh <= 32768) or typ > 5 or mapt > 2:
        return None
    if not ln:
        ln = ((w * d + 15) // 16) * 2 * hh
    return 32 + mapl + ln, "complet", ""


def pcx(c, off, h, f):
    bpp, x0, y0, x1, y1, planes = h[3], _le(h, 4, 2), _le(h, 6, 2), _le(h, 8, 2), _le(h, 10, 2), h[65]
    if bpp not in (1, 2, 4, 8) or x1 < x0 or y1 < y0 or planes not in (1, 3, 4) or h[64] != 0:
        return None
    if x1 - x0 > 16384 or y1 - y0 > 16384 or any(h[74:128]):
        return None
    return estime(c, off, h, f)


def tga(c, off, h, f):
    w, hh, bpp, desc = _le(h, 12, 2), _le(h, 14, 2), h[16], h[17]
    if not (0 < w <= 16384 and 0 < hh <= 16384) or bpp not in (8, 15, 16, 24, 32) or desc & 0xC0:
        return None
    px, n = (bpp + 7) // 8, w * hh
    if h[2] in (2, 3):
        end = 18 + n * px
    else:
        s, p, done = c.src, off + 18, 0
        buf, bp = b"", 0
        while done < n:
            if bp + 1 + 128 * px > len(buf):
                buf, bp = buf[bp:] + s.read(p, 256 * K), 0
                p += 256 * K
                if bp + 1 > len(buf):
                    return 18, "partiel", "image compressée tronquée"
            k = buf[bp]
            cnt = (k & 0x7F) + 1
            bp += 1 + (px if k & 0x80 else cnt * px)
            done += cnt
        end = p - len(buf) + bp - off
    pied = c.src.read(off + end, 64 * K + 26)
    i = pied.find(b"TRUEVISION-XFILE.\x00")
    if i >= 0:
        end += i + 18
    return end, "complet", ""


def fits(c, off, h, f):
    s, p, cartes = c.src, off, {}
    while p < off + 2880 * 200:
        blk = s.read(p, 2880)
        if len(blk) < 2880:
            return None
        p += 2880
        stop = False
        for i in range(0, 2880, 80):
            card = blk[i:i + 80]
            key = card[:8].strip()
            if key == b"END":
                stop = True
                break
            if card[8:10] == b"= ":
                cartes[key] = card[10:].split(b"/")[0].strip()
        if stop:
            break
    else:
        return None
    try:
        bitpix, naxis = abs(int(cartes[b"BITPIX"])), int(cartes[b"NAXIS"])
        n = 1 if naxis else 0
        for k in range(1, naxis + 1):
            n *= int(cartes[b"NAXIS%d" % k])
    except (KeyError, ValueError):
        return estime(c, off, h, f)
    data = (bitpix // 8 * n + 2879) // 2880 * 2880
    return p - off + data, "complet", ""


def jxr(c, off, h, f):
    ifd = _le(h, 4, 4)
    b = c.src.read(off + ifd, 2 + 12 * 64)
    if len(b) < 2:
        return None
    n = _le(b, 0, 2)
    if not 1 <= n <= 64:
        return None
    v = {}
    for i in range(n):
        e = b[2 + 12 * i:14 + 12 * i]
        if len(e) == 12:
            v[_le(e, 0, 2)] = _le(e, 8, 4)
    if 0xBCC0 not in v or 0xBCC1 not in v:
        return None
    end = v[0xBCC0] + v[0xBCC1]
    if 0xBCC2 in v and 0xBCC3 in v:
        end = max(end, v[0xBCC2] + v[0xBCC3])
    return end, "complet", ""


def png_like(c, off, h, f, fin_chunk):
    """MNG / JNG : blocs PNG (longueur, type, données, CRC) jusqu'au bloc final."""
    s, p = c.src, off + 8
    while p < off + 1 * G:
        b = s.read(p, 8)
        if len(b) < 8:
            break
        n, t = _be(b, 0, 4), b[4:8]
        if n > 256 * M or not t.isalpha():
            break
        d = s.read(p + 8, n + 4)
        if len(d) < n + 4 or zlib.crc32(t + d[:n]) & 0xFFFFFFFF != _be(d, n, 4):
            return (p - off, "partiel", "bloc abîmé") if p > off + 8 else None
        p += 12 + n
        if t == fin_chunk:
            return p - off, "complet", ""
    return (p - off, "partiel", "bloc final manquant") if p > off + 8 else None


def eps_bin(c, off, h, f):
    e = struct.unpack_from("<6I", h, 4)
    if e[0] < 30 or e[1] == 0:
        return None
    return max(e[0] + e[1], e[2] + e[3], e[4] + e[5]), "complet", ""


def emf(c, off, h, f):
    if h[:4] != b"\x01\x00\x00\x00" or _le(h, 4, 4) < 88:
        return None
    n = _le(h, 48, 4)
    if n < 100:
        return None
    return n, "complet", ""


def wmf(c, off, h, f):
    if _le(h, 22, 2) not in (1, 2) or _le(h, 24, 2) != 9 or _le(h, 26, 2) not in (0x100, 0x300):
        return None
    return 22 + _le(h, 28, 4) * 2, "complet", ""


def ps(c, off, h, f):
    ligne = h[:h.find(b"\n")] if b"\n" in h[:200] else h[:200]
    ext = "eps" if b"EPSF" in ligne else "ps"
    if b"%%Creator: Adobe Illustrator" in h[:2048]:
        ext = "ai"
    r = texte(c, off, h, f, b"%%EOF", 256 * M, dernier=True)
    return r and (r[0], r[1], r[2], ext)


def dpx(c, off, h, f):
    gros = h[:4] == b"SDPX"
    n = _be(h, 16, 4) if gros else _le(h, 16, 4)
    if h[8:10] not in (b"V1", b"V2") or n < 2048:
        return None
    return n, "complet", ""


def cineon(c, off, h, f):
    n = _be(h, 20, 4)
    if n < 1024 or _be(h, 4, 4) > n:
        return None
    return n, "complet", ""


def qoi(c, off, h, f):
    w, hh = _be(h, 4, 4), _be(h, 8, 4)
    if not (0 < w <= 65536 and 0 < hh <= 65536) or h[12] not in (3, 4) or h[13] > 1:
        return None
    return fin(c, off, h, f, b"\x00\x00\x00\x00\x00\x00\x00\x01", 1 * G, depuis=14)


def clip(c, off, h, f):
    n = _be(h, 8, 8)
    if n < 64 or h[24:32] != b"CHNKHead":
        return None
    return n, "complet", ""


# ═════════════════════════════════════════════════════════════════════════════
#  Vidéo
# ═════════════════════════════════════════════════════════════════════════════
def realmedia(c, off, h, f):
    s, p, vu = c.src, off, set()
    while True:
        b = s.read(p, 10)
        if len(b) < 10 or b[:4] not in (b".RMF", b"PROP", b"MDPR", b"CONT", b"DATA", b"INDX", b"RMMD", b"RJMD"):
            break
        n = _be(b, 4, 4)
        if n < 10:
            break
        vu.add(b[:4])
        p += n
    if b"DATA" not in vu:
        return None
    return p - off, "complet", ""


def swf(c, off, h, f):
    if not 1 <= h[3] <= 50:
        return None
    n = _le(h, 4, 4)
    if h[:1] == b"F":
        return (n, "complet", "") if 21 <= n <= 512 * M else None
    if h[:1] == b"Z":
        return 17 + _le(h, 8, 4), "complet", ""
    d, p = zlib.decompressobj(), off + 8
    while p < off + 512 * M:
        blk = c.src.read(p, 256 * K)
        if not blk:
            break
        try:
            for _ in blocs(d, blk, c.stop):
                pass
        except ArretDecompression:
            return None
        except zlib.error:
            return None if p == off + 8 else (p - off, "partiel", "flux compressé abîmé")
        if d.eof:
            return p + len(blk) - len(d.unused_data) - off, "complet", ""
        p += len(blk)
    return (p - off, "partiel", "") if p > off + 8 else None


def _ber(b, p):
    if p >= len(b):
        return None, p
    x = b[p]
    if x < 0x80:
        return x, p + 1
    n = x & 0x7F
    if not 1 <= n <= 8 or p + 1 + n > len(b):
        return None, p
    return _be(b, p + 1, n), p + 1 + n


def mxf(c, off, h, f):
    s, p, n_ok = c.src, off, 0
    while p < off + 256 * G:
        b = s.read(p, 32)
        if len(b) < 17 or b[:4] != b"\x06\x0e\x2b\x34":
            break
        n, q = _ber(b, 16)
        if n is None:
            break
        p += q + n
        n_ok += 1
        if c.stop and c.stop():
            break
    return (p - off, "complet", "") if n_ok >= 2 else None


def r3d(c, off, h, f):
    s, p, n_ok = c.src, off, 0
    while p < off + 256 * G:
        b = s.read(p, 8)
        if len(b) < 8 or b[4:5] != b"R" or not _ascii4(b[4:8]):
            break
        n = _be(b, 0, 4)
        if n < 8:
            break
        p += n
        n_ok += 1
    return (p - off, "complet", "") if n_ok else None


def ivf(c, off, h, f):
    if _le(h, 6, 2) != 32:
        return None
    s, p, n = c.src, off + 32, _le(h, 24, 4)
    k = 0
    while k < n or not n:
        b = s.read(p, 12)
        if len(b) < 12:
            break
        ln = _le(b, 0, 4)
        if ln == 0 or ln > 64 * M:
            break
        p += 12 + ln
        k += 1
    return (p - off, "complet" if k >= n else "partiel", "") if k else None


def y4m(c, off, h, f):
    ligne = h[:h.find(b"\n")] if b"\n" in h[:512] else None
    if ligne is None:
        return None
    par = dict((t[:1], t[1:]) for t in ligne.split(b" ")[1:] if t)
    try:
        w, hh = int(par[b"W"]), int(par[b"H"])
    except (KeyError, ValueError):
        return None
    cs = par.get(b"C", b"420")
    taille = w * hh * (3 if cs.startswith(b"444") else 2 if cs.startswith(b"422") else 1 if cs.startswith(b"mono") else 1.5)
    taille = int(taille) * (2 if b"p1" in cs or b"p9" in cs else 1)
    s, p, k = c.src, off + len(ligne) + 1, 0
    while True:
        b = s.read(p, 256)
        if not b.startswith(b"FRAME"):
            break
        j = b.find(b"\n")
        if j < 0:
            break
        p += j + 1 + taille
        k += 1
    return (min(p, s.size) - off, "complet", "") if k else None


def bink(c, off, h, f):
    n = _le(h, 4, 4) + 8
    if n < 64 or not 0 < _le(h, 8, 4) < 1000000:
        return None
    return n, "complet", ""


def dhav(c, off, h, f):
    s, p, k = c.src, off, 0
    while p < off + 64 * G:
        b = s.read(p, 16)
        if b[:4] != b"DHAV":
            break
        n = _le(b, 12, 4)
        if n < 24 or n > 16 * M or s.read(p + n - 8, 4) != b"dhav":
            break
        p += n
        k += 1
        if c.stop and c.stop() and k & 255 == 0:
            break
    return (p - off, "complet", "") if k >= 2 else None


def nsv(c, off, h, f):
    n = _le(h, 8, 4)
    if n == 0xFFFFFFFF:
        return estime(c, off, h, f, 4 * G)
    return (n, "complet", "") if n >= _le(h, 4, 4) >= 28 else None


def fli(c, off, h, f):
    n, frames, w, hh, d = _le(h, 0, 4), _le(h, 6, 2), _le(h, 8, 2), _le(h, 10, 2), _le(h, 12, 2)
    if not (128 < n <= 2 * G and 0 < frames <= 4000 and 0 < w <= 4096 and 0 < hh <= 4096 and d in (8, 15, 16, 24)):
        return None
    if _le(h, 128 + 4, 2) != 0xF1FA and _le(h, 128 + 4, 2) != 0xF100:
        return None
    return n, "complet", "", "fli" if h[4] == 0x11 else "flc"


def ifo(c, off, h, f):
    n = _be(h, 0x1C, 4)
    if not 0 < n < 4096:
        return None
    return (n + 1) * 2048, "complet", ""


def m2v(c, off, h, f):
    w, hh = (h[4] << 4) | (h[5] >> 4), ((h[5] & 15) << 8) | h[6]
    if not (w and hh) or not 1 <= h[7] >> 4 <= 4 or not 1 <= h[7] & 15 <= 8:
        return None
    return fin(c, off, h, f, b"\x00\x00\x01\xb7", 4 * G)


# ═════════════════════════════════════════════════════════════════════════════
#  Audio
# ═════════════════════════════════════════════════════════════════════════════
def ape(c, off, h, f):
    ver = _le(h, 4, 2)
    if ver < 3980:
        return estime(c, off, h, f, 2 * G) if 3800 <= ver < 3980 else None
    d = struct.unpack_from("<7I", h, 8)
    if d[0] < 52 or d[0] > 1024:
        return None
    n = d[0] + d[1] + d[2] + d[3] + d[4] + (d[5] << 32) + d[6]
    return n, "complet", ""


def wavpack(c, off, h, f):
    s, p, k = c.src, off, 0
    while p < off + 4 * G:
        b = s.read(p, 10)
        if b[:4] != b"wvpk" or not 0x402 <= _le(b, 8, 2) <= 0x410:
            break
        n = _le(b, 4, 4)
        if n < 24 or n > 1 * M:
            break
        p += n + 8
        k += 1
    return (p - off, "complet", "") if k else None


def snd(c, off, h, f):
    debut, n, enc = _be(h, 4, 4), _be(h, 8, 4), _be(h, 12, 4)
    if debut < 24 or debut > 64 * K or not 1 <= enc <= 27 or not 0 < _be(h, 20, 4) <= 16:
        return None
    if n == 0xFFFFFFFF:
        return estime(c, off, h, f, 2 * G)
    return debut + n, "complet", ""


def voc(c, off, h, f):
    s, p = c.src, off + _le(h, 20, 2)
    if p - off != 26:
        return None
    while p < off + 1 * G:
        b = s.read(p, 4)
        if not b:
            break
        if b[0] == 0:
            return p + 1 - off, "complet", ""
        if b[0] > 9:
            break
        p += 4 + _le(b, 1, 3)
    return (p - off, "partiel", "bloc final manquant") if p > off + 26 else None


def _trames(c, off, long_de, minimum, maxi=2 * G):
    """Flux de trames sans en-tête global : on enchaîne les trames tant que chacune est valide."""
    s, p, k = c.src, off, 0
    buf, base = b"", off
    while p < off + maxi:
        if p + 32 > base + len(buf):
            base, buf = p, s.read(p, 512 * K)
            if len(buf) < 16:
                break
        n = long_de(buf, p - base)
        if not n:
            break
        p += n
        k += 1
    if k < minimum:
        return None
    return min(p, s.size) - off, "complet", ""


def _adts(b, i):
    if b[i] != 0xFF or (b[i + 1] & 0xF6) != 0xF0 or (b[i + 2] >> 2) & 15 > 12:
        return 0
    n = ((b[i + 3] & 3) << 11) | (b[i + 4] << 3) | (b[i + 5] >> 5)
    return n if n >= 7 else 0


_AC3 = [64, 64, 80, 80, 96, 96, 112, 112, 128, 128, 160, 160, 192, 192, 224, 224, 256, 256, 320, 320, 384, 384,
        448, 448, 512, 512, 640, 640, 768, 768, 896, 896, 1024, 1024, 1152, 1152, 1280, 1280]


def _ac3(b, i):
    if b[i] != 0x0B or b[i + 1] != 0x77:
        return 0
    bsid = b[i + 5] >> 3
    if bsid <= 10:
        fs, code = b[i + 4] >> 6, b[i + 4] & 0x3F
        if fs == 3 or code >= 38:
            return 0
        w = _AC3[code]                     # mots de 16 bits à 48 kHz
        if fs == 0:
            return w * 2
        if fs == 1:                        # 44,1 kHz
            return (w * 48000 // 44100 + (code & 1)) * 2
        return w * 3                       # 32 kHz : 1,5 fois plus de mots
    if bsid <= 16:
        return (((b[i + 2] & 7) << 8) | b[i + 3]) * 2 + 2
    return 0


def _dts(b, i):
    if b[i:i + 4] != b"\x7f\xfe\x80\x01":
        return 0
    n = (((b[i + 5] & 3) << 12) | (b[i + 6] << 4) | (b[i + 7] >> 4)) + 1
    return n if n >= 96 else 0


def adts(c, off, h, f):
    return _trames(c, off, _adts, 16)


def ac3(c, off, h, f):
    r = _trames(c, off, _ac3, 16)
    return r and (r[0], r[1], r[2], "eac3" if h[5] >> 3 > 10 else "ac3")


def dts(c, off, h, f):
    return _trames(c, off, _dts, 8)


def caf(c, off, h, f):
    return morceaux(c, off, h, f, 8, entete=12, taille64=True, maxi=64 * G)


def dsf(c, off, h, f):
    n = _le(h, 12, 8)
    return (n, "complet", "") if 92 <= n <= 64 * G and h[28:32] == b"fmt " else None


def dff(c, off, h, f):
    n = _be(h, 4, 8) + 12
    return (n, "complet", "") if h[12:16] == b"DSD " and n > 64 else None


def flp(c, off, h, f):
    if h[14:18] != b"FLdt":
        return None
    return 22 + _le(h, 18, 4), "complet", ""


def mod_amiga(c, off, h, f):
    b = c.src.read(off, 1084)
    if len(b) < 1084 or not 1 <= b[950] <= 128:
        return None
    pat = max(b[952:1080]) + 1
    if pat > 100:
        return None
    n = 1084 + pat * 1024
    for i in range(31):
        n += _be(b, 20 + 30 * i + 22, 2) * 2
    return n, "complet", ""


def spc(c, off, h, f):
    n = 66048
    x = c.src.read(off + n, 8)
    if x[:4] == b"xid6":
        n += 8 + _le(x, 4, 4)
    return n, "complet", ""


def vgm(c, off, h, f):
    n = _le(h, 4, 4) + 4
    return (n, "complet", "") if 64 <= n <= 256 * M else None


_PSF = {1: "psf", 2: "psf2", 0x11: "ssf", 0x21: "usf", 0x22: "gsf", 0x23: "snsf", 0x41: "qsf"}


def psf(c, off, h, f):
    ext = _PSF.get(h[3])
    if not ext:
        return None
    n = 16 + _le(h, 4, 4) + _le(h, 8, 4)
    if n > 256 * M:
        return None
    t = c.src.read(off + n, 5)
    if t == b"[TAG]":
        n = fin_texte(c.src, off + n, 64 * K) - off
    return n, "complet", "", ext


def fsb5(c, off, h, f):
    ver = _le(h, 4, 4)
    n = (60 if ver == 1 else 64) + _le(h, 12, 4) + _le(h, 16, 4) + _le(h, 20, 4)
    return (n, "complet", "") if ver in (0, 1) and _le(h, 8, 4) else None


def nintendo_flux(c, off, h, f):
    gros = h[4:6] == b"\xfe\xff"
    if not gros and h[4:6] != b"\xff\xfe":
        return None
    if h[:4] == b"RSTM":
        n = _be(h, 8, 4)
    else:
        n = _be(h, 12, 4) if gros else _le(h, 12, 4)
    return (n, "complet", "") if 64 <= n <= 1 * G else None


def adx(c, off, h, f):
    cp = _be(h, 2, 2)
    if c.src.read(off + cp - 2, 6) != b"(c)CRI":
        return None
    return estime(c, off, h, f)


def mus(c, off, h, f):
    n, debut = _le(h, 4, 2), _le(h, 6, 2)
    return (debut + n, "complet", "") if 16 <= debut < 4096 and n else None


# ═════════════════════════════════════════════════════════════════════════════
#  Documents
# ═════════════════════════════════════════════════════════════════════════════
def djvu(c, off, h, f):
    if h[12:16] not in (b"DJVU", b"DJVM", b"DJVI", b"THUM"):
        return None
    return 12 + _be(h, 8, 4), "complet", ""


def pdb(c, off, h, f):
    ext = {b"BOOKMOBI": "mobi", b"TEXtREAd": "pdb"}.get(h[60:68])
    n = _be(h, 76, 2)
    if not ext or not 1 <= n <= 65535:
        return None
    t = c.src.read(off + 78, 8 * n)
    if len(t) < 8 * n:
        return None
    prec = 0
    for i in range(n):
        o = _be(t, 8 * i, 4)
        if o < 78 + 8 * n - 8 or o < prec:
            return None
        prec = o
    end = fin_estimee(c.src, off + prec + 1, 16 * M)
    return end - off, "complet", ESTIMEE, ext


def chm(c, off, h, f):
    s0 = _le(h, 0x38, 8)
    if not 0x58 <= s0 < 4096:
        return None
    b = c.src.read(off + s0, 24)
    if _le(b, 0, 4) != 0x1FE:
        return None
    n = _le(b, 8, 8)
    return (n, "complet", "") if n > s0 else None


def hlp(c, off, h, f):
    n = _le(h, 12, 4)
    return (n, "complet", "") if 16 < _le(h, 4, 4) < n else None


def wpc(c, off, h, f):
    ext = {1: "wpd", 0x16: "wpg"}.get(h[9])
    if not ext or _le(h, 4, 4) < 16:
        return None
    r = estime(c, off, h, f)
    return r and (r[0], r[1], r[2], ext)


# ═════════════════════════════════════════════════════════════════════════════
#  Archives, images disque
# ═════════════════════════════════════════════════════════════════════════════
def cab(c, off, h, f):
    n = _le(h, 8, 4)
    if h[24:26] != b"\x03\x01" or not 36 <= _le(h, 16, 4) < n:
        return None
    return n, "complet", ""


def _octal(b):
    b = b.strip(b"\0 ")
    if not b:
        return 0
    if b[0] & 0x80:
        return int.from_bytes(b[1:], "big")
    return int(b, 8)


def _tar_ok(blk):
    try:
        somme = _octal(blk[148:156])
    except ValueError:
        return False
    return somme == sum(blk[:148]) + 256 + sum(blk[156:512])


def tar(c, off, h, f):
    s, p, k = c.src, off, 0
    while p < off + 256 * G:
        blk = s.read(p, 512)
        if len(blk) < 512:
            break
        if not blk.strip(b"\0"):
            nx = s.read(p + 512, 512)
            return (p + 1024 - off if not nx.strip(b"\0") else p - off), "complet", ""
        if not _tar_ok(blk):
            break
        try:
            n = _octal(blk[124:136])
        except ValueError:
            break
        p += 512 + (n + 511) // 512 * 512
        k += 1
        if c.stop and c.stop():
            break
    return (p - off, "partiel", "fin d'archive manquante") if k else None


def cpio(c, off, h, f):
    s, p, k = c.src, off, 0
    while p < off + 64 * G:
        b = s.read(p, 110)
        if b[:6] in (b"070701", b"070702"):
            try:
                n, nl = int(b[54:62], 16), int(b[94:102], 16)
            except ValueError:
                break
            name = s.read(p + 110, nl)
            q = (p + 110 + nl + 3) & ~3
            p = (q + n + 3) & ~3
        elif b[:6] == b"070707":
            try:
                nl, n = int(b[59:65], 8), int(b[65:76], 8)
            except ValueError:
                break
            name = s.read(p + 76, nl)
            p += 76 + nl + n
        else:
            break
        k += 1
        if name.startswith(b"TRAILER!!!"):
            return (p + 511) // 512 * 512 - off if (p - off) % 512 else p - off, "complet", ""
    return (p - off, "partiel", "fin d'archive manquante") if k else None


def ar(c, off, h, f):
    s, p, k, ext = c.src, off + 8, 0, "a"
    while True:
        b = s.read(p, 60)
        if len(b) < 60 or b[58:60] != b"`\n":
            break
        try:
            n = int(b[48:58])
        except ValueError:
            break
        if k == 0 and b[:13] == b"debian-binary":
            ext = "deb"
        p += 60 + n + (n & 1)
        k += 1
    return (p - off, "complet", "", ext) if k else None


def _zstd_frame(s, p, maxi):
    b = s.read(p, 18)
    if len(b) < 6 or b[:4] != b"\x28\xb5\x2f\xfd":
        return None
    fhd = b[4]
    if fhd & 0x08:
        return None
    single, fcs, did = fhd & 0x20, fhd >> 6, fhd & 3
    q = p + 5 + (0 if single else 1) + (0, 1, 2, 4)[did] + ((1 if single else 0), 2, 4, 8)[fcs]
    lim = p + maxi
    while q < lim:
        bh = s.read(q, 3)
        if len(bh) < 3:
            return None
        v = bh[0] | bh[1] << 8 | bh[2] << 16
        last, typ, n = v & 1, (v >> 1) & 3, v >> 3
        if typ == 3 or n > 128 * K:
            return None
        q += 3 + (1 if typ == 1 else n)
        if last:
            return q + (4 if fhd & 4 else 0)
    return None


def zstd(c, off, h, f):
    p = _zstd_frame(c.src, off, 64 * G)
    if p is None:
        return None
    while True:
        q = _zstd_frame(c.src, p, 64 * G)
        if q is None:
            break
        p = q
    return p - off, "complet", ""


def lz4(c, off, h, f):
    flg = h[4]
    if flg >> 6 != 1 or flg & 2:
        return None
    s, p = c.src, off + 4 + 2 + (8 if flg & 8 else 0) + (4 if flg & 1 else 0) + 1
    while p < off + 64 * G:
        b = s.read(p, 4)
        if len(b) < 4:
            return (p - off, "partiel", "") if p > off + 16 else None
        n = _le(b, 0, 4)
        if n == 0:
            return p + 4 + (4 if flg & 4 else 0) - off, "complet", ""
        if n & 0x7FFFFFFF > 4 * M:
            return None
        p += 4 + (n & 0x7FFFFFFF) + (4 if flg & 16 else 0)
    return None


def lzh(c, off, h, f):
    s, p, k = c.src, off, 0
    while p < off + 4 * G:
        b = s.read(p, 24)
        if len(b) < 22 or b[0] == 0:
            if k:
                return p + (1 if b[:1] == b"\0" else 0) - off, "complet", ""
            return None
        if b[2:4] not in (b"-l", ) or b[6:7] != b"-":
            break
        lvl, csz = b[20], _le(b, 7, 4)
        if lvl in (0, 1):
            p += 2 + b[0] + csz
        elif lvl == 2:
            p += _le(b, 0, 2) + csz
        else:
            break
        k += 1
    return (p - off, "partiel", "") if k else None


def arj(c, off, h, f):
    s, p, k = c.src, off, 0
    while p < off + 4 * G:
        b = s.read(p, 4)
        if b[:2] != b"\x60\xea":
            break
        n = _le(b, 2, 2)
        if n == 0:
            return p + 4 - off, "complet", ""
        if n > 2600:
            break
        hdr = s.read(p + 4, n + 4)
        if len(hdr) < n + 4 or zlib.crc32(hdr[:n]) & 0xFFFFFFFF != _le(hdr, n, 4):
            break
        q = p + 8 + n
        while True:
            e = s.read(q, 2)
            if len(e) < 2:
                break
            en = _le(e, 0, 2)
            q += 2
            if en == 0:
                break
            q += en + 4
        p = q + (_le(hdr, 12, 4) if k else 0)
        k += 1
    return (p - off, "partiel", "fin d'archive manquante") if k > 1 else None


def sit(c, off, h, f):
    if h[:4] == b"SIT!":
        n = _be(h, 6, 4)
        return (n, "complet", "") if h[10:14] == b"rLau" and n > 22 else None
    return estime(c, off, h, f, 4 * G)


def squashfs(c, off, h, f):
    if _le(h, 28, 2) != 4:
        return None
    n = _le(h, 40, 8)
    return (n, "complet", "") if 96 < n < 64 * G else None


def cramfs(c, off, h, f):
    n = _le(h, 4, 4)
    return (n, "complet", "") if h[16:32] == b"Compressed ROMFS" and n > 64 else None


def wim(c, off, h, f):
    if _le(h, 8, 4) != 0xD0:
        return None
    end = 0xD0
    for at in (0x30, 0x48, 0x60, 0x7C):
        taille = _le(h, at, 7)
        o = _le(h, at + 8, 8)
        if taille and o:
            end = max(end, o + taille)
    ext = "esd" if _le(h, 16, 4) & 0x80000 else "wim"
    return end, "complet", "", ext


def e01(c, off, h, f):
    s, p, k = c.src, off + 13, 0
    while k < 100000:
        b = s.read(p, 76)
        if len(b) < 76:
            return (p - off, "partiel", "segment incomplet") if k else None
        t, nx = b[:16].rstrip(b"\0"), _le(b, 16, 8)
        if not t or not t.isalpha():
            return None if not k else (p - off, "partiel", "")
        if t in (b"done", b"next") or nx == p - off:
            return p + 76 - off, "complet", ""
        if nx <= p - off:
            break
        p = off + nx
        k += 1
    return (p - off, "partiel", "") if k else None


def iso(c, off, h, f):
    b = c.src.read(off + 0x8000, 0x88)
    if len(b) < 0x88 or b[0] != 1 or b[1:6] != b"CD001":
        return None
    n, nb, bs = _le(b, 0x50, 4), _be(b, 0x54, 4), _le(b, 0x80, 2)
    if n != nb or bs not in (512, 1024, 2048, 4096) or n < 16:
        return None
    return n * bs, "complet", ""


def vhd(c, off, h, f):
    typ = _be(h, 60, 4)
    if typ not in (3, 4):            # disque fixe : la signature n'est qu'à la fin, rien à chercher ici
        return None
    dyn = _be(h, 16, 8)
    d = c.src.read(off + dyn, 1024)
    if d[:8] != b"cxsparse":
        return None
    bat, n, bs = _be(d, 16, 8), _be(d, 28, 4), _be(d, 32, 4)
    if not (0 < n <= 4 * M and bs in (512 * K, 2 * M, 1 * M, 4 * M, 16 * M, 32 * M, 256 * M)):
        return None
    t = c.src.read(off + bat, 4 * n)
    vals = [x for x in struct.unpack_from(">%dI" % (len(t) // 4), t) if x != 0xFFFFFFFF]
    bitmap = ((bs // 512 // 8) + 511) // 512 * 512
    end = (max(vals) * 512 + bitmap + bs if vals else bat + 4 * n) + 512
    return end, "complet", ""


def vdi(c, off, h, f):
    if _le(h, 0x44, 4) not in (0x00010001, 0x00010000):
        return None
    data, bloc, alloue = _le(h, 0x158, 4), _le(h, 0x178, 4), _le(h, 0x184, 4)
    if not (bloc and 0x200 <= data <= 64 * M) or bloc > 64 * M:
        return None
    return data + alloue * bloc, "complet", ""


def vmdk(c, off, h, f):
    cap, grain, gtes, gd = _le(h, 12, 8), _le(h, 20, 8), _le(h, 44, 4), _le(h, 56, 8)
    if _le(h, 4, 4) not in (1, 2, 3) or not grain or grain > 1024 or not gtes or cap > (1 << 40):
        return None
    if _le(h, 8, 4) & 0x10000 or gd == 0xFFFFFFFFFFFFFFFF:
        return estime(c, off, h, f, 256 * G)
    ngt = -(-cap // (grain * gtes))
    s = c.src
    gdt = s.read(off + gd * 512, 4 * ngt)
    fin_s = max(_le(h, 64, 8), 1)
    for i in range(len(gdt) // 4):
        gt = _le(gdt, 4 * i, 4)
        if gt:
            t = s.read(off + gt * 512, 4 * gtes)
            if t:
                fin_s = max(fin_s, max(struct.unpack_from("<%dI" % (len(t) // 4), t)) + grain, gt + (4 * gtes + 511) // 512)
    return fin_s * 512, "complet", ""


def hdd(c, off, h, f):
    pistes, n = _le(h, 28, 4), _le(h, 32, 4)
    if _le(h, 16, 4) != 2 or not 0 < pistes <= 65536 or not 0 < n <= 16 * M:
        return None
    t = c.src.read(off + 64, 4 * n)
    vals = [x for x in struct.unpack_from("<%dI" % (len(t) // 4), t) if x]
    return ((max(vals) + pistes) * 512 if vals else 64 + 4 * n), "complet", ""


def rpm(c, off, h, f):
    if h[4] not in (3, 4):
        return None
    s, p = c.src, off + 96
    for pad in (True, False):
        b = s.read(p, 16)
        if b[:4] != b"\x8e\xad\xe8\x01":
            return None
        p += 16 + 16 * _be(b, 8, 4) + _be(b, 12, 4)
        if pad:
            p = off + (p - off + 7) // 8 * 8
    m = s.read(p, 6)
    if m[:3] == b"\x1f\x8b\x08":
        dec = zlib.decompressobj(31)
    elif m[:6] == b"\xfd7zXZ\x00":
        import lzma
        dec = lzma.LZMADecompressor(lzma.FORMAT_XZ, memlimit=MEMOIRE_LZMA)
    elif m[:4] == b"\x28\xb5\x2f\xfd":
        q = _zstd_frame(s, p, 16 * G)
        return (q - off, "complet", "") if q else (p - off, "partiel", "contenu compressé abîmé")
    else:
        return estime(c, off, h, f, 4 * G)
    q = p
    while q < p + 16 * G:
        blk = s.read(q, 256 * K)
        if not blk:
            break
        try:
            for _ in blocs(dec, blk, c.stop):
                pass
        except ArretDecompression:
            return None
        except Exception:
            return q - off, "partiel", "contenu compressé abîmé"
        if dec.eof:
            return q + len(blk) - len(dec.unused_data) - off, "complet", ""
        q += len(blk)
    return q - off, "partiel", ""


def lzma_seul(c, off, h, f):
    dico = _le(h, 1, 4)
    base = dico // 3 if dico % 3 == 0 else dico       # 2^n ou 3 * 2^n
    if dico < 4096 or dico > 1536 * M or base & (base - 1):
        return None
    n = _le(h, 5, 8)
    if n != (1 << 64) - 1 and n > 64 * G:
        return None
    try:
        import lzma
    except ImportError:
        return None
    r = c._stream(off, "lzma", lzma.LZMADecompressor(lzma.FORMAT_ALONE, memlimit=MEMOIRE_LZMA),
                  erreurs=(lzma.LZMAError,))
    return r and (r.size, r.status, r.note)


def _lzw_ok(h, n_codes=200):
    """Début d'un flux LZW de compress (.Z) : codes de 9 bits, chacun au plus égal à la prochaine entrée libre."""
    bloc, maxi = h[2] & 0x80, h[2] & 0x1F
    if not 9 <= maxi <= 16 or h[2] & 0x60:
        return False
    libre = 257 if bloc else 256
    bits = int.from_bytes(h[3:3 + (n_codes * 9 + 7) // 8], "little")
    if (len(h) - 3) * 8 < n_codes * 9:
        return False
    for k in range(n_codes):
        code = (bits >> (9 * k)) & 0x1FF
        if bloc and code == 256:
            return k > 0                      # remise à zéro du dictionnaire : la suite est réalignée
        if (k == 0 and code > 255) or code > libre:
            return False
        if k:
            libre += 1
        if libre >= 511:
            break
    return True


def unix_z(c, off, h, f):
    return estime(c, off, h, f, 1 * G) if _lzw_ok(h) else None


def mpq(c, off, h, f):
    if h[3] == 0x1B:
        return None
    hs, n = _le(h, 4, 4), _le(h, 8, 4)
    return (n, "complet", "") if hs in (32, 44, 68, 208) and n > hs else None


def nsp(c, off, h, f):
    n, st = _le(h, 4, 4), _le(h, 8, 4)
    if not 0 < n <= 4096 or st > 1 * M:
        return None
    t = c.src.read(off + 16, 24 * n)
    debut, end = 16 + 24 * n + st, 0
    for i in range(n):
        o, sz = _le(t, 24 * i, 8), _le(t, 24 * i + 8, 8)
        end = max(end, o + sz)
    return debut + end, "complet", ""


# ═════════════════════════════════════════════════════════════════════════════
#  Programmes, traces Windows
# ═════════════════════════════════════════════════════════════════════════════
def pe(c, off, h, f):
    lf = _le(h, 60, 4)
    if not 64 <= lf <= 2048 or len(h) < lf + 24:
        return None
    sig = h[lf:lf + 4]
    if sig[:2] in (b"NE", b"LE", b"LX"):
        r = estime(c, off, h, f)
        return r and (r[0], r[1], r[2], "exe")
    if sig != b"PE\0\0":
        return None
    ns, opt, carac = _le(h, lf + 6, 2), _le(h, lf + 20, 2), _le(h, lf + 22, 2)
    if not 1 <= ns <= 96 or opt not in (0xE0, 0xF0) and opt < 0x60:
        return None
    o = lf + 24
    b = c.src.read(off, o + opt + 40 * ns)
    magic = _le(b, o, 2)
    if magic not in (0x10B, 0x20B):
        return None
    sub = _le(b, o + 68, 2)
    dd = o + (96 if magic == 0x10B else 112)
    end = _le(b, o + 60, 4)          # taille des en-têtes
    for i in range(ns):
        sh = o + opt + 40 * i
        raw, ptr = _le(b, sh + 16, 4), _le(b, sh + 20, 4)
        if raw and ptr:
            end = max(end, ptr + raw)
    nd = _le(b, dd - 4, 4)
    if nd > 4 and len(b) >= dd + 40:
        ca, cs = _le(b, dd + 32, 4), _le(b, dd + 36, 4)
        if ca and cs:
            end = max(end, ca + cs)
    if end > 4 * G or end < 512:
        return None
    ext = "dll" if carac & 0x2000 else "efi" if 10 <= sub <= 13 else "sys" if sub == 1 else "exe"
    suite = c.src.read(off + end, 512)
    note = ""
    if suite.strip(b"\0") and not _connu(suite):
        fe = fin_estimee(c.src, off + end, 1 * G)
        if fe > off + end:
            end, note = fe - off, "données ajoutées après le programme (installateur ?)"
    return end, "complet", note, ext


def _connu(b):
    from .octets import looks_like_header
    return looks_like_header(b[:16])


def elf(c, off, h, f):
    cl, en = h[4], h[5]
    if cl not in (1, 2) or en not in (1, 2) or h[6] != 1:
        return None
    E = "<" if en == 1 else ">"
    if cl == 1:
        typ, phoff, shoff = struct.unpack_from(E + "H", h, 16)[0], struct.unpack_from(E + "I", h, 28)[0], struct.unpack_from(E + "I", h, 32)[0]
        phes, phn, shes, shn = struct.unpack_from(E + "HHHH", h, 42)
    else:
        typ = struct.unpack_from(E + "H", h, 16)[0]
        phoff, shoff = struct.unpack_from(E + "QQ", h, 32)
        phes, phn, shes, shn = struct.unpack_from(E + "HHHH", h, 54)
    if typ not in (1, 2, 3, 4) or (phn and phes not in (32, 56)) or (shn and shes not in (40, 64)):
        return None
    end = max(phoff + phn * phes, shoff + shn * shes, 64)
    s = c.src
    if shn and shn < 4096:
        t = s.read(off + shoff, shn * shes)
        for i in range(len(t) // shes):
            e = t[i * shes:(i + 1) * shes]
            if cl == 1:
                st, o, n = struct.unpack_from(E + "I", e, 4)[0], struct.unpack_from(E + "I", e, 16)[0], struct.unpack_from(E + "I", e, 20)[0]
            else:
                st, o, n = struct.unpack_from(E + "I", e, 4)[0], struct.unpack_from(E + "Q", e, 24)[0], struct.unpack_from(E + "Q", e, 32)[0]
            if st != 8:
                end = max(end, o + n)
    if phn and phn < 4096:
        t = s.read(off + phoff, phn * phes)
        for i in range(len(t) // phes):
            e = t[i * phes:(i + 1) * phes]
            if cl == 1:
                o, n = struct.unpack_from(E + "I", e, 4)[0], struct.unpack_from(E + "I", e, 16)[0]
            else:
                o, n = struct.unpack_from(E + "Q", e, 8)[0], struct.unpack_from(E + "Q", e, 32)[0]
            end = max(end, o + n)
    if end > 4 * G:
        return None
    return end, "complet", "", {1: "o", 2: "elf", 3: "so", 4: "core"}[typ]


def macho(c, off, h, f):
    E = "<" if h[0] in (0xCE, 0xCF) else ">"
    b64 = h[0] == 0xCF or h[3] == 0xCF
    cpu, ftype, ncmds, size = struct.unpack_from(E + "iIII", h, 4)
    if not 0 < ncmds < 1024 or size > 1 * M or ftype not in range(1, 13):
        return None
    p, end = 32 if b64 else 28, 0
    t = c.src.read(off, p + size)
    for _ in range(ncmds):
        if p + 8 > len(t):
            break
        cmd, n = struct.unpack_from(E + "II", t, p)
        if n < 8:
            return None
        if cmd == 0x19:
            fo, fs = struct.unpack_from(E + "QQ", t, p + 40)
            end = max(end, fo + fs)
        elif cmd == 1:
            fo, fs = struct.unpack_from(E + "II", t, p + 32)
            end = max(end, fo + fs)
        elif cmd in (0x1D, 0x26, 0x29, 0x2B, 0x33, 0x34):
            do, ds = struct.unpack_from(E + "II", t, p + 8)
            end = max(end, do + ds)
        elif cmd == 2:
            so, ns, stro, strs = struct.unpack_from(E + "IIII", t, p + 8)
            end = max(end, stro + strs)
        p += n
    if not end or end > 4 * G:
        return None
    return end, "complet", "", "dylib" if ftype == 6 else "macho"


def _classe(b):
    n = _be(b, 8, 2)
    p, i = 10, 1
    while i < n:
        t = b[p]
        if t == 1:
            p += 3 + _be(b, p + 1, 2)
        elif t in (3, 4, 9, 10, 11, 12, 17, 18):
            p += 5
        elif t in (5, 6):
            p += 9
            i += 1
        elif t in (7, 8, 16, 19, 20):
            p += 3
        elif t == 15:
            p += 4
        else:
            return None
        i += 1
    p += 6
    p += 2 + 2 * _be(b, p, 2)
    for _ in range(2):
        k = _be(b, p, 2)
        p += 2
        for _ in range(k):
            na = _be(b, p + 6, 2)
            p += 8
            for _ in range(na):
                p += 6 + _be(b, p + 2, 4)
    na = _be(b, p, 2)
    p += 2
    for _ in range(na):
        p += 6 + _be(b, p + 2, 4)
    return p


def cafebabe(c, off, h, f):
    n = _be(h, 4, 4)
    if 0 < n < 30:                      # binaire universel Mach-O
        end = 8 + 20 * n
        for i in range(n):
            o, sz, al = _be(h, 8 + 20 * i + 8, 4), _be(h, 8 + 20 * i + 12, 4), _be(h, 8 + 20 * i + 16, 4)
            if al > 16 or o < 8 + 20 * n:
                return None
            end = max(end, o + sz)
        return end, "complet", "binaire universel macOS", "macho"
    if not 45 <= _be(h, 6, 2) <= 70:
        return None
    b = c.src.read(off, 4 * M)
    try:
        p = _classe(b)
    except (IndexError, struct.error):
        p = None
    if not p or p > len(b):
        return None
    return p, "complet", "", "class"


def dex(c, off, h, f):
    n = _le(h, 32, 4)
    if _le(h, 36, 4) != 0x70 or _le(h, 40, 4) != 0x12345678 or n < 0x70:
        return None
    return n, "complet", ""


def _leb(b, p):
    v, sh = 0, 0
    while p < len(b):
        x = b[p]
        v |= (x & 0x7F) << sh
        p += 1
        if not x & 0x80:
            return v, p
        sh += 7
        if sh > 35:
            break
    return None, p


def wasm(c, off, h, f):
    s, p, k = c.src, off + 8, 0
    while p < off + 1 * G:
        b = s.read(p, 8)
        if len(b) < 2 or b[0] > 13:
            break
        n, q = _leb(b, 1)
        if n is None or p + q + n > s.size:
            break
        p += q + n
        k += 1
    return (p - off, "complet", "") if k else None


def crx(c, off, h, f):
    v = _le(h, 4, 4)
    if v == 2:
        z = 16 + _le(h, 8, 4) + _le(h, 12, 4)
    elif v == 3:
        z = 12 + _le(h, 8, 4)
    else:
        return None
    if z > 1 * M:
        return None
    r = c.zip(off + z)
    if not r:
        return None
    return z + r.size, r.status if r.status != "reconstruit" else "partiel", r.note


def lnk(c, off, h, f):
    fl = _le(h, 20, 4)
    s, p = c.src, off + 76
    b = s.read(p, 64 * K)
    q = 0
    try:
        if fl & 1:
            q += 2 + _le(b, q, 2)
        if fl & 2:
            q += _le(b, q, 4)
        for bit in (4, 8, 16, 32, 64):
            if fl & bit:
                q += 2 + _le(b, q, 2) * (2 if fl & 128 else 1)
        while q + 4 <= len(b):
            n = _le(b, q, 4)
            if n < 4:
                q += 4
                return 76 + q, "complet", ""
            q += n
    except IndexError:
        pass
    return None


def prefetch(c, off, h, f):
    if h[:4] == b"MAM\x04":
        return estime(c, off, h, f, 4 * M)
    n = _le(h, 12, 4)
    return (n, "complet", "") if _le(h, 0, 4) in (17, 23, 26, 30, 31) and 84 < n < 64 * M else None


def evtx(c, off, h, f):
    if _le(h, 40, 2) != 4096 or _le(h, 32, 4) != 0x80:
        return None
    n = _le(h, 42, 2)
    return 4096 + n * 65536, "complet", ""


def regf(c, off, h, f):
    if _le(h, 20, 4) != 1 or _le(h, 28, 4) != 0 or _le(h, 36, 4) != 32:
        return None
    n = _le(h, 40, 4)
    return (4096 + n, "complet", "ruche du registre Windows") if n % 4096 == 0 and n else None


def minidump(c, off, h, f):
    n, rva = _le(h, 8, 4), _le(h, 12, 4)
    if not 0 < n < 1024 or rva < 32:
        return None
    t = c.src.read(off + rva, 12 * n)
    end = rva + 12 * n
    for i in range(len(t) // 12):
        sz, at = _le(t, 12 * i + 4, 4), _le(t, 12 * i + 8, 4)
        end = max(end, at + sz)
    return end, "complet", ""


# ═════════════════════════════════════════════════════════════════════════════
#  Bases de données, coffres, messageries
# ═════════════════════════════════════════════════════════════════════════════
def jet(c, off, h, f):
    ps = 2048 if h[0x14] == 0 else 4096
    n = pages(c, off, ps, lambda pg: pg[0] in (1, 2, 3, 4, 5) and pg[1] in (0, 1))
    return max(n, ps), "complet", ""


_DBF_TYPES = set(b"CNLDMFBGPYTIV@O+0WQ")


def dbf(c, off, h, f):
    mm, dd = h[2], h[3]
    nrec, hl, rl = _le(h, 4, 4), _le(h, 8, 2), _le(h, 10, 2)
    if not (1 <= mm <= 12 and 1 <= dd <= 31) or rl < 2 or hl < 65 or any(h[12:14]):
        return None
    vfp = h[0] in (0x30, 0x31, 0x32)
    nf = (hl - 33 - (263 if vfp else 0)) // 32
    if nf < 1 or nf > 255 or len(h) < 32 + 32 * nf + 1 or h[32 + 32 * nf] != 0x0D:
        return None
    tot = 1
    for i in range(nf):
        d = h[32 + 32 * i:64 + 32 * i]
        nom = d[:11].split(b"\0")[0]
        if not nom or not all(48 <= x < 123 for x in nom) or d[11] not in _DBF_TYPES:
            return None
        tot += d[16]
    if tot != rl:
        return None
    n = hl + nrec * rl
    if c.src.read(off + n, 1) == b"\x1a":
        n += 1
    return n, "complet", ""


def berkeley(c, off, h, f):
    ps, last = _le(h, 20, 4), _le(h, 32, 4)
    if ps not in (512, 1024, 2048, 4096, 8192, 16384, 32768, 65536) or not 7 <= _le(h, 16, 4) <= 10:
        return None
    return (last + 1) * ps, "complet", ""


def ese(c, off, h, f):
    ps = _le(h, 236, 4) or 4096
    if ps not in (2048, 4096, 8192, 16384, 32768):
        return None
    n = pages(c, off, ps, lambda pg: bool(pg.strip(b"\0")))
    return max(n, 2 * ps), "complet", ESTIMEE


def psafe(c, off, h, f):
    r = fin(c, off, h, f, b"PWS3-EOFPWS3-EOF", 256 * M, apres=32)
    return r


# ═════════════════════════════════════════════════════════════════════════════
#  Polices
# ═════════════════════════════════════════════════════════════════════════════
def _sfnt(b, base=0):
    n = _be(b, base + 4, 2)
    if not 4 <= n <= 64 or len(b) < base + 12 + 16 * n:
        return None
    end = 0
    for i in range(n):
        e = b[base + 12 + 16 * i:base + 28 + 16 * i]
        if not _ascii4(e[:4]):
            return None
        end = max(end, _be(e, 8, 4) + _be(e, 12, 4))
    return (end + 3) & ~3


def sfnt(c, off, h, f):
    end = _sfnt(h)
    if not end or end > 256 * M:
        return None
    return end, "complet", "", "otf" if h[:4] == b"OTTO" else "ttf"


def ttc(c, off, h, f):
    n = _be(h, 8, 4)
    if not 1 <= n <= 256 or _be(h, 4, 2) not in (1, 2):
        return None
    end = 12 + 4 * n
    for i in range(n):
        o = _be(h, 12 + 4 * i, 4)
        b = c.src.read(off + o, 12 + 16 * 64)
        e = _sfnt(b)
        if not e:
            return None
        end = max(end, e)
    return end, "complet", ""


def eot(c, off, h, f):
    n, data, ver = _le(h, 0, 4), _le(h, 4, 4), _le(h, 8, 4)
    if ver not in (0x00010000, 0x00020001, 0x00020002) or not 82 < n <= 64 * M or data >= n:
        return None
    return n, "complet", ""


def pfb(c, off, h, f):
    if not (h[6:20].startswith(b"%!PS-AdobeFont") or h[6:17].startswith(b"%!FontType1")):
        return None
    s, p = c.src, off
    while p < off + 64 * M:
        b = s.read(p, 6)
        if len(b) < 2 or b[0] != 0x80:
            break
        if b[1] == 3:
            return p + 2 - off, "complet", ""
        p += 6 + _le(b, 2, 4)
    return (p - off, "partiel", "") if p > off else None


def pcf(c, off, h, f):
    n = _le(h, 4, 4)
    if not 1 <= n <= 16:
        return None
    end = 8 + 16 * n
    for i in range(n):
        end = max(end, _le(h, 8 + 16 * i + 8, 4) + _le(h, 8 + 16 * i + 12, 4))
    return end, "complet", ""


# ═════════════════════════════════════════════════════════════════════════════
#  CAO et 3D
# ═════════════════════════════════════════════════════════════════════════════
def stl(c, off, h, f):
    if b"facet" in h[:512]:
        return texte(c, off, h, f, b"endsolid", 1 * G, dernier=True)
    n = _le(h, 80, 4)
    if not 1 <= n <= 20 * M:
        return None
    end = 84 + 50 * n
    return end, "complet", ""


def blend(c, off, h, f):
    if h[7:9] == b"17":                 # en-tête Blender 5 : blocs de 32 octets
        hs, bh, ptr = 17, 32, 8
    else:
        hs, ptr = 12, 8 if h[7:8] == b"-" else 4
        bh = 16 + ptr
    gros = h[hs - 4:hs - 3] == b"V"
    s, p, k = c.src, off + hs, 0
    while p < off + 8 * G:
        b = s.read(p, bh)
        if len(b) < bh or not all(x == 0 or 0x20 <= x < 0x7F for x in b[:4]):
            break
        if bh == 32:
            n = int.from_bytes(b[16:24], "big" if gros else "little")
        else:
            n = int.from_bytes(b[4:8], "big" if gros else "little")
        if b[:4] == b"ENDB":
            return p + bh - off, "complet", ""
        if n > 4 * G:
            break
        p += bh + n
        k += 1
    if not k:
        return None
    return p - off, "partiel", "bloc ENDB manquant"


def max3ds(c, off, h, f):
    n = _le(h, 2, 4)
    if _le(h, 6, 2) not in (0x0002, 0x3D3D) or n < 32:
        return None
    return n, "complet", ""


def fbx(c, off, h, f):
    ver = _le(h, 23, 4)
    if not 6000 <= ver <= 8000:
        return None
    w = 8 if ver >= 7500 else 4
    s, p = c.src, off + 27
    while p < off + 4 * G:
        b = s.read(p, 3 * w + 1)
        if len(b) < 3 * w + 1:
            break
        e = int.from_bytes(b[:w], "little")
        if e == 0:
            p += 3 * w + 1
            pied = s.read(p, 512)
            i = pied.find(b"\xf8\x5a\x8c\x6a\xde\xf5\xd9\x7e\xec\xe9\x0c\xe3\x75\x8f\x29\x0b")
            return p + (i + 16 if i >= 0 else 0) - off, "complet", ""
        if e <= p - off:
            break
        p = off + e
    return (p - off, "partiel", "") if p > off + 27 else None


def mayab(c, off, h, f):
    if h[:4] == b"FOR4":
        n, t = _be(h, 4, 4) + 8, h[8:12]
    else:
        n, t = _be(h, 8, 8) + 16, h[16:20]
    if not t.startswith(b"Maya") and not t.startswith(b"CIMG"):
        return None
    return n, "complet", ""


def shp(c, off, h, f):
    n = _be(h, 24, 4) * 2
    if _le(h, 28, 4) != 1000 or n < 100:
        return None
    rec = c.src.read(off + 100, 8)
    ext = "shp" if len(rec) == 8 and _be(rec, 0, 4) == 1 and n > 108 else "shx"
    return n, "complet", "", ext


# ═════════════════════════════════════════════════════════════════════════════
#  Jeux, consoles et rétro
# ═════════════════════════════════════════════════════════════════════════════
def unityfs(c, off, h, f):
    p = 8 + 4
    for _ in range(2):
        j = h.find(b"\0", p)
        if j < 0 or j - p > 64:
            return None
        p = j + 1
    n = _be(h, p, 8)
    return (n, "complet", "") if p < n <= 64 * G else None


def rpa(c, off, h, f):
    try:
        idx = int(h[8:24], 16)
    except ValueError:
        return None
    d, p = zlib.decompressobj(), off + idx
    while p < off + idx + 256 * M:
        blk = c.src.read(p, 256 * K)
        if not blk:
            break
        try:
            for _ in blocs(d, blk, c.stop):
                pass
        except ArretDecompression:
            return None
        except zlib.error:
            return None
        if d.eof:
            return p + len(blk) - len(d.unused_data) - off, "complet", ""
        p += len(blk)
    return idx, "partiel", "index manquant"


def vpk(c, off, h, f):
    v, tree = _le(h, 4, 4), _le(h, 8, 4)
    if v == 1:
        return 12 + tree, "complet", ""
    if v == 2:
        return 28 + tree + _le(h, 12, 4) + _le(h, 16, 4) + _le(h, 20, 4) + _le(h, 24, 4), "complet", ""
    return None


def vbsp(c, off, h, f):
    if not 17 <= _le(h, 4, 4) <= 29:
        return None
    end = 8 + 64 * 16 + 4
    for i in range(64):
        o, n = _le(h, 8 + 16 * i, 4), _le(h, 12 + 16 * i, 4)
        if n:
            end = max(end, o + n)
    return end, "complet", ""


def quake_pak(c, off, h, f):
    do, dl = _le(h, 4, 4), _le(h, 8, 4)
    if dl % 64 or not dl or do < 12:
        return None
    t = c.src.read(off + do, dl)
    end = do + dl
    for i in range(len(t) // 64):
        end = max(end, _le(t, 64 * i + 56, 4) + _le(t, 64 * i + 60, 4))
    return end, "complet", ""


def wad(c, off, h, f):
    n, do = _le(h, 4, 4), _le(h, 8, 4)
    if not 0 < n < 65536 or do < 12:
        return None
    t = c.src.read(off + do, 16 * n)
    end = do + 16 * n
    for i in range(len(t) // 16):
        end = max(end, _le(t, 16 * i, 4) + _le(t, 16 * i + 4, 4))
    return end, "complet", ""


def nes(c, off, h, f):
    prg, chr_ = h[4], h[5]
    if (h[7] & 0x0C) == 8:
        prg |= (h[9] & 15) << 8
        chr_ |= (h[9] >> 4) << 8
    if not prg or any(h[11:16]) and (h[7] & 0x0C) != 8:
        return None
    return 16 + (512 if h[6] & 4 else 0) + prg * 16384 + chr_ * 8192, "complet", ""


def gameboy(c, off, h, f):
    b = c.src.read(off, 0x150)
    if len(b) < 0x150 or b[0x148] > 8:
        return None
    x = 0
    for i in range(0x134, 0x14D):
        x = (x - b[i] - 1) & 0xFF
    if x != b[0x14D]:
        return None
    return 32768 << b[0x148], "complet", "", "gbc" if b[0x143] & 0x80 else "gb"


def gba(c, off, h, f):
    if h[0xB2] != 0x96 or len(h) < 0xC0:
        return None
    x = 0
    for i in range(0xA0, 0xBD):
        x = (x - h[i]) & 0xFF
    if (x - 0x19) & 0xFF != h[0xBD]:
        return None
    return estime(c, off, h, f, 32 * M)


def nds(c, off, h, f):
    n = _le(h, 0x80, 4)
    if _le(h, 0x15C, 2) != 0xCF56 or not 0x200 <= n <= 512 * M:
        return None
    return n + (0x88 if c.src.read(off + n, 2) == b"ac" else 0), "complet", ""


def n64(c, off, h, f):
    b = h[:64]
    if h[:2] == b"\x37\x80":                 # .v64 : octets échangés deux à deux
        b = bytes(b[i ^ 1] for i in range(64))
    elif h[:2] == b"\x40\x12":               # .n64 : mots de 32 bits inversés
        b = bytes(b[i ^ 3] for i in range(64))
    nom = b[0x20:0x34]
    if len(nom) < 20 or not nom.strip(b"\0 ") or not all(x == 0 or 0x20 <= x < 0x7F for x in nom):
        return None
    r = estime(c, off, h, f, 64 * M)
    ext = {b"\x80\x37": "z64", b"\x37\x80": "v64", b"\x40\x12": "n64"}[h[:2]]
    return r and (r[0], r[1], r[2], ext)


def wbfs(c, off, h, f):
    n, s = _be(h, 4, 4), h[8]
    if not 9 <= s <= 12 or not n:
        return None
    return n << s, "complet", ""


def wux(c, off, h, f):
    ss, size = _le(h, 8, 4), _le(h, 16, 8)
    if ss not in (0x8000, 0x10000) or not 0 < size <= 32 * G:
        return None
    n = -(-size // ss)
    t = c.src.read(off + 32, 4 * n)
    if len(t) < 4 * n:
        return None
    mx = max(struct.unpack_from("<%dI" % n, t))
    debut = (32 + 4 * n + ss - 1) // ss * ss
    return debut + (mx + 1) * ss, "complet", ""


def mcr(c, off, h, f):
    if any(h[2:127]):
        return None
    x = 0
    for v in h[:127]:
        x ^= v
    return (131072, "complet", "") if x == h[127] else None


def d64(c, off, h, f):
    b = c.src.read(off + 0x16500, 0xAB)
    if len(b) < 0xAB or b[0xA5:0xA7] != b"2A" or b[0xA0:0xA2] != b"\xa0\xa0":
        return None
    return 174848, "complet", ""


def c64_crt(c, off, h, f):
    s, p, k = c.src, off + _be(h, 16, 4), 0
    if p - off not in (0x40, 0x20):
        return None
    while p < off + 16 * M:
        b = s.read(p, 8)
        if b[:4] != b"CHIP":
            break
        n = _be(b, 4, 4)
        if n < 16:
            break
        p += n
        k += 1
    return (p - off, "complet", "") if k else None


def sega(c, off, h, f):
    b = c.src.read(off, 0x200)
    if len(b) < 0x200 or b[0x100:0x110].rstrip() not in (b"SEGA MEGA DRIVE", b"SEGA GENESIS"):
        return None
    n = _be(b, 0x1A4, 4) + 1
    return (n, "complet", "") if 0x200 < n <= 16 * M else None


def gvas(c, off, h, f):
    if not 1 <= _le(h, 4, 4) <= 3:
        return None
    return estime(c, off, h, f, 256 * M)


def stfs(c, off, h, f):
    if _be(h, 0x344, 4) not in (1, 2, 3, 0xB0000, 0xD0000, 0x80000, 0x7000, 0x4000, 0x30000, 0x40000):
        return None
    return estime(c, off, h, f, 8 * G)


def amiga_adf(c, off, h, f):
    return (901120, "complet", "") if h[3] <= 7 and _be(h, 8, 4) == 880 else None


def tap_c64(c, off, h, f):
    if h[12] > 2:
        return None
    return 20 + _le(h, 16, 4), "complet", ""


def gc_wii(c, off, h, f):
    if h[0x1C:0x20] == b"\xc2\x33\x9f\x3d":
        return 1459978240, "complet", "disque GameCube", "gcm"
    return 4699979776, "complet", "disque Wii (simple couche)", "iso"


# ═════════════════════════════════════════════════════════════════════════════
#  Textes
# ═════════════════════════════════════════════════════════════════════════════
_XML = ((b"<svg", "svg", b"</svg>"), (b"<kml", "kml", b"</kml>"), (b"<gpx", "gpx", b"</gpx>"),
        (b"<FictionBook", "fb2", b"</FictionBook>"), (b"<COLLADA", "dae", b"</COLLADA>"),
        (b"<rss", "rss", b"</rss>"), (b"<map version", "mm", b"</map>"), (b"<en-export", "enex", b"</en-export>"),
        (b"<x:xmpmeta", "xmp", b"</x:xmpmeta>"), (b"<SCRIBUSUTF8NEW", "sla", b"</SCRIBUSUTF8NEW>"),
        (b"opendocument.text\"", "fodt", b"</office:document>"),
        (b"opendocument.spreadsheet\"", "fods", b"</office:document>"),
        (b"opendocument.presentation\"", "fodp", b"</office:document>"),
        (b"opendocument.graphics\"", "fodg", b"</office:document>"),
        (b"<nzb", "nzb", b"</nzb>"), (b"<opml", "opml", b"</opml>"), (b"<smil", "smil", b"</smil>"),
        (b"<Envelope", "ovf", b"</Envelope>"), (b"<playlist", "xspf", b"</playlist>"),
        (b"<plist", None, None))


def xml(c, off, h, f):
    tete = h[:4096]
    for motif, ext, fin_ in _XML:
        if motif in tete:
            if ext is None:
                return None                 # liste de propriétés : famille « ibackup »
            return texte(c, off, h, f, fin_, 256 * M, ext=ext)
    m = re.search(rb"<([A-Za-z_][\w:.-]*)[\s>]", tete[tete.find(b"?>") + 2:] if b"?>" in tete else tete)
    if not m or m.group(1).startswith(b"!"):
        return texte(c, off, h, f, None, 64 * M, ext="xml")
    return texte(c, off, h, f, b"</" + m.group(1) + b">", 256 * M, dernier=True, ext="xml")


def html(c, off, h, f):
    return texte(c, off, h, f, b"</html>", 64 * M, casse=True, dernier=True)


def svg_seul(c, off, h, f):
    return texte(c, off, h, f, b"</svg>", 256 * M)


def utf16_reg(c, off, h, f):
    s, p = c.src, off
    while p < off + 64 * M:
        b = s.read(p, 64 * K)
        if not b:
            break
        for i in range(0, len(b) - 1, 2):
            if b[i] == 0 and b[i + 1] == 0:
                return p + i - off, "complet", ""
        p += len(b) - (len(b) & 1)
    return p - off, "complet", ""


def srt(c, off, h, f):
    if not re.match(rb"1\r?\n\d\d:\d\d:\d\d[,.]\d\d\d --> \d\d:\d\d:\d\d[,.]\d\d\d", h[:64]):
        return None
    return texte(c, off, h, f)


def ass(c, off, h, f):
    ext = "ass" if b"v4.00+" in h[:1024] else "ssa"
    return texte(c, off, h, f, ext=ext)


def pem(c, off, h, f):
    m = re.match(rb"-----BEGIN ([A-Z0-9 ]+)-----", h)
    if not m:
        return None
    return texte(c, off, h, f, b"-----END " + m.group(1) + b"-----", 1 * M, dernier=True,
                 ext="csr" if b"REQUEST" in m.group(1) else "asc" if b"PGP" in m.group(1) else "pem")


def bencode(c, off, h, f):
    s = c.src
    b = s.read(off, 64 * M)
    pile, p = 0, 0
    try:
        while p < len(b):
            x = b[p]
            if x in (0x64, 0x6C):            # d, l
                pile += 1
                p += 1
            elif x == 0x69:                  # i…e
                p = b.index(b"e", p) + 1
            elif 0x30 <= x <= 0x39:
                j = b.index(b":", p)
                p = j + 1 + int(b[p:j])
            elif x == 0x65:
                pile -= 1
                p += 1
                if pile == 0:
                    return p, "complet", ""
            else:
                return None
    except ValueError:
        return None
    return None


def obj_blender(c, off, h, f):
    ext = "mtl" if b"\nnewmtl " in h or b"MTL" in h[:64] else "obj"
    return texte(c, off, h, f, ext=ext)


def ply(c, off, h, f):
    if b"format ascii" in h[:64]:
        return texte(c, off, h, f)
    return estime(c, off, h, f)


# ═════════════════════════════════════════════════════════════════════════════
#  Table des formats
# ═════════════════════════════════════════════════════════════════════════════
class Fmt(object):
    __slots__ = ("fam", "ext", "cat", "magic", "at", "fn", "args", "fort")

    def __init__(self, fam, ext, cat, magic, fn, args, at, fort):
        self.fam, self.ext, self.cat, self.magic, self.at = fam, ext, cat, magic, at
        self.fn, self.args, self.fort = fn, args, fort


FORMATS = []
AUTRES_EXT = {}          # extensions possibles en plus de la principale (ext -> catégorie)


def F(fam, ext, cat, magics, fn=estime, *args, **kw):
    if isinstance(magics, bytes):
        magics = [magics]
    at = kw.get("at", 0)
    for m in magics:
        FORMATS.append(Fmt(fam, ext, cat, m, fn, args, at, kw.get("fort", len(m) >= 8 and fn is not texte)))
    for e in kw.get("aussi", ()):
        AUTRES_EXT[e] = kw.get("cat_aussi", cat)


# ── images ────────────────────────────────────────────────────────────────
F("imagex", "jp2", IMG, b"\x00\x00\x00\x0cjP  \r\n\x87\n", boites, (b"jp2c", b"mdat"), aussi=("jpx", "jpm", "mj2"))
F("imagex", "jxl", IMG, b"\x00\x00\x00\x0cJXL \r\n\x87\n", boites, (b"jxlc", b"jxlp"))
F("imagex", "j2k", IMG, b"\xff\x4f\xff\x51\x00", fin, b"\xff\xd9", 1 * G)
F("imagex", "ico", IMG, b"\x00\x00\x01\x00", ico)
F("imagex", "cur", IMG, b"\x00\x00\x02\x00", ico)
F("imagex", "icns", IMG, b"icns", icns)
F("imagex", "dds", IMG, b"DDS |\x00\x00\x00", dds)
F("imagex", "exr", IMG, b"\x76\x2f\x31\x01\x02", estime, 1 * G)
F("imagex", "hdr", IMG, [b"#?RADIANCE\n", b"#?RGBE\n"], estime, 1 * G)
F("imagex", "ppm", IMG, [b"P1\n", b"P2\n", b"P3\n", b"P4\n", b"P5\n", b"P6\n", b"P7\n", b"P6 ", b"P5 ", b"P4 "], pnm,
  aussi=("pbm", "pgm", "pam"))
F("imagex", "pfm", IMG, [b"PF\n", b"Pf\n"], pnm_pfm)
F("imagex", "sgi", IMG, [b"\x01\xda\x00\x01", b"\x01\xda\x01\x01", b"\x01\xda\x00\x02", b"\x01\xda\x01\x02"], sgi)
F("imagex", "ras", IMG, b"\x59\xa6\x6a\x95", ras)
F("imagex", "pcx", IMG, [b"\x0a\x05\x01", b"\x0a\x03\x01"], pcx)
F("imagex", "tga", IMG, [b"\x00\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00", b"\x00\x00\x0a\x00\x00\x00\x00\x00\x00\x00\x00\x00",
                         b"\x00\x00\x03\x00\x00\x00\x00\x00\x00\x00\x00\x00"], tga, fort=False)
F("imagex", "dcm", IMG, b"DICM", si, lambda h: h[132:134] == b"\x02\x00", 1 * G, at=128)
F("imagex", "fits", IMG, b"SIMPLE  =                    T", fits)
F("imagex", "jxr", IMG, b"II\xbc\x01", jxr)
F("imagex", "mng", IMG, b"\x8aMNG\r\n\x1a\n", png_like, b"MEND")
F("imagex", "jng", IMG, b"\x8bJNG\r\n\x1a\n", png_like, b"IEND")
F("imagex", "bpg", IMG, b"BPG\xfb", si, lambda h: h[4] >> 5 <= 5 and h[4] & 15 <= 6)
F("imagex", "qoi", IMG, b"qoif", qoi)
F("imagex", "ktx", IMG, b"\xabKTX 11\xbb\r\n\x1a\n", estime, 1 * G)
F("imagex", "ktx2", IMG, b"\xabKTX 20\xbb\r\n\x1a\n", estime, 1 * G)
F("imagex", "vtf", IMG, b"VTF\x00\x07\x00\x00\x00", estime)
F("imagex", "blp", IMG, b"BLP2\x01", si, lambda h: h[5:8] == b"\0\0\0" and h[8] in (1, 2, 3) and _le(h, 12, 4) and _le(h, 16, 4))
F("imagex", "blp", IMG, b"BLP1", si, lambda h: _le(h, 4, 4) in (0, 1) and 0 < _le(h, 12, 4) <= 4096)
F("imagex", "jb2", IMG, b"\x97JB2\r\n\x1a\n", estime)
F("imagex", "miff", IMG, b"id=ImageMagick", estime, 1 * G)
F("imagex", "dpx", IMG, [b"SDPX", b"XPDS"], dpx)
F("imagex", "cin", IMG, b"\x80\x2a\x5f\xd7", cineon)
F("imagex", "xpm", IMG, b"/* XPM */", texte, b"};")
F("imagex", "pcd", IMG, b"PCD_IPI", estime, at=2048)
F("imagex", "dcx", IMG, b"\xb1\x68\xde\x3a", si, lambda h: _le(h, 4, 4) == 4100)
F("imagex", "pic", IMG, b"\x53\x80\xf6\x34", si, lambda h: h[88:92] == b"PICT")
F("imagex", "flif", IMG, [b"FLIF1", b"FLIF3", b"FLIFA", b"FLIFC"], estime)
F("graphisme", "xcf", IMG, b"gimp xcf ", estime, 1 * G)
F("graphisme", "psp", IMG, b"Paint Shop Pro Image File\n\x1a\x00\x00\x00\x00\x00", estime, 1 * G)
F("graphisme", "pdn", IMG, b"PDN3", si, lambda h: b"<pdnImage" in h[:64], 1 * G)
F("graphisme", "clip", IMG, b"CSFCHUNK", clip)
F("graphisme", "eps", IMG, b"\xc5\xd0\xd3\xc6", eps_bin)
F("graphisme", "ps", DOC, b"%!PS-Adobe-", ps, aussi=("ai",), cat_aussi=IMG)
F("graphisme", "emf", IMG, b" EMF", emf, at=40)
F("graphisme", "wmf", IMG, b"\xd7\xcd\xc6\x9a\x00\x00", wmf)
F("graphisme", "xar", IMG, b"XARA\xa3\xa3\x0d\x0a", estime)
F("graphisme", "cpt", IMG, [b"CPT7FILE", b"CPT8FILE", b"CPT9FILE"], estime, 1 * G)
F("graphisme", "svg", IMG, [b"<svg ", b"<svg\n", b"<svg\r\n"], svg_seul)
F("audiox", "sid", AUD, [b"PSID\x00\x01", b"PSID\x00\x02", b"PSID\x00\x03", b"PSID\x00\x04", b"RSID\x00\x02",
                         b"RSID\x00\x03", b"RSID\x00\x04"], estime, 64 * K)
F("rawx", "crw", RAW, b"II\x1a\x00\x00\x00HEAPCCDR", estime, 256 * M)
F("rawx", "ari", RAW, b"ARRI\x12\x34\x56\x78", estime, 256 * M)
F("rawx", "r3d", VID, [b"RED1", b"RED2"], r3d, at=4)
F("rawx", "cine", RAW, b"CI\x2c\x00\x00\x00", estime, 4 * G)
F("rawx", "rwz", RAW, b"rawzor", estime, 256 * M)
F("rawx", "iiq", RAW, b"IIII\x01\x00\x00\x00", estime, 512 * M)

# ── vidéos ────────────────────────────────────────────────────────────────
F("videox", "rm", VID, b".RMF\x00\x00\x00", realmedia)
F("videox", "swf", VID, [b"FWS", b"CWS", b"ZWS"], swf)
F("videox", "mxf", VID, b"\x06\x0e\x2b\x34\x02\x05\x01\x01\x0d\x01\x02\x01\x01", mxf)
F("videox", "ivf", VID, b"DKIF\x00\x00", ivf)
F("videox", "y4m", VID, b"YUV4MPEG2 ", y4m)
F("videox", "bik", VID, [b"BIKb", b"BIKd", b"BIKf", b"BIKg", b"BIKh", b"BIKi", b"BIKk"], bink)
F("videox", "bk2", VID, [b"KB2a", b"KB2d", b"KB2f", b"KB2g", b"KB2h", b"KB2i", b"KB2j"], bink)
F("videox", "smk", VID, [b"SMK2", b"SMK4"], si, lambda h: 0 < _le(h, 4, 4) <= 4096 and 0 < _le(h, 8, 4) <= 4096
  and 0 < _le(h, 12, 4) < 1000000, 1 * G)
F("videox", "dav", VID, b"DHAV", dhav)
F("videox", "wtv", VID, b"\xb7\xd8\x00\x20\x37\x49\xda\x11\xa6\x4e\x00\x07\xe9\x5e\xad\x8d", estime, 64 * G)
F("videox", "nsv", VID, b"NSVf", nsv)
F("videox", "fli", VID, [b"\x11\xaf", b"\x12\xaf"], fli, at=4, aussi=("flc",))
F("videox", "ifo", VID, [b"DVDVIDEO-VTS", b"DVDVIDEO-VMG"], ifo)
F("videox", "mpls", VID, [b"MPLS0100", b"MPLS0200", b"MPLS0300"], estime, 1 * M)
F("videox", "clpi", VID, [b"HDMV0100", b"HDMV0200", b"HDMV0300"], estime, 1 * M)
F("videox", "m2v", VID, b"\x00\x00\x01\xb3", m2v)
F("videox", "nut", VID, b"nut/multimedia container\x00", estime, 64 * G)

# ── audio ─────────────────────────────────────────────────────────────────
F("audiox", "ape", AUD, b"MAC ", ape)
F("audiox", "wv", AUD, b"wvpk", wavpack)
F("audiox", "tta", AUD, b"TTA1", si, lambda h: _le(h, 4, 2) in (1, 2) and 1 <= _le(h, 6, 2) <= 8 and _le(h, 8, 2) in (8, 16, 24),
  2 * G)
F("audiox", "mpc", AUD, b"MPCKSH", estime, 2 * G)
F("audiox", "mpc", AUD, [b"MP+\x07", b"MP+\x17"], si, lambda h: 0 < _le(h, 4, 4) < 1 << 26, 2 * G)
F("audiox", "ofr", AUD, b"OFR \x0f\x00\x00\x00", estime, 2 * G)
F("audiox", "tak", AUD, b"tBaK", si, lambda h: h[4] & 0x7F in (1, 2, 3, 4, 5, 6, 7), 2 * G)
F("audiox", "shn", AUD, b"ajkg", si, lambda h: h[4] in (1, 2, 3), 2 * G)
F("audiox", "au", AUD, b".snd\x00\x00", snd)
F("audiox", "voc", AUD, b"Creative Voice File\x1a", voc)
F("audiox", "aac", AUD, [b"\xff\xf1", b"\xff\xf9"], adts)
F("audiox", "ac3", AUD, b"\x0b\x77", ac3, aussi=("eac3",))
F("audiox", "dts", AUD, b"\x7f\xfe\x80\x01", dts)
F("audiox", "caf", AUD, b"caff\x00\x01\x00\x00", caf)
F("audiox", "w64", AUD, b"riff\x2e\x91\xcf\x11\xa5\xd6\x28\xdb\x04\xc1\x00\x00", champ, 16, "<Q")
F("audiox", "dsf", AUD, b"DSD \x1c\x00\x00\x00\x00\x00\x00\x00", dsf)
F("audiox", "dff", AUD, b"FRM8", dff)
F("audiox", "flp", AUD, b"FLhd\x06\x00\x00\x00", flp)
F("audiox", "xm", AUD, b"Extended Module: ", estime, 64 * M)
F("audiox", "s3m", AUD, b"SCRM", si, lambda h: h[28] == 0x1A and h[29] == 16, 64 * M, at=44)
F("audiox", "it", AUD, b"IMPM", si, lambda h: all(_le(h, o, 2) <= 256 for o in (0x20, 0x22, 0x24, 0x26)) and _le(h, 0x20, 2),
  64 * M)
F("audiox", "mtm", AUD, b"MTM\x10", si, lambda h: 0 < h[33] <= 32, 16 * M)
F("audiox", "med", AUD, [b"MMD0", b"MMD1", b"MMD2", b"MMD3"], champ, 4, ">I", 0, 1, 52, 64 * M)
F("audiox", "okt", AUD, b"OKTASONG", morceaux, 8, 8)
F("audiox", "mod", AUD, [b"M.K.", b"M!K!", b"FLT4", b"4CHN", b"6CHN", b"8CHN"], mod_amiga, at=1080)
F("audiox", "spc", AUD, b"SNES-SPC700 Sound File Data", spc)
F("audiox", "vgm", AUD, b"Vgm ", vgm)
F("audiox", "gbs", AUD, b"GBS\x01", si, lambda h: 1 <= h[5] <= h[4], 1 * M)
F("audiox", "psf", AUD, b"PSF", psf, aussi=("psf2", "ssf", "usf", "gsf", "snsf", "qsf"))
F("audiox", "fsb", AUD, b"FSB5", fsb5)
F("audiox", "bnk", AUD, b"BKHD", morceaux, 0, 8, False)
F("audiox", "xwb", AUD, b"WBND", si, lambda h: 0 < _le(h, 4, 4) <= 64, 2 * G)
F("audiox", "xwb", AUD, b"DNBW", si, lambda h: 0 < _be(h, 4, 4) <= 64, 2 * G)
F("audiox", "hca", AUD, b"HCA\x00", si, lambda h: _be(h, 4, 2) in (0x101, 0x102, 0x103, 0x200, 0x300), 256 * M)
F("audiox", "brstm", AUD, b"RSTM\xfe\xff", nintendo_flux)
F("audiox", "bcstm", AUD, b"CSTM\xff\xfe", nintendo_flux)
F("audiox", "bfstm", AUD, [b"FSTM\xfe\xff", b"FSTM\xff\xfe"], nintendo_flux)
F("audiox", "bcwav", AUD, b"CWAV\xff\xfe", nintendo_flux)
F("audiox", "bfwav", AUD, [b"FWAV\xfe\xff", b"FWAV\xff\xfe"], nintendo_flux)
F("audiox", "adx", AUD, b"\x80\x00", adx)
F("audiox", "mmf", AUD, b"MMMD", champ, 4, ">I", 8)
F("audiox", "ra", AUD, b".ra\xfd", si, lambda h: _be(h, 4, 2) in (3, 4, 5), 1 * G)
F("audiox", "vqf", AUD, b"TWIN97012000", estime, 1 * G)
F("audiox", "mus", AUD, b"MUS\x1a", mus)

# ── documents ─────────────────────────────────────────────────────────────
F("docsx", "djvu", DOC, b"AT&TFORM", djvu)
F("docsx", "mobi", DOC, [b"BOOKMOBI", b"TEXtREAd"], pdb, at=60, aussi=("pdb",))
F("docsx", "chm", DOC, b"ITSF\x03\x00\x00\x00", chm)
F("docsx", "hlp", DOC, b"\x3f\x5f\x03\x00", hlp)
F("docsx", "one", DOC, b"\xe4\x52\x5c\x7b\x8c\xd8\xa7\x4d\xae\xb1\x53\x78\xd0\x29\x96\xd3", estime, 2 * G)
F("docsx", "onetoc2", DOC, b"\xa1\x2f\xff\x43\xd9\xef\x76\x4c\x9e\xe2\x10\xea\x57\x22\x76\x5f", estime, 64 * M)
F("docsx", "wpd", DOC, b"\xffWPC", wpc, aussi=("wpg",), cat_aussi=IMG)
F("docsx", "lit", DOC, b"ITOLITLS", estime, 256 * M)
F("docsx", "qxd", DOC, [b"\x00\x00MMXPR3", b"\x00\x00IIXPR3"], estime, 1 * G)
F("docsx", "indd", DOC, b"\x06\x06\xed\xf5\xd8\x1d\x46\xe5\xbd\x31\xef\xe7\xfe\x74\xb7\x1d", estime, 2 * G)
F("docsx", "wri", DOC, b"\x31\xbe\x00\x00\x00\xab", estime, 16 * M)
F("docsx", "tex", DOC, b"\\documentclass", texte, b"\\end{document}")

# ── messageries, contacts, agendas ────────────────────────────────────────
F("mailsx", "vcf", MAIL, [b"BEGIN:VCARD\r\n", b"BEGIN:VCARD\n"], texte, b"END:VCARD", 64 * M, True, True)
F("mailsx", "ics", MAIL, [b"BEGIN:VCALENDAR\r\n", b"BEGIN:VCALENDAR\n"], texte, b"END:VCALENDAR", 64 * M, True)
F("mailsx", "dbx", MAIL, [b"\xcf\xad\x12\xfe\xc5\xfd\x74\x6f\x66\xe3\xd1\x11\x9a\x4e\x00\xc0\x4f\xa3\x09\xd4",
                          b"\xcf\xad\x12\xfe\xc6\xfd\x74\x6f\x66\xe3\xd1\x11\x9a\x4e\x00\xc0\x4f\xa3\x09\xd4"], estime, 2 * G)
F("mailsx", "wab", MAIL, b"\x9c\xcb\xcb\x8d\x13\x75\xd2\x11\x91\x58\x00\xc0\x4f\x79\x56\xa4", estime, 256 * M)
F("mailsx", "nk2", MAIL, b"\x0d\xf0\xad\xba\x0a\x00\x00\x00", estime, 16 * M)
F("mailsx", "msf", MAIL, b"// <!-- <mdb:mork:z v=\"1.4\"/> -->", texte, None, 256 * M)
F("mailsx", "nsf", MAIL, b"\x1a\x00\x00\x04\x00\x00", estime, 4 * G)

# ── bases de données, comptabilité, coffres ──────────────────────────────
F("bases", "mdb", BASES, b"\x00\x01\x00\x00Standard Jet DB\x00", jet)
F("bases", "accdb", BASES, b"\x00\x01\x00\x00Standard ACE DB\x00", jet)
F("bases", "db", BASES, [b"\x62\x31\x05\x00", b"\x61\x15\x06\x00", b"\x53\x22\x04\x00"], berkeley, at=12)
F("bases", "edb", BASES, b"\xef\xcd\xab\x89", ese, at=4)
F("bases", "sql", BASES, [b"-- MySQL dump", b"-- MariaDB dump", b"-- phpMyAdmin SQL Dump", b"-- PostgreSQL database dump",
                          b"PRAGMA foreign_keys=OFF;\nBEGIN TRANSACTION;"], texte, None, 4 * G)
F("dbf", "dbf", BASES, [bytes((v, y)) for v in (0x03, 0x30, 0x31, 0x83, 0x8B, 0xF5) for y in range(85, 127)], dbf)
F("coffres", "kdb", SAV, b"\x03\xd9\xa2\x9a\x65\xfb\x4b\xb5", estime, 64 * M)
F("coffres", "psafe3", SAV, b"PWS3", psafe)
F("coffres", "ppk", SAV, [b"PuTTY-User-Key-File-2: ", b"PuTTY-User-Key-File-3: "], texte, b"Private-MAC: ", 1 * M,
  False, False)
F("coffres", "pem", SAV, [b"-----BEGIN CERTIFICATE-----", b"-----BEGIN PRIVATE KEY-----", b"-----BEGIN RSA PRIVATE KEY-----",
                          b"-----BEGIN OPENSSH PRIVATE KEY-----", b"-----BEGIN CERTIFICATE REQUEST-----",
                          b"-----BEGIN PGP PUBLIC KEY BLOCK-----", b"-----BEGIN PGP PRIVATE KEY BLOCK-----",
                          b"-----BEGIN PGP MESSAGE-----", b"-----BEGIN EC PRIVATE KEY-----",
                          b"-----BEGIN ENCRYPTED PRIVATE KEY-----"], pem, aussi=("csr", "asc"))

# ── archives ──────────────────────────────────────────────────────────────
F("archx", "cab", ARC, b"MSCF\x00\x00\x00\x00", cab)
F("archx", "tar", ARC, [b"ustar\x0000", b"ustar  \x00"], tar, at=257)
F("archx", "cpio", ARC, [b"070701", b"070702", b"070707"], cpio)
F("archx", "a", ARC, b"!<arch>\n", ar, aussi=("deb",))
F("archx", "rpm", ARC, b"\xed\xab\xee\xdb", rpm)
F("archx", "zst", ARC, b"\x28\xb5\x2f\xfd", zstd)
F("archx", "lz4", ARC, b"\x04\x22\x4d\x18", lz4)
F("archx", "lzma", ARC, b"\x5d\x00\x00", lzma_seul)
F("archx", "lz", ARC, b"LZIP\x01", si, lambda h: 12 <= h[5] & 0x1F <= 29, 4 * G)
F("archx", "lzh", ARC, [b"-lh0-", b"-lh1-", b"-lh4-", b"-lh5-", b"-lh6-", b"-lh7-", b"-lhd-", b"-lzs-", b"-lz5-"], lzh, at=2)
F("archx", "arj", ARC, b"\x60\xea", arj)
F("archx", "sit", ARC, [b"SIT!", b"StuffIt (c)1997-"], sit)
F("archx", "zoo", ARC, b"ZOO ", si, lambda h: h[20:24] == b"\xdc\xa7\xc4\xfd", 1 * G)
F("archx", "ace", ARC, b"**ACE**", estime, 4 * G, at=7)
F("archx", "xar", ARC, b"xar!\x00\x1c", estime, 4 * G)
F("archx", "alz", ARC, b"ALZ\x01", si, lambda h: h[4:8] == b"\x0a\x00\x00\x00", 4 * G)
F("archx", "lzo", ARC, b"\x89LZO\x00\r\n\x1a\n", estime, 4 * G)
F("archx", "Z", ARC, [b"\x1f\x9d\x90", b"\x1f\x9d\x8c", b"\x1f\x9d\x8d", b"\x1f\x9d\x8e", b"\x1f\x9d\x8f"], unix_z)
F("archx", "mpq", JEUX, [b"MPQ\x1a"], mpq)
F("disques", "iso", DISQ, b"CD001", iso, at=0x8001)
F("disques", "vhd", DISQ, b"conectix\x00\x00\x00", vhd)
F("disques", "vhdx", DISQ, b"vhdxfile", estime, 64 * G)
F("disques", "vmdk", DISQ, b"KDMV", vmdk)
F("disques", "qcow2", DISQ, [b"QFI\xfb\x00\x00\x00\x02", b"QFI\xfb\x00\x00\x00\x03"], estime, 64 * G)
F("disques", "qcow", DISQ, b"QFI\xfb\x00\x00\x00\x01", estime, 64 * G)
F("disques", "vdi", DISQ, b"\x7f\x10\xda\xbe", vdi, at=64)
F("disques", "hdd", DISQ, [b"WithoutFreeSpace", b"WithouFreSpacExt"], hdd)
F("disques", "dmg", DISQ, b"encrcdsa", estime, 64 * G)
F("disques", "wim", DISQ, b"MSWIM\x00\x00\x00", wim, aussi=("esd",))
F("disques", "squashfs", DISQ, b"hsqs", squashfs)
F("disques", "cramfs", DISQ, b"\x45\x3d\xcd\x28", cramfs)
F("disques", "e01", DISQ, b"EVF\x09\x0d\x0a\xff\x00", e01)

# ── programmes ────────────────────────────────────────────────────────────
F("programmes", "exe", PROG, b"MZ", pe, aussi=("dll", "sys", "efi"))
F("programmes", "elf", PROG, b"\x7fELF", elf, aussi=("so", "o", "core"))
F("programmes", "macho", PROG, [b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce"], macho,
  aussi=("dylib",))
F("programmes", "class", PROG, b"\xca\xfe\xba\xbe", cafebabe)
F("programmes", "dex", PROG, [b"dex\n035\x00", b"dex\n037\x00", b"dex\n038\x00", b"dex\n039\x00", b"dex\n040\x00"], dex)
F("programmes", "wasm", PROG, b"\x00asm\x01\x00\x00\x00", wasm)
F("programmes", "crx", PROG, b"Cr24", crx)
F("programmes", "luac", PROG, [b"\x1bLuaQ", b"\x1bLuaR", b"\x1bLuaS", b"\x1bLuaT"], estime, 16 * M)
F("programmes", "xbe", JEUX, b"XBEH", si, lambda h: _le(h, 0x104, 4) == 0x10000, 256 * M)
F("windows", "lnk", WIN, b"\x4c\x00\x00\x00\x01\x14\x02\x00\x00\x00\x00\x00\xc0\x00\x00\x00\x00\x00\x00\x46", lnk)
F("windows", "pf", WIN, b"SCCA", prefetch, at=4)
F("windows", "pf", WIN, b"MAM\x04", prefetch)
F("windows", "evtx", WIN, b"ElfFile\x00", evtx)
F("windows", "evt", WIN, b"\x30\x00\x00\x00LfLe", estime, 64 * M)
F("windows", "dat", WIN, b"regf", regf)
F("windows", "dmp", WIN, b"MDMP\x93\xa7", minidump)
F("windows", "dmp", WIN, [b"PAGEDUMP", b"PAGEDU64"], estime, 64 * G)
F("windows", "reg", WIN, b"\xff\xfeW\x00i\x00n\x00d\x00o\x00w\x00s\x00 \x00R\x00e\x00g\x00", utf16_reg)
F("windows", "reg", WIN, [b"REGEDIT4\r\n", b"Windows Registry Editor Version 5.00"], texte)
F("windows", "url", WIN, b"[InternetShortcut]", texte, None, 64 * K)
F("windows", "inf", WIN, [b"[Version]\r\nSignature=", b"[Version]\nSignature=", b"[version]\r\nsignature="], texte)

# ── polices ───────────────────────────────────────────────────────────────
F("polices", "ttf", POL, [b"\x00\x01\x00\x00\x00", b"OTTO\x00", b"true\x00"], sfnt, aussi=("otf",))
F("polices", "ttc", POL, b"ttcf", ttc)
F("polices", "woff", POL, b"wOFF", champ, 8, ">I", 0, 1, 44)
F("polices", "woff2", POL, b"wOF2", champ, 8, ">I", 0, 1, 48)
F("polices", "eot", POL, b"LP", eot, at=34)
F("polices", "pfb", POL, b"\x80\x01", pfb)
F("polices", "pcf", POL, b"\x01fcp", pcf)
F("polices", "afm", POL, b"StartFontMetrics", texte, b"EndFontMetrics")
F("polices", "bdf", POL, b"STARTFONT ", texte, b"ENDFONT")
F("polices", "sfd", POL, b"SplineFontDB:", texte, b"EndSplineFont")

# ── CAO, 3D, cartes ───────────────────────────────────────────────────────
F("cao", "dwg", CAO, [b"AC1012", b"AC1014", b"AC1015", b"AC1018", b"AC1021", b"AC1024", b"AC1027", b"AC1032"], estime, 1 * G)
F("cao", "dxf", CAO, [b"  0\r\nSECTION", b"  0\nSECTION", b"0\r\nSECTION\r\n", b"0\nSECTION\n", b"999\r\n"], texte,
  b"\nEOF", 1 * G)
F("cao", "dxf", CAO, b"AutoCAD Binary DXF\r\n\x1a\x00", estime, 1 * G)
F("cao", "dwf", CAO, b"(DWF V0", estime, 1 * G)
F("cao", "stl", CAO, b"solid ", stl)
F("cao", "skp", CAO, b"\xff\xfe\xff\x0eS\x00k\x00e\x00t\x00c\x00h\x00U\x00p\x00", estime, 2 * G)
F("cao", "blend", CAO, [b"BLENDER_v", b"BLENDER-v", b"BLENDER_V", b"BLENDER-V", b"BLENDER17-01v"], blend)
F("cao", "3ds", CAO, b"\x4d\x4d", max3ds)
F("cao", "fbx", CAO, b"Kaydara FBX Binary  \x00\x1a\x00", fbx)
F("cao", "step", CAO, b"ISO-10303-21;", texte, b"END-ISO-10303-21;", 2 * G)
F("cao", "glb", CAO, b"glTF\x02\x00\x00\x00", champ, 8, "<I", 0, 1, 20)
F("cao", "ply", CAO, [b"ply\nformat ", b"ply\r\nformat "], ply)
F("cao", "wrl", CAO, [b"#VRML V2.0 utf8", b"#VRML V1.0 ascii"], texte, None, 1 * G)
F("cao", "obj", CAO, b"# Blender ", obj_blender, aussi=("mtl",))
F("cao", "c4d", CAO, b"XC4DC4D6", estime, 2 * G)
F("cao", "ma", CAO, b"//Maya ASCII", texte, None, 2 * G)
F("cao", "mb", CAO, [b"FOR4", b"FOR8"], mayab)
F("cao", "catpart", CAO, b"V5_CFV2", estime, 2 * G)
F("cao", "3dm", CAO, b"3D Geometry File Format ", estime, 2 * G)
F("cao", "shp", CAO, b"\x00\x00\x27\x0a\x00\x00\x00\x00", shp, aussi=("shx",))
F("cao", "gcode", CAO, [b"; generated by PrusaSlicer", b"; generated by Slic3r", b";FLAVOR:Marlin", b"; generated by SuperSlicer",
                        b"; generated by OrcaSlicer", b"; generated by BambuStudio"], texte, None, 2 * G)

# ── jeux, consoles, rétro ─────────────────────────────────────────────────
F("jeux", "sav", JEUX, b"GVAS", gvas)
F("jeux", "unity3d", JEUX, b"UnityFS\x00", unityfs)
F("jeux", "rpa", JEUX, b"RPA-3.0 ", rpa)
F("jeux", "pck", JEUX, b"GDPC", si, lambda h: _le(h, 4, 4) in (0, 1, 2, 3) and _le(h, 8, 4) in (3, 4), 4 * G)
F("jeux", "vpk", JEUX, b"\x34\x12\xaa\x55", vpk)
F("jeux", "bsp", JEUX, b"VBSP", vbsp)
F("jeux", "pak", JEUX, b"PACK", quake_pak)
F("jeux", "wad", JEUX, [b"IWAD", b"PWAD"], wad)
F("jeux", "nes", JEUX, b"NES\x1a", nes)
F("jeux", "gb", JEUX, b"\xce\xed\x66\x66\xcc\x0d\x00\x0b\x03\x73\x00\x83\x00\x0c\x00\x0d", gameboy, at=0x104, aussi=("gbc",))
F("jeux", "gba", JEUX, b"\x24\xff\xae\x51\x69\x9a\xa2\x21\x3d\x84\x82\x0a", gba, at=4)
F("jeux", "nds", JEUX, b"\x24\xff\xae\x51\x69\x9a\xa2\x21\x3d\x84\x82\x0a", nds, at=0xC0)
F("jeux", "z64", JEUX, [b"\x80\x37\x12\x40", b"\x37\x80\x40\x12", b"\x40\x12\x37\x80"], n64, aussi=("v64", "n64"))
F("jeux", "xex", JEUX, b"XEX2", si, lambda h: 0x18 <= _be(h, 8, 4) < 64 * M and _be(h, 0x14, 4) < 64, 1 * G)
F("jeux", "stfs", JEUX, [b"CON ", b"LIVE", b"PIRS"], stfs)
F("jeux", "wbfs", JEUX, b"WBFS", wbfs)
F("jeux", "wux", JEUX, b"WUX0\x2e\xd0\x99\x10", wux)
F("jeux", "gcm", JEUX, b"\xc2\x33\x9f\x3d", gc_wii, at=0x1C)
F("jeux", "gcm", JEUX, b"\x5d\x1c\x9e\xa3", gc_wii, at=0x18)
F("jeux", "mcr", JEUX, b"MC\x00\x00\x00\x00", mcr)
F("jeux", "d64", JEUX, b"\x12\x01\x41\x00", d64, at=0x16500)
F("jeux", "t64", JEUX, [b"C64 tape image file", b"C64S tape file"], estime, 4 * M)
F("jeux", "tap", JEUX, b"C64-TAPE-RAW", tap_c64)
F("jeux", "crt", JEUX, b"C64 CARTRIDGE   ", c64_crt)
F("jeux", "g64", JEUX, b"GCR-1541", estime, 1 * M)
F("jeux", "adf", JEUX, b"DOS", amiga_adf)
F("jeux", "md", JEUX, b"SEGA", sega, at=0x100)
F("jeux", "nsp", JEUX, b"PFS0", nsp)
F("jeux", "dem", JEUX, b"HL2DEMO\x00", estime, 1 * G)
F("jeux", "ess", JEUX, b"TESV_SAVEGAME", estime, 256 * M)
F("jeux", "fos", JEUX, [b"FO3SAVEGAME", b"FO4_SAVEGAME"], estime, 256 * M)

# ── textes, pages web, scripts ────────────────────────────────────────────
F("textes", "html", TXT, [b"<!DOCTYPE html", b"<!doctype html", b"<!DOCTYPE HTML", b"<html", b"<HTML"], html)
F("textes", "xml", TXT, [b"<?xml version=\"1.0\"", b"<?xml version='1.0'", b"\xef\xbb\xbf<?xml version="], xml,
  aussi=("kml", "gpx", "fb2", "dae", "rss", "mm", "enex", "xmp", "sla", "fodt", "fods", "fodp", "fodg", "nzb", "opml",
         "smil", "ovf", "xspf"))
F("textes", "m3u", TXT, b"#EXTM3U", texte)
F("textes", "m3u8", TXT, b"#EXTM3U\n#EXT-X-", texte)
F("textes", "pls", TXT, b"[playlist]", texte)
F("textes", "wpl", TXT, b"<?wpl version", texte, b"</smil>")
F("textes", "asx", TXT, [b"<asx version", b"<ASX version"], texte, b"</asx>", 1 * M, True)
F("textes", "srt", TXT, [b"1\r\n00:", b"1\n00:"], srt)
F("textes", "ass", TXT, [b"[Script Info]", b"\xef\xbb\xbf[Script Info]"], ass, aussi=("ssa",))
F("textes", "vtt", TXT, [b"WEBVTT\n", b"WEBVTT\r\n", b"\xef\xbb\xbfWEBVTT"], texte)
F("textes", "smi", TXT, [b"<SAMI>", b"<sami>"], texte, b"</SAMI>", 16 * M, True)
F("textes", "lrc", TXT, [b"[ti:", b"[ar:"], texte, None, 1 * M)
F("textes", "cue", TXT, [b"REM GENRE ", b"REM DATE ", b"REM DISCID ", b"REM COMMENT "], texte, None, 1 * M)
F("textes", "sh", PROG, [b"#!/bin/sh", b"#!/bin/bash", b"#!/usr/bin/env bash", b"#!/usr/bin/env sh"], texte)
F("textes", "py", PROG, [b"#!/usr/bin/env python", b"#!/usr/bin/python"], texte)
F("textes", "pl", PROG, [b"#!/usr/bin/perl", b"#!/usr/bin/env perl"], texte)
F("textes", "php", PROG, [b"<?php\n", b"<?php\r\n"], texte)
F("textes", "bat", PROG, [b"@echo off", b"@ECHO OFF", b"@Echo Off"], texte)
F("textes", "c", PROG, [b"#include <", b"#include \""], texte)
F("textes", "cs", PROG, [b"using System;\r\n", b"using System;\n"], texte)
F("textes", "sln", PROG, [b"\xef\xbb\xbf\r\nMicrosoft Visual Studio Solution File", b"Microsoft Visual Studio Solution File"],
  texte)
F("textes", "ipynb", TXT, [b"{\n \"cells\": [", b"{\"cells\":["], texte)
F("textes", "desktop", TXT, b"[Desktop Entry]", texte)
F("textes", "vmx", DISQ, b".encoding = ", texte)
F("textes", "vmdk", DISQ, b"# Disk DescriptorFile", texte)
F("textes", "torrent", TXT, [b"d8:announce", b"d13:announce-list", b"d7:comment", b"d10:created by"], bencode)


def categories():
    """Toutes les extensions produites par la table (ext -> catégorie)."""
    out = {}
    for fm in FORMATS:
        out.setdefault(fm.ext, fm.cat)
    out.update((e, c) for e, c in AUTRES_EXT.items() if e not in out)
    return out


PAR_FAMILLE = {}
for _f in FORMATS:
    PAR_FAMILLE.setdefault(_f.fam, []).append(_f)

SIGNATURES_GENERIQUES = []
_vu = set()
for _f in FORMATS:
    if (_f.magic, _f.at, _f.fam) not in _vu:
        _vu.add((_f.magic, _f.at, _f.fam))
        SIGNATURES_GENERIQUES.append((_f.magic, _f.at, _f.fam))

# Familles cherchées seulement en début de secteur, même en recherche non alignée : un fichier commence
# toujours au début d'un cluster, et des centaines de signatures courtes ralentiraient la recherche libre
ALIGNEES = set(PAR_FAMILLE)

# Signatures assez longues pour marquer le début d'un autre fichier (fin estimée)
ENTETES_FORTS = sorted({fm.magic for fm in FORMATS if fm.at == 0 and fm.fort and len(fm.magic) >= 8})


class GeneriquesCarvers:
    """Carveurs décrits par la table FORMATS (une méthode par famille)."""

    def _generique(self, fam, off):
        s = self.src
        h = s.read(off, 4096)
        for fm in PAR_FAMILLE[fam]:
            if h[fm.at:fm.at + len(fm.magic)] != fm.magic and s.read(off + fm.at, len(fm.magic)) != fm.magic:
                continue
            try:
                r = fm.fn(self, off, h, fm, *fm.args)
            except (struct.error, IndexError, ValueError, KeyError, OverflowError, ZeroDivisionError, TypeError):
                r = None
            if not r:
                if fm.fort and len(fm.magic) >= 12:
                    end = fin_estimee(s, off + len(fm.magic), 64 * M)
                    if end - off > 512:
                        return Carved(fm.ext, [(off, end - off)], "partiel", "structure illisible : taille estimée")
                continue
            size, st, note = r[0], r[1], r[2]
            ext = (r[3] if len(r) > 3 else None) or fm.ext
            if size <= 0 or size < len(fm.magic) + fm.at:
                continue
            if off + size > s.size:
                size, st, note = s.size - off, "partiel", "fin du fichier au-delà du disque"
            return Carved(ext, [(off, size)], st, note)
        return None


def _methode(fam):
    def carve(self, off):
        return self._generique(fam, off)
    carve.__name__ = fam
    carve.__doc__ = "Formats de la famille « %s » (table generiques.FORMATS)." % fam
    return carve


for _fam in PAR_FAMILLE:
    setattr(GeneriquesCarvers, _fam, _methode(_fam))
