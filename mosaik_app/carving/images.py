# -*- coding: utf-8 -*-
"""Carveurs des images et photos : PNG, JPEG, GIF, BMP, TIFF et RAW, RAF, PSD.

Méthodes de Carvers (classe assemblée dans carving/__init__.py) : chaque méthode
reçoit une position sur le disque et renvoie un Carved ou None."""

import struct
import zlib

from .fragments import Layout, Carved
from .octets import u16be, u32be, u16le, u32le, looks_like_header


class ImagesCarvers:
    """Carveurs des images et photos"""

    # ── PNG : chaque bloc a un CRC → reconstruction fiable ──────────────────
    def png(self, off):
        lay = Layout(self.src, off, 256 * 1024 * 1024)
        if lay.read(0, 8) != b"\x89PNG\r\n\x1a\n":
            return None
        lo, rebuilt, first = 8, False, True

        def chunk_ok(l, at):
            h = l.read(at, 8)
            if len(h) < 8:
                return None
            n, t = u32be(h), h[4:8]
            if n > 64 * 1024 * 1024 or not t.isalpha():
                return None
            body = l.read(at + 4, n + 8)
            if len(body) < n + 8:
                return None
            if zlib.crc32(body[:-4]) & 0xffffffff != u32be(body, n + 4):
                return None
            return n, t

        while lo < lay.limit:
            r = chunk_ok(lay, lo)
            if r is None:
                if first:
                    return None     # IHDR invalide : faux positif
                p0 = lay.phys(lo)
                h = lay.read(lo, 8)
                n = u32be(h) if len(h) == 8 and u32be(h) < 64 * 1024 * 1024 else 0
                at = lo
                new = self.gaps.search(lay, p0, p0 + 12 + n,
                                       lambda t: chunk_ok(t, at) is not None, self.stop)
                if new is None:
                    return Carved("png", lay.finish(lo), "partiel", "fragment manquant") if lo > 64 else None
                lay, rebuilt = new, True
                continue
            n, t = r
            if first and t != b"IHDR":
                return None
            first = False
            lo += 12 + n
            if t == b"IEND":
                return Carved("png", lay.finish(lo), "reconstruit" if rebuilt else "complet")
        return None

    # ── JPEG : pas de CRC → validation structurelle + marqueurs RST ─────────
    @staticmethod
    def _entropy_valid(data, expect_rst):
        """Vérifie qu'un bloc ressemble à des données JPEG compressées."""
        if not data or data.count(0) > len(data) * 0.6 or looks_like_header(data[:16]):
            return False
        # Les données JPEG compressées contiennent un « FF 00 » (octet d'échappement)
        # environ tous les 256 octets ; des données quelconques presque jamais.
        end = data.find(b"\xff\xd9")
        span = data if end == -1 else data[:end]
        if (len(span) >= 2048 or end != -1) and span.count(b"\xff\x00") < len(span) // 4096 + 1:
            return False
        i = data.find(b"\xff")
        rst = expect_rst
        while i != -1 and i + 1 < len(data):
            m = data[i + 1]
            if m in (0x00, 0xff):
                pass
            elif 0xd0 <= m <= 0xd7:
                if rst is not None and m != rst:
                    return False
                rst = 0xd0 + ((m - 0xd0 + 1) % 8)
            elif m == 0xd9:
                return i > 256      # fin d'image plausible
            else:
                return False        # marqueur impossible dans des données compressées
            i = data.find(b"\xff", i + 2)
        return True

    def jpg(self, off):
        lay = Layout(self.src, off, 128 * 1024 * 1024)
        if lay.read(0, 3) != b"\xff\xd8\xff":
            return None
        lo, rebuilt, uses_rst, next_rst, seen_sos = 2, False, False, None, False
        cs = self.gaps.cs
        while lo < lay.limit:
            if self.stop and self.stop():
                return None
            h = lay.read(lo, 4)
            if len(h) < 2 or h[0] != 0xff:
                return None if not seen_sos else Carved("jpg", lay.finish(lo), "partiel")
            m = h[1]
            if m == 0xff:
                lo += 1
                continue
            if m == 0xd9:
                return Carved("jpg", lay.finish(lo + 2), "reconstruit" if rebuilt else "complet")
            if 0xd0 <= m <= 0xd7 or m == 0x01:
                lo += 2
                continue
            if len(h) < 4:
                return None
            seglen = u16be(h, 2)
            if seglen < 2 or not (0xc0 <= m <= 0xfe):
                return None if not seen_sos else Carved("jpg", lay.finish(lo), "partiel")
            if m == 0xdd:
                uses_rst = True
            lo += 2 + seglen
            if m != 0xda:
                continue
            seen_sos = True
            next_rst = 0xd0 if uses_rst else None
            # ── données compressées : on avance par blocs ──
            while True:
                if self.stop and self.stop():
                    return None
                p = lay.phys(lo)
                block = lay.read(lo, 64 * 1024)
                if len(block) < 2:
                    return Carved("jpg", lay.finish(lo), "partiel")
                brk, i, end_marker = None, 0, None
                # cluster commençant par un autre en-tête → cassure
                c = ((p + cs - 1) // cs) * cs
                while c < p + len(block):
                    rel = c - p
                    cl = block[rel:rel + cs]
                    if looks_like_header(cl[:16]) or (len(cl) == cs and cl.count(0) == cs):
                        brk = rel
                        break
                    c += cs
                scan_end = brk if brk is not None else len(block) - 1
                i = block.find(b"\xff", 0, scan_end)
                while i != -1 and i < scan_end:
                    mk = block[i + 1]
                    if mk in (0x00, 0xff):
                        pass
                    elif 0xd0 <= mk <= 0xd7:
                        if next_rst is not None:
                            if mk != next_rst:
                                brk = i
                                break
                            next_rst = 0xd0 + ((mk - 0xd0 + 1) % 8)
                    elif mk == 0xd9 or mk in (0xc4, 0xda, 0xdd, 0xdb, 0xfe) or 0xe0 <= mk <= 0xef:
                        end_marker = i
                        break
                    else:
                        brk = i
                        break
                    i = block.find(b"\xff", i + 2, scan_end)
                if end_marker is not None:
                    lo += end_marker
                    break
                if brk is None:
                    lo += max(1, scan_end)
                    continue
                # cassure détectée → recherche du fragment suivant
                pbrk = p + brk
                exp = next_rst

                def check(t, cut_lo=None):
                    resume = t.frags[-1][0]
                    data = self.src.read(resume, 2 * cs)
                    return self._entropy_valid(data, exp if uses_rst else None)

                fc = (pbrk // cs) * cs
                new = self.gaps.search(lay, fc, fc, check, self.stop) if fc > lay.open_start() else None
                if new is None:
                    cut = (pbrk // cs) * cs if pbrk // cs * cs > lay.open_start() else pbrk
                    res = Carved("jpg", lay.finish(lay.logical_of_phys_in_last(cut)), "partiel",
                                 "fin manquante, image complétée")
                    res.tail = b"\xff\xd9"
                    return res
                lay, rebuilt = new, True
                lo = lay.logical_of_phys_in_last(lay.frags[-1][0])
        return None

    # ── GIF ─────────────────────────────────────────────────────────────────
    def gif(self, off):
        s = self.src
        h = s.read(off, 13)
        if len(h) < 13 or h[:6] not in (b"GIF87a", b"GIF89a"):
            return None
        w, hh = u16le(h, 6), u16le(h, 8)
        if not w or not hh:
            return None
        p = off + 13
        if h[10] & 0x80:
            p += 3 * (2 << (h[10] & 7))
        limit = off + 64 * 1024 * 1024
        while p < limit:
            b = s.read(p, 1)
            if not b:
                return None
            t = b[0]
            if t == 0x3b:
                return Carved("gif", [(off, p + 1 - off)], "complet")
            if t == 0x21:
                p += 2
            elif t == 0x2c:
                d = s.read(p, 10)
                if len(d) < 10:
                    return None
                p += 10
                if d[9] & 0x80:
                    p += 3 * (2 << (d[9] & 7))
                p += 1  # taille de code LZW
            else:
                return Carved("gif", [(off, p - off)], "partiel") if p - off > 1024 else None
            while True:  # sous-blocs
                n = s.read(p, 1)
                if not n:
                    return None
                p += 1 + n[0]
                if n[0] == 0:
                    break
        return None

    # ── BMP ─────────────────────────────────────────────────────────────────
    def bmp(self, off):
        h = self.src.read(off, 30)
        if len(h) < 30 or h[:2] != b"BM":
            return None
        size, res, data_off, dib = u32le(h, 2), u32le(h, 6), u32le(h, 10), u32le(h, 14)
        if res != 0 or dib not in (12, 40, 52, 56, 108, 124) or not (54 <= size <= 300 * 1024 * 1024):
            return None
        if not (14 + dib <= data_off < size):
            return None
        bpp = u16le(h, 28)
        if bpp not in (1, 4, 8, 16, 24, 32):
            return None
        return Carved("bmp", [(off, size)], "complet")

    # ── TIFF et photos RAW (CR2, NEF, ARW, DNG, ORF, RW2, PEF, SRW…) ────────
    TIFF_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4, 16: 8, 17: 8, 18: 8}
    RAW_MAKES = (("NIKON", "nef"), ("SONY", "arw"), ("PENTAX", "pef"), ("SAMSUNG", "srw"),
                 ("OLYMPUS", "orf"), ("OM DIGITAL", "orf"), ("PANASONIC", "rw2"), ("LEICA", "dng"),
                 ("HASSELBLAD", "3fr"), ("KODAK", "dcr"), ("MAMIYA", "mef"), ("EPSON", "erf"))

    def tiff(self, off):
        s = self.src
        h = s.read(off, 16)
        if len(h) < 16:
            return None
        if h[:2] == b"II":
            E = "<"
        elif h[:2] == b"MM":
            E = ">"
        else:
            return None
        magic = struct.unpack_from(E + "H", h, 2)[0]
        if magic not in (42, 0x4F52, 0x5352, 0x55):        # TIFF, ORF (IIRO / IIRS), RW2
            return None
        first = struct.unpack_from(E + "I", h, 4)[0]
        if not 8 <= first < 64 * 1024 * 1024:
            return None
        end, ifds, make, dng, img_data = 8, 0, "", False, False
        todo, seen = [first], set()
        limit = 1024 * 1024 * 1024
        while todo and ifds < 64:
            ifd = todo.pop()
            if ifd in seen or ifd >= limit or ifd < 8:
                continue
            seen.add(ifd)
            nb = s.read(off + ifd, 2)
            if len(nb) < 2:
                break
            n = struct.unpack_from(E + "H", nb)[0]
            if not 1 <= n <= 1024:
                if ifds == 0:
                    return None
                continue
            raw = s.read(off + ifd + 2, n * 12 + 4)
            if len(raw) < n * 12 + 4:
                return None
            ifds += 1
            end = max(end, ifd + 2 + n * 12 + 4)
            offs, lens, valid = {}, {}, 0
            for k in range(n):
                tag, typ, cnt = struct.unpack_from(E + "HHI", raw, k * 12)
                sz = self.TIFF_SIZES.get(typ)
                if sz is None or cnt > 64 * 1024 * 1024:
                    continue
                valid += 1
                total = sz * cnt
                vo = struct.unpack_from(E + "I", raw, k * 12 + 8)[0]
                if total > 4:
                    if vo + total > limit:
                        continue
                    end = max(end, vo + total)

                def values():
                    if typ not in (3, 4, 13) or cnt > 65536:
                        return []
                    if total <= 4:
                        return list(struct.unpack_from(E + ("H" if typ == 3 else "I") * cnt, raw, k * 12 + 8))
                    d = s.read(off + vo, total)
                    if len(d) < total:
                        return []
                    return list(struct.unpack_from(E + ("H" if typ == 3 else "I") * cnt, d))
                if tag in (273, 324, 513):              # StripOffsets, TileOffsets, JPEGInterchangeFormat
                    offs[tag] = values()
                elif tag in (279, 325, 514):            # StripByteCounts, TileByteCounts, JPEG…Length
                    lens[tag] = values()
                elif tag in (330, 34665, 34853, 40965):  # SubIFDs, Exif, GPS, Interop
                    todo.extend(v for v in values() if v)
                elif tag == 271 and typ == 2:            # Make
                    make = (s.read(off + vo, cnt) if total > 4 else raw[k * 12 + 8:k * 12 + 8 + cnt])
                    make = make.split(b"\0")[0].decode("latin-1", "replace").upper()
                elif tag == 50706:                       # DNGVersion
                    dng = True
            if valid < n // 2:
                if ifds == 1:
                    return None
                continue
            for ot, lt in ((273, 279), (324, 325), (513, 514)):
                for o, ln in zip(offs.get(ot, []), lens.get(lt, [])):
                    if 0 < o and o + ln <= limit:
                        end = max(end, o + ln)
                        img_data = True
            nxt = struct.unpack_from(E + "I", raw, n * 12)[0]
            if nxt:
                todo.append(nxt)
        if not img_data or end < 512:
            return None
        ext = "tif"
        if magic == 0x4F52 or magic == 0x5352:
            ext = "orf"
        elif magic == 0x55:
            ext = "rw2"
        elif h[8:10] == b"CR":
            ext = "cr2"
        elif dng:
            ext = "dng"
        else:
            for m, e in self.RAW_MAKES:
                if make.startswith(m):
                    ext = e
                    break
        return Carved(ext, [(off, end)], "complet")

    # ── RAF (Fujifilm) ──────────────────────────────────────────────────────
    def raf(self, off):
        h = self.src.read(off, 108)
        if len(h) < 108 or not h.startswith(b"FUJIFILMCCD-RAW"):
            return None
        jo, jl, _ho, _hl, co, cl = struct.unpack_from(">IIIIII", h, 84)
        end = max(jo + jl, co + cl)
        if not 1024 <= end <= 512 * 1024 * 1024:
            return None
        return Carved("raf", [(off, end)], "complet")

    # ── PSD / PSB (Photoshop) ───────────────────────────────────────────────
    def psd(self, off):
        s = self.src
        h = s.read(off, 26)
        if len(h) < 26 or h[:4] != b"8BPS" or h[4:6] not in (b"\0\1", b"\0\2") or h[6:12] != bytes(6):
            return None
        big = h[5] == 2
        ch, hh, ww, depth, mode = struct.unpack_from(">HIIHH", h, 12)
        if not (1 <= ch <= 56 and hh and ww and depth in (1, 8, 16, 32) and mode <= 9):
            return None
        p = off + 26
        for big_len in (False, False, big):
            n = s.read(p, 8 if big_len else 4)
            if len(n) < 4:
                return None
            ln = struct.unpack(">Q", n)[0] if big_len else struct.unpack(">I", n[:4])[0]
            p += (8 if big_len else 4) + ln
            if p - off > 4 * 1024 * 1024 * 1024:
                return None
        comp = s.read(p, 2)
        if len(comp) < 2:
            return None
        comp = u16be(comp)
        p += 2
        if comp == 0:
            p += ch * hh * ((ww * depth + 7) // 8)
        elif comp == 1:
            rows = ch * hh
            w = 4 if big else 2
            table = s.read(p, rows * w)
            if len(table) < rows * w:
                return None
            p += rows * w + sum(struct.unpack(">%d%s" % (rows, "I" if big else "H"), table))
        else:
            return Carved("psb" if big else "psd", [(off, p - off)], "partiel", "compression ZIP : taille estimée")
        return Carved("psb" if big else "psd", [(off, p - off)], "complet")
