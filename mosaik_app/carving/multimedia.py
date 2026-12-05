# -*- coding: utf-8 -*-
"""Carveurs audio et vidéo : RIFF (WAV/AVI/WEBP), MP4/MOV, MP3, Ogg, FLAC, ASF, FLV, MKV, AIFF.

Méthodes de Carvers (classe assemblée dans carving/__init__.py) : chaque méthode
reçoit une position sur le disque et renvoie un Carved ou None."""

import struct

from .fragments import Carved
from .octets import u32be, u32le


class MultimediaCarvers:
    """Carveurs audio et vidéo"""

    # ── RIFF : WAV / AVI / WEBP ─────────────────────────────────────────────
    def riff(self, off):
        h = self.src.read(off, 12)
        if len(h) < 12 or h[:4] != b"RIFF":
            return None
        size, kind = u32le(h, 4) + 8, h[8:12]
        ext = {b"WAVE": "wav", b"AVI ": "avi", b"WEBP": "webp"}.get(kind)
        if not ext or size < 44:
            return None
        sub = self.src.read(off + 12, 4)
        if not sub.isalnum() and sub not in (b"fmt ", b"LIST", b"VP8 ", b"VP8L", b"VP8X", b"JUNK"):
            return None
        return Carved(ext, [(off, size)], "complet")

    # ── MP4 / MOV / M4A / HEIC / 3GP : structure en « boîtes » ──────────────
    BOXES = {b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"uuid", b"pdin", b"moof",
             b"mfra", b"meta", b"styp", b"sidx", b"pnot", b"udta", b"junk", b"iinf", b"iloc"}

    def mp4(self, off):
        s = self.src
        h = s.read(off, 12)
        if len(h) < 12 or h[4:8] != b"ftyp":
            return None
        brand = h[8:12]
        ext = "mp4"
        if brand == b"qt  ": ext = "mov"
        elif brand in (b"M4A ", b"M4B "): ext = "m4a"
        elif brand in (b"heic", b"heix", b"mif1", b"msf1", b"hevc", b"hevx", b"heim", b"heis"): ext = "heic"
        elif brand.startswith(b"3g"): ext = "3gp"
        elif brand == b"crx ": ext = "cr3"
        elif brand in (b"avif", b"avis"): ext = "avif"
        elif brand == b"M4V ": ext = "m4v"
        p, seen, moov = off, set(), None
        while True:
            b = s.read(p, 16)
            if len(b) < 8:
                break
            size, t = u32be(b), b[4:8]
            if t not in self.BOXES:
                break
            if t == b"moov" and moov is None:
                moov = (p, min(u32be(b), 1024 * 1024))
            if size == 1:
                if len(b) < 16:
                    break
                size = struct.unpack_from(">Q", b, 8)[0]
            elif size == 0:
                size = s.size - p
            if size < 8 or p + size > s.size:
                return Carved(ext, [(off, s.size - off)], "partiel") if b"mdat" in seen else None
            seen.add(t)
            p += size
        if b"moov" in seen or b"mdat" in seen or ext in ("heic", "avif"):
            st = "complet" if (b"moov" in seen and b"mdat" in seen) or ext in ("heic", "avif") else "partiel"
            note = ""
            if moov and ext in ("mp4", "mov", "m4v"):       # caméras d'action et drones : repérés dans la boîte moov
                meta = s.read(moov[0], moov[1])
                if b"GoPro" in meta or b"GOPRO" in meta:
                    note = "GoPro"
                    if brand == b"avc1":
                        ext, note = "lrv", "GoPro : version basse résolution (LRV)"
                elif b"DJI" in meta or b"dji" in meta:
                    note = "DJI (drone / caméra)"
            return Carved(ext, [(off, p - off)], st, note)
        return None

    # ── MP3 avec étiquette ID3 ──────────────────────────────────────────────
    BR = {1: [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
          2: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160]}
    SR = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}

    def mp3(self, off):
        s = self.src
        h = s.read(off, 10)
        if len(h) < 10 or h[:3] != b"ID3" or h[3] > 4 or any(x & 0x80 for x in h[6:10]):
            return None
        tag = (h[6] << 21) | (h[7] << 14) | (h[8] << 7) | h[9]
        p = off + 10 + tag + (10 if h[5] & 0x10 else 0)
        frames, limit = 0, off + 64 * 1024 * 1024
        while p < limit:
            f = s.read(p, 4)
            if len(f) < 4 or f[0] != 0xff or (f[1] & 0xe0) != 0xe0:
                if f[:1] == b"\x00" and frames:
                    z = s.read(p, 4096).lstrip(b"\x00")   # remplissage éventuel
                    if z[:2] and z[0] == 0xff:
                        p += 4096 - len(z)
                        continue
                break
            ver, layer = (f[1] >> 3) & 3, (f[1] >> 1) & 3
            bri, sri, pad = f[2] >> 4, (f[2] >> 2) & 3, (f[2] >> 1) & 1
            if ver == 1 or layer != 1 or bri in (0, 15) or sri == 3:
                break
            br = self.BR[1 if ver == 3 else 2][bri] * 1000
            sr = self.SR[ver][sri]
            ln = (144 if ver == 3 else 72) * br // sr + pad
            if ln < 24:
                break
            p += ln
            frames += 1
        if frames < 10:
            return None
        if s.read(p, 3) == b"TAG":
            p += 128
        return Carved("mp3", [(off, p - off)], "complet")

    # ── Ogg (Vorbis, Opus, Theora) ──────────────────────────────────────────
    def ogg(self, off):
        s = self.src
        p, live, pages, ext = off, set(), 0, "ogg"
        limit = off + 4 * 1024 ** 3
        while p < limit:
            h = s.read(p, 27)
            if len(h) < 27 or h[:5] != b"OggS\x00":
                break
            htype, serial, nseg = h[5], u32le(h, 14), h[26]
            seg = s.read(p + 27, nseg)
            if len(seg) < nseg:
                break
            if pages == 0:
                if not htype & 2:
                    return None
                body = s.read(p + 27 + nseg, 8)
                ext = "opus" if body.startswith(b"OpusHead") else "ogv" if body[1:7] == b"theora" else "ogg"
            if htype & 2:
                live.add(serial)
            elif serial not in live:
                break
            p += 27 + nseg + sum(seg)
            pages += 1
            if htype & 4:
                live.discard(serial)
                if not live:
                    return Carved(ext, [(off, p - off)], "complet")
        return Carved(ext, [(off, p - off)], "partiel") if pages > 4 else None

    # ── FLAC ────────────────────────────────────────────────────────────────
    @staticmethod
    def _crc8(b):
        c = 0
        for x in b:
            c ^= x
            for _ in range(8):
                c = ((c << 1) ^ 0x07) & 0xFF if c & 0x80 else (c << 1) & 0xFF
        return c

    def _flac_frame(self, b, p, info):
        """Longueur d'en-tête et nombre d'échantillons d'une trame FLAC à b[p:], sinon None."""
        if p + 16 > len(b) or b[p] != 0xFF or (b[p + 1] & 0xFE) != 0xF8:
            return None
        bs, sr = b[p + 2] >> 4, b[p + 2] & 15
        if bs == 0 or sr == 15 or (b[p + 3] >> 4) > 10 or b[p + 3] & 1:
            return None
        q = p + 4
        c = b[q]
        n = 0 if c < 0x80 else 1 if c >= 0xC0 and c < 0xE0 else 2 if c < 0xF0 else 3 if c < 0xF8 else \
            4 if c < 0xFC else 5 if c < 0xFE else 6 if c == 0xFE else -1
        if n < 0 or (0x80 <= c < 0xC0):
            return None
        q += 1 + n
        if bs == 6:
            samples = b[q] + 1
            q += 1
        elif bs == 7:
            samples = (b[q] << 8 | b[q + 1]) + 1
            q += 2
        elif bs == 1:
            samples = 192
        elif bs <= 5:
            samples = 576 << (bs - 2)
        else:
            samples = 256 << (bs - 8)
        q += 1 if sr == 12 else 2 if sr in (13, 14) else 0
        if q >= len(b) or self._crc8(b[p:q]) != b[q]:
            return None
        return q + 1 - p, samples

    _CRC16 = None

    def _flac_last(self, buf, start):
        """Fin de la dernière trame : position où le CRC-16 (polynôme 0x8005) des octets
        précédents est égal aux deux octets suivants."""
        t = MultimediaCarvers._CRC16
        if t is None:
            t = []
            for i in range(256):
                c = i << 8
                for _ in range(8):
                    c = ((c << 1) ^ 0x8005) & 0xFFFF if c & 0x8000 else (c << 1) & 0xFFFF
                t.append(c)
            MultimediaCarvers._CRC16 = t
        c = 0
        for i in range(len(buf) - 2):
            c = ((c << 8) & 0xFFFF) ^ t[(c >> 8) ^ buf[i]]
            if i + 1 > start and c == (buf[i + 1] << 8 | buf[i + 2]):
                return i + 3
        return None

    def flac(self, off):
        s = self.src
        if s.read(off, 4) != b"fLaC":
            return None
        p, info, last = off + 4, None, False
        while not last:
            h = s.read(p, 4)
            if len(h) < 4:
                return None
            last, typ, ln = bool(h[0] & 0x80), h[0] & 0x7F, int.from_bytes(h[1:4], "big")
            if typ == 0:
                d = s.read(p + 4, 34)
                if len(d) < 34:
                    return None
                info = {"min": int.from_bytes(d[4:7], "big"), "max": int.from_bytes(d[7:10], "big") or 65536,
                        "total": int.from_bytes(d[13:18], "big") & 0xFFFFFFFFF}
            elif typ == 127 or (info is None and typ != 0):
                return None
            p += 4 + ln
            if p - off > 64 * 1024 * 1024:
                return None
        done, frame_at, limit = 0, p, off + 2 * 1024 ** 3
        maxf = max(info["max"], 4096)
        while frame_at < limit:
            buf = s.read(frame_at, maxf + 32)
            r = self._flac_frame(buf, 0, info)
            if not r:
                break
            done += r[1]
            # trame suivante : prochaine synchronisation dont l'en-tête est valide (CRC-8)
            i = buf.find(b"\xff", max(r[0], info["min"] or 1))
            nxt = None
            while i != -1 and i < len(buf) - 16:
                if (buf[i + 1] & 0xFE) == 0xF8 and self._flac_frame(buf, i, info):
                    nxt = i
                    break
                i = buf.find(b"\xff", i + 1)
            if nxt is None or (info["total"] and done >= info["total"]):
                ln = self._flac_last(buf, r[0])
                st = "complet" if ln and info["total"] and done >= info["total"] else "partiel"
                return Carved("flac", [(off, frame_at + (ln or (nxt or len(buf.rstrip(b"\0")))) - off)], st)
            frame_at += nxt
        return Carved("flac", [(off, frame_at - off)], "partiel") if done else None

    # ── WMV / WMA (ASF) ─────────────────────────────────────────────────────
    ASF_HEADER = b"\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9\x00\xaa\x00\x62\xce\x6c"
    ASF_FILEPROP = b"\xa1\xdc\xab\x8c\x47\xa9\xcf\x11\x8e\xe4\x00\xc0\x0c\x20\x53\x65"
    ASF_VIDEO = b"\xc0\xef\x19\xbc\x4d\x5b\xcf\x11\xa8\xfd\x00\x80\x5f\x5c\x44\x2b"

    def asf(self, off):
        s = self.src
        h = s.read(off, 30)
        if len(h) < 30 or h[:16] != self.ASF_HEADER:
            return None
        hsize = struct.unpack_from("<Q", h, 16)[0]
        if not 30 < hsize < 64 * 1024 * 1024:
            return None
        hdr = s.read(off, hsize)
        i = hdr.find(self.ASF_FILEPROP)
        if i < 0 or i + 48 > len(hdr):
            return None
        size = struct.unpack_from("<Q", hdr, i + 40)[0]
        if size < hsize or size > 64 * 1024 ** 3:
            return None
        return Carved("wmv" if self.ASF_VIDEO in hdr else "wma", [(off, size)], "complet")

    # ── FLV ─────────────────────────────────────────────────────────────────
    def flv(self, off):
        s = self.src
        h = s.read(off, 13)
        if len(h) < 13 or h[:4] != b"FLV\x01" or h[4] & 0xFA or u32be(h, 5) != 9:
            return None
        p, tags, limit = off + 13, 0, off + 16 * 1024 ** 3
        while p < limit:
            t = s.read(p, 11)
            if len(t) < 11 or t[0] & 0x1F not in (8, 9, 18) or t[8:11] != b"\0\0\0":
                break
            n = int.from_bytes(t[1:4], "big")
            prev = s.read(p + 11 + n, 4)
            if len(prev) < 4 or u32be(prev) != n + 11:
                break
            p += 15 + n
            tags += 1
        return Carved("flv", [(off, p - off)], "complet") if tags >= 2 else None

    # ── MKV / WebM (EBML) ───────────────────────────────────────────────────
    @staticmethod
    def _ebml(b, p, is_id=False):
        if p >= len(b) or b[p] == 0:
            return None, p
        n = 1
        while not b[p] & (0x80 >> (n - 1)):
            n += 1
        if p + n > len(b):
            return None, p
        v = int.from_bytes(b[p:p + n], "big")
        if not is_id:
            v &= (1 << (7 * n)) - 1
            if v == (1 << (7 * n)) - 1:
                v = -1                      # taille inconnue
        return v, p + n

    MKV_L1 = {0x114D9B74, 0x1549A966, 0x1654AE6B, 0x1F43B675, 0x1C53BB6B, 0x1941A469, 0x1043A770, 0x1254C367,
              0xEC, 0xBF}

    def mkv(self, off):
        s = self.src
        h = s.read(off, 64)
        if h[:4] != b"\x1a\x45\xdf\xa3":
            return None
        hs, q = self._ebml(h, 4)
        if hs is None or hs < 0 or hs > 60:
            return None
        hdr = h[q:q + hs]
        ext = "webm" if b"webm" in hdr else ("mkv" if b"matroska" in hdr else None)
        if not ext:
            return None
        p = off + q + hs
        b = s.read(p, 16)
        sid, r = self._ebml(b, 0, True)
        if sid != 0x18538067:
            return None
        size, r = self._ebml(b, r)
        if size is None:
            return None
        start = p + r
        if size >= 0:
            if start + size > s.size:
                return Carved(ext, [(off, s.size - off)], "partiel")
            return Carved(ext, [(off, start + size - off)], "complet")
        p, limit = start, off + 64 * 1024 ** 3          # taille inconnue : on parcourt les éléments
        while p < limit:
            b = s.read(p, 16)
            eid, r = self._ebml(b, 0, True)
            if eid not in self.MKV_L1:
                break
            n, r = self._ebml(b, r)
            if n is None or n < 0:
                break
            p += r + n
        return Carved(ext, [(off, p - off)], "complet" if p > start else "partiel")

    # ── AIFF ────────────────────────────────────────────────────────────────
    def aiff(self, off):
        h = self.src.read(off, 16)
        if len(h) < 16 or h[:4] != b"FORM" or h[8:12] not in (b"AIFF", b"AIFC"):
            return None
        size = u32be(h, 4) + 8
        if size < 64 or h[12:16] not in (b"COMM", b"FVER", b"NAME", b"AUTH", b"(c) ", b"ANNO", b"SSND", b"ID3 "):
            return None
        return Carved("aiff", [(off, size)], "complet")
