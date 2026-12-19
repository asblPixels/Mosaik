# -*- coding: utf-8 -*-
"""Lecture de la source (disque, partition ou image) en lecture seule, tolérante aux secteurs illisibles."""

import os
import threading

from .config import SECTOR
from .plateforme import pread, device_size


class Source:
    """Disque, partition ou image, ouvert en lecture seule."""

    BLOCK = 1024 * 1024

    def __init__(self, path, on_bad=None):
        self.path = path
        self.gz = None
        if path.lower().endswith(".gz") and os.path.exists(path + ".idx"):
            from turbo.imager import GzImage          # image compressée par Mosaïk (accès direct)
            self.gz = GzImage(path)
            self.fd = None
            self.size = self.gz.size
        else:
            self.fd = os.open(path, os.O_RDONLY | getattr(os, "O_LARGEFILE", 0) | getattr(os, "O_BINARY", 0))
            self.size = device_size(self.fd, path)
        if self.size <= 0:
            raise ValueError("Source vide ou taille inconnue : " + path)
        self.on_bad = on_bad
        self._cache = {}
        self._order = []
        self._lock = threading.Lock()
        self.bad_sectors = 0
        self.bad_units = set()
        self.consec_bad = 0
        self.skip_left = 0

    def close(self):
        if self.gz:
            self.gz.close()
            return
        try:
            os.close(self.fd)
        except OSError:
            pass

    def _pread(self, n, off):
        if self.gz:
            return self.gz.read(off, n)
        return pread(self.fd, n, off)

    BAD_UNIT = 64 * 1024

    def _mark_bad(self, k):
        u = self.BAD_UNIT
        self.bad_units.add(k)
        self.bad_sectors += u // SECTOR
        if self.on_bad:
            self.on_bad(k * u, u)

    def _is_bad(self, off, n):
        u = self.BAD_UNIT
        return any(k in self.bad_units for k in range(off // u, (off + n - 1) // u + 1))

    def _raw(self, off, n):
        """Lit n octets. Zone illisible : remplie de zéros et mémorisée, sans
        relire secteur par secteur (sur un disque abîmé, chaque secteur
        défectueux peut bloquer plusieurs secondes)."""
        if not self.bad_units or not self._is_bad(off, n):
            try:
                b = self._pread(n, off)
                return b if len(b) == n else b + bytes(n - len(b))
            except OSError:
                pass
        u = self.BAD_UNIT
        out = bytearray()
        pos, end = off, off + n
        while pos < end:
            k = pos // u
            step = min((k + 1) * u, end) - pos
            b = None
            if k not in self.bad_units:
                if self.skip_left > 0:
                    # échecs en série : on saute sans lire (méthode ddrescue)
                    self.skip_left -= 1
                    self._mark_bad(k)
                else:
                    try:
                        b = self._pread(step, pos)
                        self.consec_bad = 0
                    except OSError:
                        self._mark_bad(k)
                        self.consec_bad += 1
                        if self.consec_bad >= 3:
                            self.skip_left = min(2 ** (self.consec_bad - 2), 1024)
            if not b:
                b = bytes(step)
            elif len(b) < step:
                b = b + bytes(step - len(b))
            out += b
            pos += step
        return bytes(out)

    def _block(self, idx):
        with self._lock:
            b = self._cache.get(idx)
            if b is not None:
                return b
        b = self._raw(idx * self.BLOCK, min(self.BLOCK, max(0, self.size - idx * self.BLOCK)))
        with self._lock:
            self._cache[idx] = b
            self._order.append(idx)
            if len(self._order) > 48:
                self._cache.pop(self._order.pop(0), None)
        return b

    def prime(self, off, data):
        """Place dans le cache les blocs de 1 Mio entièrement contenus dans `data` (lu à l'octet `off`) :
        la recherche par signature vient de les lire, les carveurs n'ont pas à les redemander au disque."""
        first = -(-off // self.BLOCK)
        fin = off + len(data)
        last = -(-fin // self.BLOCK) if fin >= self.size else fin // self.BLOCK   # dernier bloc, plus court
        with self._lock:
            for idx in range(first, last):
                rel = idx * self.BLOCK - off
                blk = data[rel:rel + self.BLOCK]
                if len(blk) < min(self.BLOCK, self.size - idx * self.BLOCK) or idx in self._cache:
                    continue
                self._cache[idx] = bytes(blk)
                self._order.append(idx)
                if len(self._order) > 48:
                    self._cache.pop(self._order.pop(0), None)

    def read_exact(self, off, n):
        """Lit exactement la plage demandée, sans le cache de blocs de 1 Mio : pour le contenu des
        fichiers exportés, lu une seule fois. Un petit fichier ne coûte plus un bloc entier.
        Même tolérance aux zones illisibles que read() (zéros, zone mémorisée)."""
        if off < 0 or n <= 0 or off >= self.size:
            return b""
        return self._raw(off, min(n, self.size - off))

    def read(self, off, n):
        if off < 0 or n <= 0 or off >= self.size:
            return b""
        n = min(n, self.size - off)
        if n > 8 * self.BLOCK:
            return self._raw(off, n)
        out = []
        while n > 0:
            idx, rel = divmod(off, self.BLOCK)
            blk = self._block(idx)
            piece = blk[rel:rel + n]
            if not piece:
                break
            out.append(piece)
            off += len(piece)
            n -= len(piece)
        return b"".join(out)
