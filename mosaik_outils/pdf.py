"""Générateur PDF minimal (bibliothèque standard) : texte, tableaux simples, images PNG et JPEG.

Polices standard Helvetica / Helvetica-Bold en WinAnsiEncoding (accents français).
PNG : non entrelacé ; flux IDAT repris tel quel (FlateDecode + prédicteur PNG) ou,
avec canal alpha, décodé puis réencodé en FlateDecode avec masque /SMask.
Aucune date variable : mêmes entrées, mêmes octets.
"""
import struct
import zlib

W, H, M = 595.0, 842.0, 50.0          # A4 en points, marge


def _esc(s):
    b = str(s).encode("cp1252", "replace")
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _wrap(text, size, width):
    """Découpe approximative (Helvetica ≈ 0,52 em par caractère)."""
    n = max(8, int(width / (size * 0.52)))
    lines = []
    for para in str(text).split("\n"):
        line = ""
        for word in para.split(" "):
            while len(word) > n:
                if line:
                    lines.append(line)
                    line = ""
                lines.append(word[:n])
                word = word[n:]
            if line and len(line) + 1 + len(word) > n:
                lines.append(line)
                line = word
            else:
                line = (line + " " + word) if line else word
        lines.append(line)
    return lines


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else b if pb <= pc else c


def _unfilter(raw, w, bpp):
    stride, out, prev, i = w * bpp, bytearray(), bytearray(w * bpp), 0
    while i < len(raw):
        ft, line = raw[i], bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b, c = prev[x], prev[x - bpp] if x >= bpp else 0
            line[x] = (line[x] + (0, a, b, (a + b) >> 1, _paeth(a, b, c))[ft]) & 255
        out += line
        prev = line
    return bytes(out)


