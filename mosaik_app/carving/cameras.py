# -*- coding: utf-8 -*-
"""Carveurs des caméras, drones, dictaphones et appareils photo : MTS/M2TS/TS (AVCHD), MPEG-PS (MPG/VOB),
QuickTime sans « ftyp », RAW Sigma (X3F) et Minolta (MRW), AMR, MIDI, MP3 sans étiquette ID3.

Méthodes de Carvers (classe assemblée dans carving/__init__.py) : chaque méthode
reçoit une position sur le disque et renvoie un Carved ou None."""

import struct

from .fragments import Carved, fin_estimee
from .octets import u16be, u32be, u32le


class CamerasCarvers:
    """Carveurs des caméras, drones, dictaphones et appareils photo"""

    # ── MTS / M2TS (AVCHD) et TS : paquets de 192 (avec horodatage) ou 188 octets ──
    def mts(self, off):
        s = self.src
        h = s.read(off, 16 * 192 + 8)
        if len(h) < 16 * 188:
            return None
        stride = base = 0
        for st, bs in ((192, 4), (188, 0)):
            if len(h) >= bs + 15 * st + 1 and h[bs::st][:16] == b"\x47" * 16:
                stride, base = st, bs
                break
        if not stride or h[base + 1] & 0x80:       # drapeau d'erreur de transport sur le 1er paquet
            return None
        p, packets, limit = off, 0, off + 64 * 1024 ** 3
        step = stride * 4096
        while p < limit:
            if self.stop and self.stop():
                return None
            blk = s.read(p, step)
            n = len(blk) // stride
            if not n:
                break
            marks = blk[base:n * stride:stride]
            good = n if marks == b"\x47" * n else next((i for i, c in enumerate(marks) if c != 0x47), n)
            packets += good
            p += good * stride
            if good < n or len(blk) < step:
                break
        if packets < 64:
            return None
        ext = "mts" if stride == 192 else "ts"
        return Carved(ext, [(off, p - off)], "complet", "fin repérée à la perte de synchronisation")

    # ── MPEG-PS : .MPG de caméscope, VOB de DVD ─────────────────────────────
    def mpg(self, off):
        s = self.src
        p, packs, limit, ended = off, 0, off + 16 * 1024 ** 3, False
        while p < limit:
            if self.stop and self.stop():
                return None
            b = s.read(p, 16)
            if len(b) < 6 or b[:3] != b"\x00\x00\x01":
                break
            code = b[3]
            if code == 0xBA:
                if len(b) < 14:
                    break
                if b[4] & 0xC0 == 0x40:
                    ln = 14 + (b[13] & 7)
                elif b[4] & 0xF0 == 0x20:
                    ln = 12
                else:
                    break
                packs += 1
            elif code == 0xB9:
                p += 4
                ended = True
                break
            elif code >= 0xBB:
                ln = u16be(b, 4) + 6
                if ln <= 6:
                    break
            else:
                break
            p += ln
        if packs < 3 or p - off < 4096 or s.read(off, 4) != b"\x00\x00\x01\xba":
            return None
        return Carved("mpg", [(off, p - off)], "complet" if ended else "partiel",
                      "" if ended else "code de fin absent")

    # ── QuickTime / MOV ancien, sans boîte « ftyp » ─────────────────────────
    def mov(self, off):
        s = self.src
        p, seen, cut = off, [], False
        while True:
            b = s.read(p, 16)
            if len(b) < 8:
                break
            size, t = u32be(b), b[4:8]
            if t not in self.BOXES or t == b"ftyp":
                break
            if size == 1 and len(b) >= 16:
                size = struct.unpack_from(">Q", b, 8)[0]
            elif size == 0:
                size = s.size - p
            if size < 8:
                break
            seen.append(t)
            if p + size > s.size:           # coupé par la fin du support
                p, cut = s.size, True
                break
            p += size
        if b"moov" not in seen or b"mdat" not in seen:
            return None
        return Carved("mov", [(off, p - off)], "partiel" if cut else "complet")

    # ── X3F (Sigma / Foveon) : le répertoire est en fin de fichier ──────────
    def x3f(self, off):
        s = self.src
        h = s.read(off, 28)
        if len(h) < 28 or h[:4] != b"FOVb" or not 1 <= u32le(h, 4) >> 16 <= 4:
            return None
        p, limit = off + 28, off + 256 * 1024 * 1024
        while p < limit:
            if self.stop and self.stop():
                return None
            blk = s.read(p, 4 * 1024 * 1024 + 16)
            if len(blk) < 16:
                break
            i = blk.find(b"SECd")
            while i != -1:
                pos = p + i
                d = s.read(pos, 12)
                n = u32le(d, 8) if len(d) == 12 else 0
                if 1 <= n <= 64 and 1 <= u32le(d, 4) >> 16 <= 4:
                    tail = s.read(pos + 12 + 12 * n, 4)
                    if len(tail) == 4 and u32le(tail) == pos - off:
                        ents = s.read(pos + 12, 12 * n)
                        ok = all(u32le(ents, k * 12) + u32le(ents, k * 12 + 4) <= pos - off for k in range(n))
                        if ok and any(ents[k * 12 + 8:k * 12 + 12] in (b"IMAG", b"IMA2", b"PROP", b"CAMF")
                                      for k in range(n)):
                            return Carved("x3f", [(off, pos + 12 + 12 * n + 4 - off)], "complet")
                i = blk.find(b"SECd", i + 1)
            if len(blk) < 4 * 1024 * 1024:
                break
            p += 4 * 1024 * 1024
        return Carved("x3f", [(off, fin_estimee(s, off + 28) - off)], "partiel", "répertoire de fin introuvable")

    # ── MRW (Minolta / Konica Minolta) ──────────────────────────────────────
    def mrw(self, off):
        s = self.src
        h = s.read(off, 8)
        if len(h) < 8 or h[:4] != b"\x00MRM":
            return None
        data_at = u32be(h, 4)
        if not 16 <= data_at <= 65536:
            return None
        blocks = s.read(off + 8, data_at)
        q, prd = 0, None
        while q + 8 <= len(blocks):
            t, ln = blocks[q:q + 4], u32be(blocks, q + 4)
            if t[:1] != b"\x00" or not t[1:].isalpha() or q + 8 + ln > len(blocks):
                break
            if t == b"\x00PRD":
                prd = blocks[q + 8:q + 8 + ln]
            q += 8 + ln
        h_ = w_ = 0
        if prd is not None and len(prd) >= 19:
            h_, w_ = u16be(prd, 8), u16be(prd, 10)
        if q != data_at or not 64 <= h_ <= 20000 or not 64 <= w_ <= 20000:
            if not q:
                return None
            return Carved("mrw", [(off, fin_estimee(s, off + 8) - off)], "partiel", "en-tête abîmé : taille estimée")
        bits = prd[16]
        raw = h_ * w_ * 3 // 2 if (bits == 12 and prd[18] == 89) else h_ * w_ * 2
        end = 8 + data_at + raw
        if off + end > s.size:
            return Carved("mrw", [(off, s.size - off)], "partiel", "image brute tronquée")
        return Carved("mrw", [(off, end)], "complet", "taille de l'image brute calculée d'après l'en-tête")

    # ── AMR (dictaphone, messages vocaux de téléphone) ──────────────────────
    AMR_NB = [13, 14, 16, 18, 20, 21, 27, 32, 6, 1, 1, 1, 0, 0, 0, 1]
    AMR_WB = [18, 24, 33, 37, 41, 47, 51, 59, 61, 6, 1, 1, 0, 0, 1, 1]

    def amr(self, off):
        s = self.src
        h = s.read(off, 9)
        if h[:6] == b"#!AMR\n":
            table, p = self.AMR_NB, off + 6
        elif h[:9] == b"#!AMR-WB\n":
            table, p = self.AMR_WB, off + 9
        else:
            return None
        frames, limit, done = 0, off + 256 * 1024 * 1024, False
        while p < limit and not done:
            blk = s.read(p, 65536)
            if not blk:
                break
            i = 0
            while i < len(blk):
                b = blk[i]
                ln = table[(b >> 3) & 15]
                if b & 0x87 != 0x04 or not ln:
                    done = True
                    break
                if i + ln > len(blk):
                    break
                i += ln
                frames += 1
            p += i
            if i == 0 and not done:
                break
        if frames < 50:
            return Carved("amr", [(off, p - off)], "partiel", "enregistrement très court ou abîmé") if frames else None
        return Carved("amr", [(off, p - off)], "complet", "fin repérée au premier octet qui n'est plus une trame AMR")

    # ── MIDI : en-tête puis pistes « MTrk » de longueur connue ──────────────
    def midi(self, off):
        s = self.src
        h = s.read(off, 14)
        if len(h) < 14 or h[:8] != b"MThd\x00\x00\x00\x06" or u16be(h, 8) > 2 or not 1 <= u16be(h, 10) <= 256:
            return None
        p, tracks = off + 14, 0
        while tracks < u16be(h, 10):
            t = s.read(p, 8)
            if len(t) < 8 or t[:4] != b"MTrk" or u32be(t, 4) > 16 * 1024 * 1024:
                break
            p += 8 + u32be(t, 4)
            tracks += 1
        if not tracks:
            return None
        if p > s.size:
            return Carved("mid", [(off, s.size - off)], "partiel")
        return Carved("mid", [(off, p - off)], "complet" if tracks == u16be(h, 10) else "partiel")

    # ── MP3 sans étiquette ID3 : suite de trames cohérentes ─────────────────
    def mpa(self, off):
        s = self.src
        f = s.read(off, 4)
        if len(f) < 4 or f[0] != 0xFF or f[1] & 0xF6 != 0xF2:
            return None
        ref = (f[1] >> 3 & 3, f[2] >> 2 & 3)
        p, frames, limit = off, 0, off + 64 * 1024 * 1024
        while p < limit:
            blk = s.read(p, 262144)
            i = 0
            while i + 4 <= len(blk):
                f = blk[i:i + 4]
                if f[0] != 0xFF or f[1] & 0xF6 != 0xF2:
                    break
                ver, bri, sri, pad = f[1] >> 3 & 3, f[2] >> 4, f[2] >> 2 & 3, f[2] >> 1 & 1
                if ver == 1 or bri in (0, 15) or sri == 3 or (ver, sri) != ref:
                    break
                br = self.BR[1 if ver == 3 else 2][bri] * 1000
                ln = (144 if ver == 3 else 72) * br // self.SR[ver][sri] + pad
                if ln < 24:
                    break
                i += ln
                frames += 1
            if i + 4 > len(blk) and len(blk) >= 262144:
                p += i
                continue
            p += min(i, len(blk))
            break
        if frames < 100:
            return None
        if s.read(p, 3) == b"TAG":
            p += 128
        return Carved("mp3", [(off, p - off)], "complet", "sans étiquette ID3 : début au premier octet de trame")
