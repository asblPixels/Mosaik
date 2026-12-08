# -*- coding: utf-8 -*-
"""Carveurs des documents : PDF, ZIP/Office/LibreOffice, SQLite, Office 97-2003 (OLE2), RTF, PST.

Méthodes de Carvers (classe assemblée dans carving/__init__.py) : chaque méthode
reçoit une position sur le disque et renvoie un Carved ou None."""

import re
import struct
import time
import zlib

from .decompression import ArretDecompression, blocs, verifier_bloc
from .fragments import Layout, Carved, fin_estimee
from .octets import u16be, u32be, u16le, u32le


class DocumentsCarvers:
    """Carveurs des documents"""

    # ── PDF ─────────────────────────────────────────────────────────────────
    _PDF_OBJ = re.compile(rb"\s{0,3}(\d{1,10})\s+\d{1,5}\s+obj")
    _PDF_START = re.compile(rb"startxref\s+(\d{1,12})\s*%%EOF")

    def pdf(self, off):
        """PDF : fin à « %%EOF », puis contrôle de la table xref (chaque objet est-il bien là ?).
        Si la table ne correspond pas, tentative de recollage de deux fragments (coupure + reprise)."""
        res = self._pdf_simple(off)
        if res is None:
            res = self._pdf_glue(off, None)
            if res is None:             # ni « %%EOF » ni recollage : on garde ce qui reste, marqué partiel
                end = fin_estimee(self.src, off + 5)
                res = Carved("pdf", [(off, end - off)], "partiel", "fin « %%EOF » introuvable") if end - off > 512 else None
            return res
        if len(res.frags) != 1:
            return res
        size = res.frags[0][1]
        lay = Layout(self.src, off, size)
        info = self._pdf_xref(lay.read, size)
        if info is None or info[1] == []:
            return res
        entrees = info[1] or [(0, info[0])]          # None : « startxref » pointe sur autre chose qu'une table
        bad = [o for n, o in entrees if info[1] is None or not self._pdf_obj_ok(lay.read, o, n)]
        if not bad:
            return res
        glued = self._pdf_glue(off, size)
        if glued is not None:
            return glued
        if len(bad) * 5 > len(entrees):
            res.status = "partiel"
        res.note = "table xref incohérente : %d objet(s) sur %d introuvable(s) (fragment manquant ?)" % (len(bad), len(entrees))
        return res

    def _pdf_obj_ok(self, rd, o, num):
        m = self._PDF_OBJ.match(rd(o, 40))
        return bool(m) and int(m.group(1)) == num

    def _pdf_xref(self, rd, size, table=None):
        """(N, [(numéro d'objet, position)]) d'après le dernier « startxref », ou None.
        table : texte de la table déjà lu (cas du recollage). La liste est vide pour un flux de références."""
        if table is None:
            m = list(self._PDF_START.finditer(rd(max(0, size - 1100), 1100)))
            if not m:
                return None
            n = int(m[-1].group(1))
            if n >= size:
                return None
            table = rd(n, 2 * 1024 * 1024)
        else:
            n = None
        if not table.startswith(b"xref"):
            return (n, [] if self._PDF_OBJ.match(table[:40]) and b"/XRef" in table[:2048] else None)
        out, num, left = [], 0, 0
        for line in table[4:table.find(b"trailer") if b"trailer" in table else len(table)].splitlines():
            line = line.strip()
            if not line:
                continue
            e = re.match(rb"(\d{10}) (\d{5}) ([nf])$", line)
            if e:
                if e.group(3) == b"n" and int(e.group(1)) and left > 0:
                    out.append((num, int(e.group(1))))
                num, left = num + 1, left - 1
                continue
            h = re.match(rb"(\d+) (\d+)$", line)
            if not h:
                return None
            num, left = int(h.group(1)), int(h.group(2))
            if len(out) > 50000:
                break
        return (n, out)

    def _pdf_glue(self, off, simple_size):
        """Recolle un PDF en deux fragments : on cherche plus loin un « startxref N / %%EOF » dont la table
        xref est décalée d'un nombre entier de clusters par rapport à sa place logique N, puis on teste
        chaque coupure possible (contrôle de tous les objets de la table). Un seul trou (deux fragments)."""
        s, cs = self.src, self.gaps.cs
        deadline = time.monotonic() + max(self.gaps.budget, 2.0)
        p, limit = off + cs, off + 64 * 1024 * 1024
        while p < limit and time.monotonic() < deadline:
            if self.stop and self.stop():
                return None
            blk = s.read(p, 4 * 1024 * 1024 + 4096)
            if not blk:
                break
            for m in self._PDF_START.finditer(blk):
                n = int(m.group(1))
                x = blk.rfind(b"\nxref", 0, m.start())
                if x < 0:
                    continue
                xp = p + x + 1
                gap = xp - off - n
                if n < cs or gap <= 0 or gap % cs:
                    continue
                nl = blk[m.end():m.end() + 2]
                total = n + (p + m.end() - xp) + (2 if nl == b"\r\n" else 1 if nl[:1] in (b"\n", b"\r") else 0)
                info = self._pdf_xref(None, total, table=blk[x + 1:m.start()])
                if not info or not info[1]:
                    continue
                trial = self._pdf_cut(off, info[1], gap, total)
                if trial is not None:
                    return Carved("pdf", trial.finish(total), "reconstruit", "recollé en 2 fragments d'après la table xref")
            if len(blk) < 4 * 1024 * 1024 + 4096:
                break
            p += 4 * 1024 * 1024
        return None

    def _pdf_cut(self, off, entries, gap, total):
        s, cs = self.src, self.gaps.cs
        ents = sorted(entries, key=lambda e: e[1])
        k = next((i for i, (n, o) in enumerate(ents) if not self._pdf_obj_ok(lambda a, b: s.read(off + a, b), o, n)), None)
        if k is None:
            return None
        lo = ents[k - 1][1] if k else 0
        hi = ents[k][1]
        c = ((off + max(lo, 1) + cs) // cs) * cs
        sample = ents if len(ents) <= 4000 else ents[::len(ents) // 4000 + 1]
        while c - off <= hi:
            trial = Layout(s, off, total)
            trial.split(c, c + gap)
            if all(self._pdf_obj_ok(trial.read, o, n) for n, o in [ents[k]] + sample):
                return trial
            c += cs
        return None

    def _pdf_simple(self, off):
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
        lo, names, rebuilt, n_entries, mime = 0, [], False, 0, b""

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
            if method in (0, 8):
                dec = zlib.decompressobj(-15) if method == 8 else None
                c, pos, got = 0, 0, 0
                while pos < csize:
                    if (self.stop and self.stop()) or (dec and dec.eof):
                        return False
                    piece = l.read(data_at + pos, min(65536, csize - pos))
                    if not piece:
                        return False
                    try:
                        c, got = verifier_bloc(dec, piece, c, got, usize, self.stop)
                    except (zlib.error, ArretDecompression):
                        return False
                    pos += len(piece)
                return (dec is None or (dec.eof and not dec.unused_data)) and c == crc and got == usize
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
                    if self.stop and self.stop():
                        return None
                    if n_entries == 0 and len(lay.frags) == 1 and e[3] > 64 * 1024 * 1024:
                        return None
                    new = self._zip_gap(lay, e)
                    if self.stop and self.stop():
                        return None
                    if new is None:
                        if n_entries == 0:
                            return None
                        return Carved(self._zip_ext(names, mime), lay.finish(lo), "partiel", "archive incomplète")
                    lay, rebuilt = new, True
                    continue
                names.append(e[5])
                if e[5] == b"mimetype" and e[1] == 0 and e[3] < 256:
                    mime = lay.read(e[6], e[3])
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
                return Carved(self._zip_ext(names, mime), lay.finish(lo), "reconstruit" if rebuilt else "complet")
            else:
                if n_entries == 0:
                    return None
                at = lo
                new = self.gaps.search(lay, lay.phys(at), lay.phys(at) + 4,
                                       lambda t: t.read(at, 4) in (b"PK\x01\x02", b"PK\x05\x06", b"PK\x03\x04"),
                                       self.stop)
                if new is None:
                    return Carved(self._zip_ext(names, mime), lay.finish(lo), "partiel", "archive incomplète")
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
                    for _ in blocs(d, piece, self.stop):
                        pass
                except ArretDecompression:
                    return None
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
            if lc <= data_at or lc > data_at + csize:
                continue
            dec = zlib.decompressobj(-15) if method == 8 else None
            try:
                c0, got0, p = 0, 0, data_at
                while p < lc:
                    if self.stop and self.stop():
                        return None
                    piece = lay.read(p, min(65536, lc - p))
                    if not piece or (dec and dec.eof):
                        raise zlib.error("préfixe ZIP incomplet")
                    c0, got0 = verifier_bloc(dec, piece, c0, got0, usize, self.stop)
                    p += len(piece)
            except ArretDecompression:
                return None
            except zlib.error:
                continue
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
                    if not piece or (d2 and d2.eof):
                        ok = False
                        break
                    try:
                        c1, got = verifier_bloc(d2, piece, c1, got, usize, self.stop)
                    except ArretDecompression:
                        return None
                    except zlib.error:
                        ok = False
                        break
                    p += len(piece)
                if not ok:
                    continue
                if d2 and (not d2.eof or d2.unused_data):
                    continue
                if (c1 & 0xffffffff) == crc and got == usize:
                    t = lay.copy()
                    t.split(c, resume)
                    return t
        return None

    ODF = ((b"spreadsheet", "ods"), (b"presentation", "odp"), (b"graphics", "odg"), (b"formula", "odf"),
           (b"text", "odt"))

    @staticmethod
    def _zip_ext(names, mime=b""):
        joined = b"\n".join(names)
        macro = b"vbaProject.bin" in joined
        if b"word/" in joined: return "docm" if macro else "docx"
        if b"xl/" in joined: return "xlsm" if macro else ("xlsb" if b"xl/workbook.bin" in joined else "xlsx")
        if b"ppt/" in joined: return "pptm" if macro else "pptx"
        if b"visio/" in joined: return "vsdx"
        if b"AndroidManifest.xml" in joined: return "apk"
        if b"AppxManifest.xml" in joined: return "appx"
        if b"3D/3dmodel.model" in joined: return "3mf"
        if b"FixedDocumentSequence" in joined or b"FixedDocSeq" in joined: return "xps"
        if b"META-INF/MANIFEST.MF" in joined: return "jar"
        if names and names[0] == b"mimetype":
            if b"opendocument" in mime:
                for k, e in DocumentsCarvers.ODF:
                    if mime.endswith(k) or b"." + k in mime:
                        return e
            if b"content.xml" in joined:
                return "odt"
            return "epub"
        return "zip"

    # ── SQLite (historiques, contacts, messageries…) ────────────────────────
    SQLITE_NATURES = ((b"chat_list", "WhatsApp Android (msgstore.db)"), (b"ZWAMESSAGE", "WhatsApp iOS (ChatStorage.sqlite)"),
                      (b"chat_message_join", "Messages iPhone (sms.db)"), (b"moz_places", "historique Firefox"),
                      (b"keyword_search_terms", "historique Chrome / Edge"), (b"fileID", "Manifest.db d'une sauvegarde iPhone"),
                      (b"ZABCDRECORD", "contacts iPhone"), (b"raw_contacts", "contacts Android"),
                      (b"CREATE TABLE sms", "SMS Android"), (b"ZTGMESSAGE", "Telegram"), (b"signal", "Signal"))

    @staticmethod
    def _sqlite_page_ok(pg, ps, npages, first, autovac):
        """Une page ressemble-t-elle à une page de base SQLite ? Arbre B valide, ou page de débordement /
        liste libre / vide (dont les 4 premiers octets sont un numéro de page ou zéro)."""
        b0 = 100 if first else 0
        t = pg[b0]
        if t in (2, 5, 10, 13):
            hdr = 12 if t in (2, 5) else 8
            fb, n, cs = u16be(pg, b0 + 1), u16be(pg, b0 + 3), u16be(pg, b0 + 5)
            cs = cs or 65536
            return (fb == 0 or b0 + hdr <= fb < ps) and b0 + hdr + 2 * n <= ps \
                and b0 + hdr + 2 * n <= cs <= ps and pg[b0 + 7] <= 60
        if first:
            return False
        return autovac or u32be(pg, 0) <= npages

    @staticmethod
    def _sqlite_page_vide(ps, pgno, entete=None):
        """Page feuille de table SQLite d'une seule ligne dont toutes les colonnes sont NULL (rowid = n° de page)."""
        rowid, v = b"", pgno
        rowid = bytes([v & 0x7F])
        v >>= 7
        while v:
            rowid = bytes([(v & 0x7F) | 0x80]) + rowid
            v >>= 7
        cell = b"\x02" + rowid + b"\x02\x00"
        b0 = 100 if entete else 0
        pg = bytearray(ps)
        if entete:
            pg[:100] = entete
        pg[b0:b0 + 8] = bytes([0x0D, 0, 0, 0, 1]) + struct.pack(">H", ps - len(cell)) + b"\x00"
        pg[b0 + 8:b0 + 10] = struct.pack(">H", ps - len(cell))
        pg[ps - len(cell):] = cell
        return bytes(pg)

    def sqlite(self, off):
        s = self.src
        h = s.read(off, 100)
        if len(h) < 100 or not h.startswith(b"SQLite format 3\x00"):
            return None
        ps = u16be(h, 16)
        ps = 65536 if ps == 1 else ps
        if ps < 512 or ps & (ps - 1):
            return None
        pages = u32be(h, 28)
        if not pages or u32be(h, 24) != u32be(h, 92) or pages * ps > 4 * 1024 ** 3:
            return None
        nature = ""
        first = s.read(off, ps)
        for marque, nom in self.SQLITE_NATURES:
            if marque in first:
                nature = nom
                break
        avail = min(pages, (s.size - off) // ps)
        cut = avail < pages
        if avail < 1:
            return None
        res = Carved("sqlite", [(off, pages * ps)], "complet", nature)
        if pages > 262144 and not cut:
            return res                      # très gros : pas d'analyse page par page
        # Pages écrasées ou coupées : on les remplace par une page d'arbre B ne contenant qu'une ligne vide
        # (SQLite refuse de parcourir une page sans cellule) pour que la base s'ouvre et que les lignes des
        # pages intactes (messages, historique) restent lisibles.
        bad = []
        autovac = bool(u32be(h, 52))
        step = max(1, (4 * 1024 * 1024) // ps)
        for i0 in range(0, avail, step):
            blk = s.read(off + i0 * ps, min(step, avail - i0) * ps)
            for k in range(len(blk) // ps):
                i = i0 + k
                if not self._sqlite_page_ok(blk[k * ps:(k + 1) * ps], ps, pages, i == 0, autovac):
                    bad.append(i)
        if not bad and not cut:
            return res
        if cut:
            size = avail * ps
            res = Carved("sqlite", [(off, size)], "reconstruit", nature)
            res.patches.append((28, struct.pack(">I", avail)))
        if bad:
            for i in bad:
                if i == 0:                      # page 1 : l'en-tête de 100 octets est conservé
                    res.patches.append((0, self._sqlite_page_vide(ps, 1, h if not cut else
                                                                  h[:28] + struct.pack(">I", avail) + h[32:])))
                else:
                    res.patches.append((i * ps, self._sqlite_page_vide(ps, i + 1)))
            res.status = "partiel" if len(bad) * 2 > avail else "reconstruit"
        else:
            res.status = "reconstruit"
        res.note = ("%s ; " % nature if nature else "") + "%d page(s) sur %d écrasée(s) ou manquante(s), remplacée(s) par des pages à une ligne vide" \
            % (len(bad) + (pages - avail), pages)
        return res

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
