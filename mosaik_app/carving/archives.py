# -*- coding: utf-8 -*-
"""Carveurs des archives : 7-Zip, RAR, GZIP, BZIP2, XZ.

Méthodes de Carvers (classe assemblée dans carving/__init__.py) : chaque méthode
reçoit une position sur le disque et renvoie un Carved ou None."""

import struct
import zlib

from .decompression import ArretDecompression, MEMOIRE_LZMA, blocs
from .fragments import Layout, Carved
from .octets import u32le


class ArchivesCarvers:
    """Carveurs des archives"""

    # ── 7-Zip ───────────────────────────────────────────────────────────────
    def sevenz(self, off):
        s = self.src
        h = s.read(off, 32)
        if len(h) < 32 or h[:6] != b"7z\xbc\xaf\x27\x1c":
            return None
        if zlib.crc32(h[12:32]) & 0xffffffff != u32le(h, 8):
            return None
        noff, nsize, ncrc = struct.unpack_from("<QQI", h, 12)
        size = 32 + noff + nsize
        if nsize == 0 or size > 64 * 1024 ** 3:
            return None
        if nsize <= 16 * 1024 * 1024:
            d = s.read(off + 32 + noff, nsize)
            if len(d) < nsize or zlib.crc32(d) & 0xffffffff != ncrc:
                return Carved("7z", [(off, min(size, s.size - off))], "partiel", "en-tête de fin invalide (fragment ?)")
        return Carved("7z", [(off, size)], "complet")

    # ── RAR 4 et RAR 5 ──────────────────────────────────────────────────────
    @staticmethod
    def _vint(b, p):
        v, sh = 0, 0
        while p < len(b):
            c = b[p]
            v |= (c & 0x7F) << sh
            p += 1
            if not c & 0x80:
                return v, p
            sh += 7
            if sh > 63:
                break
        return None, p

    def rar(self, off):
        s = self.src
        h = s.read(off, 8)
        limit = off + 16 * 1024 ** 3
        if h[:7] == b"Rar!\x1a\x07\x00":
            p, blocks = off + 7, 0
            while p < limit:
                b = s.read(p, 11)
                if len(b) < 7:
                    break
                crc, typ, flags, hsize = struct.unpack_from("<HBHH", b)
                if not 0x72 <= typ <= 0x7B or hsize < 7:
                    break
                hdr = s.read(p, hsize)
                if len(hdr) < hsize or zlib.crc32(hdr[2:]) & 0xFFFF != crc:
                    break
                add = u32le(b, 7) if (flags & 0x8000 or typ == 0x74) and len(b) >= 11 else 0
                blocks += 1
                p += hsize + add
                if typ == 0x7B:
                    return Carved("rar", [(off, p - off)], "complet")
            return Carved("rar", [(off, p - off)], "partiel") if blocks > 1 else None
        if h[:8] == b"Rar!\x1a\x07\x01\x00":
            p, blocks = off + 8, 0
            while p < limit:
                b = s.read(p, 32)
                if len(b) < 7:
                    break
                hs, q = self._vint(b, 4)
                if hs is None or hs > 2 * 1024 * 1024 or hs < 2:
                    break
                hdr = s.read(p + 4, (q - 4) + hs)
                if len(hdr) < (q - 4) + hs or zlib.crc32(hdr) & 0xffffffff != u32le(b, 0):
                    break
                typ, r = self._vint(hdr, q - 4)
                flags, r = self._vint(hdr, r)
                data = 0
                if flags & 1:
                    _x, r = self._vint(hdr, r)
                if flags & 2:
                    data, r = self._vint(hdr, r)
                blocks += 1
                p += 4 + (q - 4) + hs + (data or 0)
                if typ == 5:
                    return Carved("rar", [(off, p - off)], "complet")
            return Carved("rar", [(off, p - off)], "partiel") if blocks > 1 else None
        return None

    # ── GZIP (recollage des fragments : l'état du décompresseur est conservé) ─
    def gz(self, off):
        s = self.src
        h = s.read(off, 10)
        if len(h) < 10 or h[:3] != b"\x1f\x8b\x08" or h[3] & 0xE0:
            return None
        lay = Layout(s, off, 8 * 1024 ** 3)
        cs = self.gaps.cs
        dec, lo, rebuilt, head = zlib.decompressobj(31), 0, False, b""
        states = []                     # [(frontière physique, état du décompresseur)] — 8 dernières
        while lo < lay.limit:
            if self.stop and self.stop():
                return None
            p0 = lay.phys(lo)
            piece = lay.read(lo, cs - p0 % cs)          # jusqu'à la prochaine frontière de cluster
            if not piece:
                return Carved("gz", lay.finish(lo), "partiel") if lo > 65536 else None
            if p0 % cs == 0 and p0 > lay.open_start():
                states.append((p0, dec.copy()))
                del states[:-8]
            try:
                for out in blocs(dec, piece, self.stop):
                    if len(head) < 512:
                        head += out[:512 - len(head)]
            except ArretDecompression:
                return None
            except zlib.error:
                if not states:
                    return None
                cand = dict(states)

                def check(t):
                    st = cand.get(t.frags[-2][0] + t.frags[-2][1])
                    if st is None:
                        return False
                    d = st.copy()
                    try:                     # 32 clusters sans erreur, ou fin du flux avec CRC32 correct
                        for _ in blocs(d, s.read(t.frags[-1][0], 32 * cs), self.stop):
                            pass
                    except (zlib.error, ArretDecompression):
                        return False
                    return True
                new = self.gaps.search(lay, states[0][0], states[-1][0], check, self.stop)
                if self.stop and self.stop():
                    return None
                if new is None:
                    return Carved("gz", lay.finish(lay.logical_of_phys_in_last(states[0][0])), "partiel",
                                  "fragment manquant")
                lay, rebuilt = new, True
                dec = cand[lay.frags[-2][0] + lay.frags[-2][1]].copy()
                lo = lay.logical_of_phys_in_last(lay.frags[-1][0])
                states = []
                continue
            if dec.eof:
                used = len(piece) - len(dec.unused_data)
                ext = "tar.gz" if head[257:262] == b"ustar" else "gz"
                return Carved(ext, lay.finish(lo + used), "reconstruit" if rebuilt else "complet")
            lo += len(piece)
        return None

    # ── BZIP2 / XZ (contrôle par décompression complète) ────────────────────
    def _stream(self, off, ext, dec, minimum=64, erreurs=()):
        s = self.src
        p, limit = off, off + 8 * 1024 ** 3
        while p < limit:
            if self.stop and self.stop():
                return None
            piece = s.read(p, 256 * 1024)
            if not piece:
                break
            try:
                for _ in blocs(dec, piece, self.stop):
                    pass
            except ArretDecompression:
                return None
            except (OSError, EOFError, ValueError, MemoryError) + erreurs:
                return Carved(ext, [(off, p - off)], "partiel") if p - off > 65536 else None
            if dec.eof:
                return Carved(ext, [(off, p + len(piece) - len(dec.unused_data) - off)], "complet")
            p += len(piece)
        return None

    def bz2(self, off):
        h = self.src.read(off, 10)
        if len(h) < 10 or h[:3] != b"BZh" or not 0x31 <= h[3] <= 0x39 or h[4:10] != b"1AY&SY":
            return None
        try:
            import bz2 as _bz2
        except ImportError:          # navigateur (Pyodide) sans le module bz2
            return None
        return self._stream(off, "bz2", _bz2.BZ2Decompressor())

    def xz(self, off):
        if self.src.read(off, 6) != b"\xfd7zXZ\x00":
            return None
        try:
            import lzma
        except ImportError:
            return None
        return self._stream(off, "xz", lzma.LZMADecompressor(lzma.FORMAT_XZ, memlimit=MEMOIRE_LZMA),
                            erreurs=(lzma.LZMAError,))