def png(data):
    """PNG → dictionnaire d'image PDF (+ masque alpha éventuel)."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("fichier PNG attendu")
    pos, idat, plte = 8, bytearray(), None
    w = h = 0
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, ctype, _, _, inter = struct.unpack(">IIBBBBB", body)
        elif kind == b"PLTE":
            plte = body
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    if not w or not h or w * h > 16_000_000:
        raise ValueError("Dimensions PNG hors limites")
    if inter:
        raise ValueError("PNG entrelacé non pris en charge : réenregistrez-le sans entrelacement")
    if ctype in (0, 2, 3):
        colors = {0: 1, 2: 3, 3: 1}[ctype]
        cs = {0: "/DeviceGray", 2: "/DeviceRGB"}.get(ctype) or \
            "[/Indexed /DeviceRGB %d <%s>]" % (len(plte) // 3 - 1, plte.hex())
        parms = "<< /Predictor 15 /Colors %d /BitsPerComponent %d /Columns %d >>" % (colors, depth, w)
        return {"w": w, "h": h, "cs": cs, "bpc": depth, "filter": "/FlateDecode", "parms": parms, "data": idat}
    if depth != 8 or ctype not in (4, 6):
        raise ValueError("PNG non pris en charge (profondeur 8 bits attendue)")
    n = 2 if ctype == 4 else 4
    attendu = h * (1 + w * n)
    flux = zlib.decompressobj()
    raw = flux.decompress(idat, attendu + 1)
    if len(raw) != attendu or not flux.eof:
        raise ValueError("Longueur PNG incohérente")
    px = _unfilter(raw, w, n)
    color = bytearray(px)
    del color[n - 1::n]
    alpha = px[n - 1::n]
    mask = {"w": w, "h": h, "cs": "/DeviceGray", "bpc": 8, "filter": "/FlateDecode", "data": zlib.compress(alpha)}
    return {"w": w, "h": h, "cs": "/DeviceGray" if n == 2 else "/DeviceRGB", "bpc": 8,
            "filter": "/FlateDecode", "data": zlib.compress(color), "smask": mask}


def jpeg(data):
    """JPEG → image PDF en DCTDecode (copie directe)."""
    if data[:2] != b"\xff\xd8":
        raise ValueError("fichier JPEG attendu")
    pos = 2
    while pos < len(data) - 9:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
            pos += 1 if marker == 0xFF else 2
            continue
        n = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w, comps = struct.unpack(">HHB", data[pos + 5:pos + 10])
            cs = {1: "/DeviceGray", 3: "/DeviceRGB", 4: "/DeviceCMYK"}[comps]
            return {"w": w, "h": h, "cs": cs, "bpc": 8, "filter": "/DCTDecode", "data": data,
                    "decode": "[1 0 1 0 1 0 1 0]" if comps == 4 else None}
        pos += 2 + n
    raise ValueError("JPEG illisible")


def image(path):
    with open(path, "rb") as f:
        data = f.read((32 << 20) + 1)
    if len(data) > 32 << 20:
        raise ValueError("Image trop volumineuse")
    return png(data) if data[:4] == b"\x89PNG" else jpeg(data)


class Doc:
    """Mise en page en flux : title(), text(), table(), img(), puis bytes()."""

    def __init__(self):
        self.pages, self.images, self.ops, self.y = [], [], [], H - M

    def _page(self):
        if self.ops:
            self.pages.append(self.ops)
        self.ops, self.y = [], H - M

    def _need(self, h):
        if self.y - h < M:
            self._page()

    def _line(self, x, y, s, size, bold=False):
        self.ops.append(b"BT /F%d %g Tf %.2f %.2f Td (%s) Tj ET" % (2 if bold else 1, size, x, y, _esc(s)))

    def text(self, s, size=10, bold=False, gap=4):
        for line in _wrap(s, size, W - 2 * M):
            self._need(size + 2)
            self.y -= size + 2
            self._line(M, self.y, line, size, bold)
        self.y -= gap

    def title(self, s, size=13):
        self.y -= 6
        self.text(s, size, True)

    def table(self, rows, col=170.0, size=9):
        """Tableau à deux colonnes (libellé, valeur) avec bordures."""
        for label, value in rows:
            left = _wrap(label, size, col - 8)
            right = _wrap(value if value not in (None, "") else "-", size, W - 2 * M - col - 8)
            h = max(len(left), len(right)) * (size + 2) + 6
            self._need(h)
            top = self.y
            self.ops.append(b"0.6 G 0.5 w %.2f %.2f %.2f %.2f re S %.2f %.2f m %.2f %.2f l S 0 G" % (
                M, top - h, W - 2 * M, h, M + col, top, M + col, top - h))
            for i, ln in enumerate(left):
                self._line(M + 4, top - 3 - (i + 1) * (size + 2) + 2, ln, size, True)
            for i, ln in enumerate(right):
                self._line(M + col + 4, top - 3 - (i + 1) * (size + 2) + 2, ln, size)
            self.y = top - h
        self.y -= 6

    def img(self, im, max_w=200.0, max_h=150.0, x=None, advance=True):
        k = min(max_w / im["w"], max_h / im["h"])
        w, h = im["w"] * k, im["h"] * k
        if advance:
            self._need(h + 4)
        self.images.append(im)
        self.ops.append(b"q %.2f 0 0 %.2f %.2f %.2f cm /Im%d Do Q" % (
            w, h, M if x is None else x, self.y - h, len(self.images)))
        if advance:
            self.y -= h + 8
        return h

    def bytes(self):
        self._page()
        objs = []                                  # objs[i] = corps de l'objet i + 1

        def add(body):
            objs.append(body)
            return len(objs)

        def stream(d, raw):
            return b"<< " + d + b" /Length %d >>\nstream\n" % len(raw) + raw + b"\nendstream"

        add(b"<< /Type /Catalog /Pages 2 0 R >>")
        add(None)
        f1 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        f2 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        xo = []
        for im in self.images:
            def head(i):
                d = "/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s /BitsPerComponent %d " \
                    "/Filter %s" % (i["w"], i["h"], i["cs"], i["bpc"], i["filter"])
                if i.get("parms"):
                    d += " /DecodeParms " + i["parms"]
                if i.get("decode"):
                    d += " /Decode " + i["decode"]
                return d.encode()
            extra = b""
            if im.get("smask"):
                extra = b" /SMask %d 0 R" % add(stream(head(im["smask"]), im["smask"]["data"]))
            xo.append(add(stream(head(im) + extra, im["data"])))
        res = b"<< /Font << /F1 %d 0 R /F2 %d 0 R >> /XObject << %s >> >>" % (
            f1, f2, b" ".join(b"/Im%d %d 0 R" % (i + 1, n) for i, n in enumerate(xo)))
        kids = []
        for n, ops in enumerate(self.pages):
            ops = ops + [b"BT /F1 8 Tf %.2f 25 Td (Page %d / %d) Tj ET" % (W / 2 - 20, n + 1, len(self.pages))]
            c = add(stream(b"", b"\n".join(ops)))
            kids.append(add(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Resources %s /Contents %d 0 R >>"
                            % (W, H, res, c)))
        objs[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % k for k in kids), len(kids))
        out, offs = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), []
        for i, body in enumerate(objs):
            offs.append(len(out))
            out += b"%d 0 obj\n" % (i + 1) + body + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        out += b"".join(b"%010d 00000 n \n" % o for o in offs)
        out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
        return bytes(out)
