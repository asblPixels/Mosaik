# -*- coding: utf-8 -*-
"""Carveurs des documents : PDF, ZIP/Office/LibreOffice, SQLite, Office 97-2003 (OLE2), RTF, PST.

Méthodes de Carvers (classe assemblée dans carving/__init__.py) : chaque méthode
reçoit une position sur le disque et renvoie un Carved ou None."""

import re
import struct
import time
import zlib

from .fragments import Layout, Carved
from .octets import u16be, u32be, u16le, u32le


class DocumentsCarvers:
    """Carveurs des documents"""

    # ── PDF ─────────────────────────────────────────────────────────────────
    def pdf(self, off):
        s = self.src
        if s.read(off, 5) != b"%PDF-":
            return None
        p, limit, end = off, off + 96 * 1024 * 1024, None
        while p < limit:
            blk = s.read(p, 1024 * 1024)
            if not blk:
                break
            i = blk.find(b"%%EOF")
            if i != -1:
                end = p + i + 5
                # mise à jour incrémentale juste après ?
                nxt = s.read(end, 4096)
                j = nxt.find(b"%%EOF")
                if j != -1 and (b"xref" in nxt[:j] or b" obj" in nxt[:j]):
                    p = end
                    continue
                tail = s.read(end, 2)            # un seul saut de ligne final, pas plus
                end += 2 if tail == b"\r\n" else 1 if tail[:1] in (b"\n", b"\r") else 0
                return Carved("pdf", [(off, end - off)], "complet")
            if (b"%PDF-" in blk[8:] and p > off) or len(blk) < 1024 * 1024:
                break
            p += len(blk) - 8
        if end:
            return Carved("pdf", [(off, end - off)], "complet")
        return None

    # ── ZIP / DOCX / XLSX / ODT… : CRC par entrée → reconstruction fiable ───
    def zip(self, off):
        lay = Layout(self.src, off, 2 * 1024 * 1024 * 1024)
        lo, names, rebuilt, n_entries = 0, [], False, 0

        def entry(l, at):
            h = l.read(at, 30)
            if len(h) < 30 or h[:4] != b"PK\x03\x04":
                return None
            flags, method = u16le(h, 6), u16le(h, 8)
            crc, csize, usize = u32le(h, 14), u32le(h, 18), u32le(h, 22)
            nlen, xlen = u16le(h, 26), u16le(h, 28)
            if nlen > 1024 or (flags & 8 and csize == 0):
                return None
            name = l.read(at + 30, nlen)
            data_at = at + 30 + nlen + xlen
            return flags, method, crc, csize, usize, name, data_at

        def data_ok(l, e):
            flags, method, crc, csize, usize, name, data_at = e
            if csize > 512 * 1024 * 1024:
                return False
            if method == 0:
                d = l.read(data_at, csize)
                return len(d) == csize and zlib.crc32(d) & 0xffffffff == crc
            if method == 8:
                dec, c, pos, got = zlib.decompressobj(-15), 0, 0, 0
                while pos < csize:
                    piece = l.read(data_at + pos, min(65536, csize - pos))
                    if not piece:
                        return False
                    try:
                        out = dec.decompress(piece)
                    except zlib.error:
                        return False
                    c = zlib.crc32(out, c)
                    got += len(out)
                    pos += len(piece)
                out = dec.flush()
                c = zlib.crc32(out, c)
                got += len(out)
                return (c & 0xffffffff) == crc and got == usize
            return True  # méthode inconnue : pas de vérification

        while True:
            if self.stop and self.stop():
                return None
            sig = lay.read(lo, 4)
            if sig == b"PK\x03\x04":
                e = entry(lay, lo)
                if e is None:
                    break
                if not data_ok(lay, e):
                    if n_entries == 0 and len(lay.frags) == 1 and e[3] > 64 * 1024 * 1024:
                        return None
                    new = self._zip_gap(lay, e)
                    if new is None:
                        if n_entries == 0:
                            return None
                        return Carved(self._zip_ext(names), lay.finish(lo), "partiel", "archive incomplète")
                    lay, rebuilt = new, True
                    continue
                names.append(e[5])
                n_entries += 1
                lo = e[6] + e[3]
                if e[0] & 8:  # descripteur de données
                    d = lay.read(lo, 4)
                    lo += 16 if d == b"PK\x07\x08" else 12
            elif sig == b"PK\x01\x02":
                h = lay.read(lo, 46)
                if len(h) < 46:
                    break
                lo += 46 + u16le(h, 28) + u16le(h, 30) + u16le(h, 32)
            elif sig == b"PK\x05\x06":
                h = lay.read(lo, 22)
                lo += 22 + (u16le(h, 20) if len(h) == 22 else 0)
                return Carved(self._zip_ext(names), lay.finish(lo), "reconstruit" if rebuilt else "complet")
            else:
                if n_entries == 0:
                    return None
                at = lo
                new = self.gaps.search(lay, lay.phys(at), lay.phys(at) + 4,
                                       lambda t: t.read(at, 4) in (b"PK\x01\x02", b"PK\x05\x06", b"PK\x03\x04"),
                                       self.stop)
                if new is None:
                    return Carved(self._zip_ext(names), lay.finish(lo), "partiel", "archive incomplète")
                lay, rebuilt = new, True
        return None

    def _zip_gap(self, lay, e):
        """Recolle une entrée ZIP fragmentée : on garde l'état du décompresseur
        à la coupure, puis on essaie chaque suite possible (échec rapide)."""
        flags, method, crc, csize, usize, name, data_at = e
        if method not in (0, 8) or len(lay.frags) >= self.gaps.max_frags:
            return None
        cs = self.gaps.cs
        # 1) où la décompression échoue-t-elle ?
        err_lo, pos = data_at + csize, 0
        if method == 8:
            d = zlib.decompressobj(-15)
            while pos < csize:
                piece = lay.read(data_at + pos, min(4096, csize - pos))
                if not piece:
                    break
                try:
                    d.decompress(piece)
                except zlib.error:
                    err_lo = data_at + pos + len(piece)
                    break
                pos += len(piece)
                if d.eof and pos < csize:      # fin de flux prématurée = données étrangères
                    err_lo = data_at + pos
                    break
        p_err = lay.phys(min(err_lo, data_at + csize))
        deadline = time.monotonic() + self.gaps.budget
        p_start = lay.phys(data_at)
        for c in reversed(self.gaps.boundaries(lay, max(p_start + 1, p_err - 64 * cs), p_err)):
            lc = lay.logical_of_phys_in_last(c)
            first = lay.read(data_at, lc - data_at)
            dec = zlib.decompressobj(-15) if method == 8 else None
            try:
                out = dec.decompress(first) if dec else first
            except zlib.error:
                continue
            c0, got0 = zlib.crc32(out), len(out)
            rest = csize - (lc - data_at)
            for g in range(1, self.gaps.max_gap + 1):
                if (self.stop and self.stop()) or (g & 31 == 0 and time.monotonic() > deadline):
                    return None
                resume = c + g * cs
                if resume + rest > self.src.size:
                    break
                d2 = dec.copy() if dec else None
                c1, got, p, ok = c0, got0, 0, True
                while p < rest:
                    piece = self.src.read(resume + p, min(4096, rest - p))
                    try:
                        o = d2.decompress(piece) if d2 else piece
                    except zlib.error:
                        ok = False
                        break
                    c1 = zlib.crc32(o, c1)
                    got += len(o)
                    p += len(piece)
                if not ok:
                    continue
                if d2:
                    o = d2.flush()
                    c1, got = zlib.crc32(o, c1), got + len(o)
                if (c1 & 0xffffffff) == crc and got == usize:
                    t = lay.copy()
                    t.split(c, resume)
                    return t
        return None

    @staticmethod
    def _zip_ext(names):
        joined = b"\n".join(names)
        if b"word/" in joined: return "docx"
        if b"xl/" in joined: return "xlsx"
        if b"ppt/" in joined: return "pptx"
        if b"AndroidManifest.xml" in joined: return "apk"
        if b"META-INF/MANIFEST.MF" in joined: return "jar"
        if names and names[0] == b"mimetype":
            if b"content.xml" in joined:
                return "odt"
            return "epub"
        return "zip"

    # ── SQLite (historiques, contacts, messageries…) ────────────────────────
    def sqlite(self, off):
        h = self.src.read(off, 100)
        if len(h) < 100 or not h.startswith(b"SQLite format 3\x00"):
            return None
        ps = u16be(h, 16)
        ps = 65536 if ps == 1 else ps
        if ps < 512 or ps & (ps - 1):
            return None
        pages = u32be(h, 28)
        if not pages or u32be(h, 24) != u32be(h, 92) or pages * ps > 4 * 1024 ** 3:
            return None
        return Carved("sqlite", [(off, pages * ps)], "complet")

    # ── Documents Office 97-2003 (DOC, XLS, PPT), mails Outlook (MSG) : OLE2 ─
    def ole(self, off):
        s = self.src
        h = s.read(off, 512)
        if len(h) < 512 or h[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            return None
        shift = u16le(h, 30)
        if shift not in (9, 12) or u16le(h, 28) != 0xFFFE:
            return None
        ss = 1 << shift
        nfat, dir1, difat1, ndifat = u32le(h, 44), u32le(h, 48), u32le(h, 68), u32le(h, 72)
        if not 1 <= nfat <= 32768:
            return None
        fat_sids = [x for x in struct.unpack_from("<109I", h, 76) if x < 0xFFFFFFFA][:nfat]
        cur, guard = difat1, 0
        while len(fat_sids) < nfat and cur < 0xFFFFFFFA and guard < ndifat + 1:
            d = s.read(off + (cur + 1) * ss, ss)
            if len(d) < ss:
                break
            vals = struct.unpack("<%dI" % (ss // 4), d)
            fat_sids += [x for x in vals[:-1] if x < 0xFFFFFFFA]
            cur, guard = vals[-1], guard + 1
        fat_sids = fat_sids[:nfat]
        if len(fat_sids) < nfat:
            return None
        maxsid = -1
        for k, sid in enumerate(fat_sids):
            d = s.read(off + (sid + 1) * ss, ss)
            if len(d) < ss:
                return None
            vals = struct.unpack("<%dI" % (ss // 4), d)
            for j in range(len(vals) - 1, -1, -1):
                if vals[j] != 0xFFFFFFFF:
                    maxsid = max(maxsid, k * (ss // 4) + j)
                    break
        if maxsid < 0:
            return None
        size = (maxsid + 2) * ss
        if size > 1024 * 1024 * 1024:
            return None
        names = s.read(off + (dir1 + 1) * ss, ss * 4).decode("utf-16-le", "ignore")
        if "WordDocument" in names:
            ext = "doc"
        elif "Workbook" in names or "Book\x00" in names:
            ext = "xls"
        elif "PowerPoint Document" in names:
            ext = "ppt"
        elif "__substg1.0_" in names or "__properties_version1.0" in names:
            ext = "msg"
        elif "VisioDocument" in names:
            ext = "vsd"
        else:
            ext = "ole"
        return Carved(ext, [(off, size)], "complet")

    # ── RTF ─────────────────────────────────────────────────────────────────
    def rtf(self, off):
        s = self.src
        if s.read(off, 6) != b"{\\rtf1":
            return None
        depth, p, limit = 0, off, off + 64 * 1024 * 1024
        rx = re.compile(rb"\\.|[{}]|\x00", re.S)
        while p < limit:
            blk = s.read(p, 1024 * 1024)
            if not blk:
                break
            last = 0
            for m in rx.finditer(blk):
                t = m.group()
                last = m.end()
                if t == b"{":
                    depth += 1
                elif t == b"}":
                    depth -= 1
                    if depth == 0:
                        return Carved("rtf", [(off, p + m.end() - off)], "complet")
                elif t == b"\x00":
                    return Carved("rtf", [(off, p + m.start() - off)], "partiel") if p + m.start() - off > 1024 else None
            if len(blk) < 1024 * 1024:
                break
            p += len(blk) - (1 if blk.endswith(b"\\") and last < len(blk) else 0)
        return None

    # ── PST / OST (Outlook) ─────────────────────────────────────────────────
    def pst(self, off):
        h = self.src.read(off, 0xC0)
        if len(h) < 0xC0 or h[:4] != b"!BDN" or h[8:10] != b"SM":
            return None
        ver = u16le(h, 10)
        size = struct.unpack_from("<Q", h, 0xB8)[0] if ver >= 23 else (u32le(h, 0xA8) if ver in (14, 15) else 0)
        if not 1024 <= size <= 64 * 1024 ** 3:
            return None
        return Carved("pst", [(off, size)], "complet")
