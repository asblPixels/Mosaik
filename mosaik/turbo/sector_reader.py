"""Lecture bit-à-bit / secteur par secteur avec fichier .map de reprise.

Format .map compatible ddrescue :
  ``+`` lu, ``-`` secteur HS, ``/`` à lire (``?`` et ``*`` sont relus comme ``/``).
Bornes ``offset_start`` / ``offset_end`` (décimal, 0x hexadécimal, suffixes K/M/G),
taille de secteur 512 / 4096 / 65536, ``retries`` par secteur, saut des secteurs
HS, reprise après coupure, et extension de plage sur reprise (bugfix conservé :
les zones non couvertes par l'ancien .map sont ajoutées en ``/`` sans écraser
les segments ``+`` et ``-`` déjà enregistrés).
"""
import datetime
import os
import re
import time

DONE, BAD, TODO = "+", "-", "/"
SECTOR_SIZES = (512, 4096, 65536)
_SUFFIX = {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30, "t": 1 << 40}


def parse_offset(value):
    """'4096', '0x1000', '4K', '2M', '0x10s' (secteurs non gérés) -> entier."""
    if value is None or value == "":
        return None
    if isinstance(value, int):
        return value
    s = str(value).strip().lower().replace("_", "")
    m = re.match(r"^(0x[0-9a-f]+|\d+)\s*([kmgt]?)i?b?$", s)
    if not m:
        raise ValueError("offset invalide : %r" % value)
    base = int(m.group(1), 16) if m.group(1).startswith("0x") else int(m.group(1))
    return base * _SUFFIX[m.group(2)]


def source_size(path):
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        return os.lseek(fd, 0, os.SEEK_END)
    finally:
        os.close(fd)


class SectorMap:
    def __init__(self, path, offset_start, offset_end):
        self.path = path
        self.start = offset_start
        self.end = offset_end
        self.segments = [[offset_start, offset_end - offset_start, TODO]] if offset_end > offset_start else []
        self.current_pos = offset_start
        if path and os.path.exists(path):
            self._load_existing()

    # ── lecture d'un .map existant (reprise) ──
    def _load_existing(self):
        old = []
        with open(self.path, encoding="utf-8", errors="replace") as f:
            status_line_seen = False
            for ln in f:
                ln = ln.strip()
                if not ln or ln.startswith("#"):
                    continue
                parts = ln.split()
                if not status_line_seen:          # ligne « current_pos current_status [pass] »
                    status_line_seen = True
                    try:
                        self.current_pos = int(parts[0], 0)
                    except ValueError:
                        pass
                    continue
                if len(parts) < 3:
                    continue
                pos, size, st = int(parts[0], 0), int(parts[1], 0), parts[2]
                st = st if st in (DONE, BAD) else TODO
                old.append((pos, size, st))
        # On repart d'une plage vierge « / » puis on y réapplique l'historique :
        # toute zone élargie (offset_end plus grand) reste donc à lire.
        self.segments = [[self.start, self.end - self.start, TODO]] if self.end > self.start else []
        for pos, size, st in old:
            a, b = max(pos, self.start), min(pos + size, self.end)
            if b > a and st != TODO:
                self.set(a, b - a, st)

    # ── modification ──
    def set(self, pos, size, status):
        if size <= 0:
            return
        a, b = pos, pos + size
        out = []
        for s, n, st in self.segments:
            e = s + n
            if e <= a or s >= b:
                out.append([s, n, st])
                continue
            if s < a:
                out.append([s, a - s, st])
            out.append([max(s, a), min(e, b) - max(s, a), status])
            if e > b:
                out.append([b, e - b, st])
        merged = []
        for seg in out:
            if merged and merged[-1][2] == seg[2] and merged[-1][0] + merged[-1][1] == seg[0]:
                merged[-1][1] += seg[1]
            else:
                merged.append(seg)
        self.segments = merged

    def status_at(self, pos):
        for s, n, st in self.segments:
            if s <= pos < s + n:
                return st
        return None

    def pending(self, retry_bad=False):
        wanted = (TODO, BAD) if retry_bad else (TODO,)
        return [(s, n, st) for s, n, st in self.segments if st in wanted]

    def totals(self):
        t = {DONE: 0, BAD: 0, TODO: 0}
        for _s, n, st in self.segments:
            t[st] = t.get(st, 0) + n
        return t

    def save(self):
        if not self.path:
            return
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("# Mapfile. Created by Mosaik (compatible ddrescue)\n")
            f.write("# Date: %s\n" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            f.write("# current_pos  current_status  current_pass\n")
            f.write("0x%08X     ?               1\n" % self.current_pos)
            f.write("#      pos        size  status\n")
            for s, n, st in self.segments:
                f.write("0x%08X  0x%08X  %s\n" % (s, n, st))
        os.replace(tmp, self.path)


def _default_read(fd, n, off):
    if hasattr(os, "pread"):
        return os.pread(fd, n, off)
    os.lseek(fd, off, os.SEEK_SET)
    return os.read(fd, n)


class SectorReader:
    """Copie la plage [offset_start, offset_end) de la source vers ``out_path``.

    ``read_fn(fd, n, off)`` est injectable (tests, supports exotiques).
    """

    def __init__(self, source, out_path, map_path=None, sector_size=512, offset_start=0,
                 offset_end=None, retries=2, retry_bad=False, block_sectors=128,
                 logger=None, read_fn=None, stop=None, progress=None, save_every=5.0):
        if sector_size not in SECTOR_SIZES:
            raise ValueError("taille de secteur non prise en charge : %s" % sector_size)
        self.source, self.out_path = source, out_path
        self.map_path = map_path or (out_path + ".map")
        self.ss = sector_size
        size = source_size(source)
        start = parse_offset(offset_start) or 0
        end = parse_offset(offset_end)
        end = size if end is None else min(end, size)
        self.start = start - start % sector_size
        self.end = end if end == size else min(size, -(-end // sector_size) * sector_size)
        self.retries = max(0, int(retries))
        self.retry_bad = retry_bad
        self.block = sector_size * max(1, int(block_sectors))
        self.log = logger
        self.read_fn = read_fn or _default_read
        self.stop = stop or (lambda: False)
        self.progress = progress
        self.save_every = save_every
        self.map = SectorMap(self.map_path, self.start, self.end)
        self.bad_sectors = 0
        self.bytes_read = 0

    def _read_sector(self, fd, off):
        n = min(self.ss, self.end - off)
        for _attempt in range(self.retries + 1):
            try:
                data = self.read_fn(fd, n, off)
                if len(data) == n:
                    return data
            except OSError:
                pass
        return None

    def run(self):
        t0 = last_save = time.time()
        fd = os.open(self.source, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        mode = "r+b" if os.path.exists(self.out_path) else "wb"
        out = open(self.out_path, mode)
        try:
            if mode == "wb":
                out.truncate(max(self.end - self.start, 0))
            for seg_start, seg_size, _st in self.map.pending(self.retry_bad):
                pos, seg_end = seg_start, seg_start + seg_size
                while pos < seg_end and not self.stop():
                    n = min(self.block, seg_end - pos)
                    data = None
                    try:
                        data = self.read_fn(fd, n, pos)
                        if len(data) != n:
                            data = None
                    except OSError:
                        data = None
                    if data is not None:
                        out.seek(pos - self.start)
                        out.write(data)
                        self.map.set(pos, n, DONE)
                        self.bytes_read += n
                    else:                       # bloc en erreur : secteur par secteur
                        p = pos
                        while p < pos + n:
                            sd = self._read_sector(fd, p)
                            ln = min(self.ss, pos + n - p)
                            out.seek(p - self.start)
                            if sd is None:
                                out.write(b"\x00" * ln)
                                self.map.set(p, ln, BAD)
                                self.bad_sectors += 1
                                if self.log:
                                    self.log.warn("sector", "secteur illisible ignoré", offset="0x%X" % p,
                                                  taille=ln, essais=self.retries + 1)
                            else:
                                out.write(sd)
                                self.map.set(p, ln, DONE)
                                self.bytes_read += ln
                            p += ln
                    pos += n
                    self.map.current_pos = pos
                    if time.time() - last_save > self.save_every:
                        self.map.save()
                        last_save = time.time()
                    if self.progress:
                        self.progress(pos - self.start, self.end - self.start)
        finally:
            out.close()
            os.close(fd)
            self.map.save()
        tot = self.map.totals()
        dur = max(time.time() - t0, 1e-6)
        if self.log:
            lvl = self.log.warn if tot[BAD] else self.log.ok
            lvl("sector", "lecture secteur terminée", plage="0x%X-0x%X" % (self.start, self.end),
                lus=tot[DONE], hs=tot[BAD], restants=tot[TODO], mo_s=self.bytes_read / dur / 1e6)
        return tot
