"""Lecture secteur par secteur d'un disque ou d'une image, avec carte compatible ddrescue.

La source est TOUJOURS ouverte en lecture seule. Les données lues peuvent être copiées
dans une image de sortie, au même décalage. La carte (mapfile) permet de reprendre
une lecture interrompue et de relancer uniquement les zones illisibles.

Statuts de la carte : '+' lu, '-' secteur illisible, '/' pas encore lu
('?' et '*' des fichiers ddrescue sont lus comme '/').
"""
import os
import re
import threading
import time

O_BINARY = getattr(os, "O_BINARY", 0)
STATUTS = ("+", "-", "/")
_seek_lock = threading.Lock()


def parse_offset(text):
    """Convertit '0x1F400', '1F400h', '128000', '4k', '1M', '2G' en nombre d'octets (None si vide)."""
    if text is None:
        return None
    if isinstance(text, int):
        return text
    s = str(text).strip().lower().replace(" ", "").replace("_", "")
    if not s:
        return None
    if s.startswith("0x"):
        return int(s[2:], 16)
    if s.endswith("h") and re.fullmatch(r"[0-9a-f]+h", s):
        return int(s[:-1], 16)
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([kmgt]?)(?:i?b)?", s)
    if not m:
        raise ValueError("Décalage invalide : %r" % text)
    mult = {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30, "t": 1 << 40}[m.group(2)]
    return int(float(m.group(1)) * mult)


def _pread(fd, offset, length):
    """Lecture brute à un décalage (os.pread si disponible, sinon lseek+read sous verrou)."""
    if hasattr(os, "pread"):
        return os.pread(fd, length, offset)
    with _seek_lock:
        os.lseek(fd, offset, os.SEEK_SET)
        return os.read(fd, length)


def aligned_pread(fd, offset, length, sector_size=512):
    """Lecture alignée sur les secteurs (exigé par les périphériques bruts Windows)."""
    start = offset - offset % sector_size
    end = offset + length
    end += (-end) % sector_size
    data = _pread(fd, start, end - start)
    return data[offset - start:offset - start + length]


def _pwrite(fd, data, offset):
    if hasattr(os, "pwrite"):
        return os.pwrite(fd, data, offset)
    with _seek_lock:
        os.lseek(fd, offset, os.SEEK_SET)
        return os.write(fd, data)


def device_size(fd, path=""):
    """Taille de la source en octets (IOCTL_DISK_GET_LENGTH_INFO pour les disques bruts Windows)."""
    if os.name == "nt" and str(path).startswith("\\\\.\\"):
        import ctypes
        import msvcrt
        from ctypes import wintypes
        size, ret = ctypes.c_longlong(0), wintypes.DWORD(0)
        ok = ctypes.windll.kernel32.DeviceIoControl(
            wintypes.HANDLE(msvcrt.get_osfhandle(fd)), 0x7405C, None, 0,
            ctypes.byref(size), ctypes.sizeof(size), ctypes.byref(ret), None)
        if not ok:
            raise OSError("Impossible de lire la taille du disque %s" % path)
        return size.value
    return os.lseek(fd, 0, os.SEEK_END)


class SectorMap:
    """Carte des zones lues / illisibles / restantes, au format mapfile de ddrescue."""

    def __init__(self, path, size, sector_size=512, offset_start=0, offset_end=None):
        self.path = path
        self.size = int(size)
        self.sector_size = sector_size
        self.start = max(0, int(offset_start or 0))
        self.end = min(self.size, int(offset_end) if offset_end is not None else self.size)
        self.current_pos = self.start
        self.blocks = [[0, self.size, "/"]] if self.size else []
        self.invalid_lines = 0                    # lignes illisibles d'une carte existante (ignorées)
        self.first_invalid = None
        if path and os.path.exists(path):
            self._load_existing()

    def _load_existing(self):
        """Recharge une carte existante. Les zones non couvertes par l'ancienne carte (plage
        élargie à la reprise) sont ajoutées en '/' SANS écraser les '+' et '-' déjà connus."""
        loaded, header_seen = [], False
        with open(self.path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split("#", 1)[0].split()
                if not parts:
                    continue
                if not header_seen:
                    header_seen = True
                    try:
                        self.current_pos = int(parts[0], 0)
                    except ValueError:
                        pass
                    continue
                try:
                    if len(parts) < 3:
                        raise ValueError("ligne incomplète")
                    pos, ln, st = int(parts[0], 0), int(parts[1], 0), parts[2]
                    if pos < 0 or ln <= 0 or len(st) != 1:
                        raise ValueError("valeurs hors limites")
                except ValueError:
                    # carte abîmée (coupure pendant l'écriture, fichier modifié) : la zone reste « à lire »
                    self.invalid_lines += 1
                    if self.first_invalid is None:
                        self.first_invalid = line.strip()[:80]
                    continue
                st = "/" if st in "?*/" else st
                if st in STATUTS and pos < self.size:
                    loaded.append([pos, min(ln, self.size - pos), st])
        loaded.sort()
        blocks, cur = [], 0
        for pos, ln, st in loaded:
            if pos + ln <= cur:
                continue
            if pos > cur:
                blocks.append([cur, pos - cur, "/"])  # trou : jamais lu
            elif pos < cur:
                ln, pos = ln - (cur - pos), cur
            blocks.append([pos, ln, st])
            cur = pos + ln
        if cur < self.size:
            blocks.append([cur, self.size - cur, "/"])
        self.blocks = self._merge(blocks)

    @staticmethod
    def _merge(blocks):
        out = []
        for b in blocks:
            if b[1] <= 0:
                continue
            if out and out[-1][2] == b[2] and out[-1][0] + out[-1][1] == b[0]:
                out[-1][1] += b[1]
            else:
                out.append(list(b))
        return out

    def mark(self, pos, length, status):
        """Attribue un statut à [pos, pos+length) en fusionnant les blocs voisins identiques."""
        status = "/" if status in "?*" else status
        end = min(self.size, pos + length)
        pos = max(0, pos)
        if end <= pos:
            return
        new = []
        for b0, bl, st in self.blocks:
            b1 = b0 + bl
            if b1 <= pos or b0 >= end:
                new.append([b0, bl, st])
                continue
            if b0 < pos:
                new.append([b0, pos - b0, st])
            if b1 > end:
                new.append([end, b1 - end, st])
        new.append([pos, end - pos, status])
        new.sort()
        self.blocks = self._merge(new)
        self.current_pos = end

    def _ranges(self, status):
        out = []
        for b0, bl, st in self.blocks:
            if st != status:
                continue
            a, z = max(b0, self.start), min(b0 + bl, self.end)
            if z > a:
                out.append((a, z - a))
        return out

    def pending(self):
        return self._ranges("/")

    def bad(self):
        return self._ranges("-")

    def stats(self):
        return {s: sum(ln for _, ln in self._ranges(s)) for s in STATUTS}

    def save(self):
        """Écriture atomique : fichier temporaire puis os.replace."""
        if not self.path:
            return
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Carte de lecture Mosaïk (format ddrescue)\n")
            f.write("# %s\n# current_pos  current_status\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
            f.write("0x%08X     ?\n#      pos        size  status\n" % self.current_pos)
            for b0, bl, st in self.blocks:
                f.write("0x%08X  0x%08X  %s\n" % (b0, bl, st))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)


class SectorReader:
    """Lecteur en deux passes (copie rapide puis découpage fin des zones HS), reprenable."""

    SAVE_EVERY = 5.0
    TRIM_MAX_FAILS = 8

    def __init__(self, source, out_image=None, sector_size=512, offset_start=0, offset_end=None,
                 retries=1, map_path=None, chunk=1024 * 1024, logger=None, stop=None, progress=None, reverse=False):
        self.source = source
        self.out_image = out_image
        self.ss = int(sector_size)
        self.retries = max(1, int(retries))
        self.chunk = max(self.ss, int(chunk) - int(chunk) % self.ss)
        self.reverse = bool(reverse)     # lecture de la fin vers le début (tête qui accroche au début du disque)
        self.logger, self.stop, self.progress = logger, stop, progress
        self.stopped = False
        self.fd = os.open(source, os.O_RDONLY | O_BINARY)  # lecture seule, toujours
        self.size = device_size(self.fd, source)
        start = parse_offset(offset_start) or 0
        end = parse_offset(offset_end)
        start -= start % self.ss
        end = self.size if end is None else min(self.size, end + (-end) % self.ss)
        if start >= end:
            os.close(self.fd)
            raise ValueError("Plage de lecture vide (début=%d, fin=%d)" % (start, end))
        self.map = SectorMap(map_path, self.size, self.ss, start, end)
        if self.map.invalid_lines:
            self._log("WARN", "carte de lecture abîmée : %d ligne(s) ignorée(s), zones relues" % self.map.invalid_lines,
                      carte=map_path, premiere=self.map.first_invalid)
        self._bad_logged = 0                      # zones illisibles détaillées dans le journal (plafond)
        self._bad_first = []
        self.out_fd = None
        self._read_bytes = 0
        self._t0 = self._last_save = time.time()
        self.stats = {}

    # --- utilitaires -------------------------------------------------------------
    def _log(self, status, msg, **m):
        if self.logger:
            self.logger.log(status, "SECTOR", msg, **m)

    def _open_out(self):
        if not self.out_image or self.out_fd is not None:
            return
        if os.path.exists(self.out_image) and os.path.samefile(self.out_image, self.source):
            raise ValueError("L'image de sortie ne peut pas être la source elle-même")
        self.out_fd = os.open(self.out_image, os.O_RDWR | os.O_CREAT | O_BINARY, 0o644)
        if os.fstat(self.out_fd).st_size != self.size:
            os.ftruncate(self.out_fd, self.size)

    def _read(self, pos, length):
        data = aligned_pread(self.fd, pos, length, self.ss)
        if not data:
            raise OSError("lecture vide à 0x%X" % pos)
        return data

    def _store(self, pos, data):
        if self.out_fd is not None:
            _pwrite(self.out_fd, data, pos)
        self.map.mark(pos, len(data), "+")
        self._read_bytes += len(data)

    def _tick(self, force=False):
        now = time.time()
        if force or now - self._last_save >= self.SAVE_EVERY:
            self.map.save()
            self._last_save = now
        if self.progress:
            st = self.map.stats()
            total = self.map.end - self.map.start
            self.progress(total - st["/"], total)

    LOG_BAD_MAX = 10

    def _note_bad(self, pos, n, e):
        """Zone illisible : détaillée dans le journal pour les 10 premières, puis comptée ; le total
        apparaît dans la ligne de fin (« N zones illisibles (premières : …) »)."""
        self._bad_logged += 1
        if len(self._bad_first) < 5:
            self._bad_first.append("0x%X" % pos)
        if self._bad_logged <= self.LOG_BAD_MAX:
            self._log("WARN", "zone illisible", debut="0x%X" % pos, octets=n, erreur=e.__class__.__name__)
        elif self._bad_logged == self.LOG_BAD_MAX + 1:
            self._log("WARN", "zones illisibles suivantes comptées sans détail (résumé en fin de lecture)")

    def _should_stop(self):
        if self.stop and self.stop():
            self.stopped = True
        return self.stopped

    # --- passes ------------------------------------------------------------------
    def _copy_pass(self, skipping):
        """Lecture par gros blocs ; après 3 erreurs consécutives, saut exponentiel (si skipping)."""
        if self.reverse:
            return self._copy_reverse()
        max_skip = max(self.chunk, (self.map.end - self.map.start) // 100)
        max_skip -= max_skip % self.ss
        for pos, ln in self.map.pending():
            cur, end, errors, skip = pos, pos + ln, 0, self.chunk
            while cur < end:
                if self._should_stop():
                    return
                n = min(self.chunk, end - cur)
                try:
                    data = self._read(cur, n)
                    self._store(cur, data)
                    cur += len(data)
                    errors, skip = 0, self.chunk
                except OSError as e:
                    self.map.mark(cur, n, "-")
                    errors += 1
                    self._note_bad(cur, n, e)
                    cur += n
                    if skipping and errors >= 3:
                        cur += skip  # zone sautée : reste '/', relue à la passe suivante
                        skip = min(skip * 2, max_skip)
                self._tick()

    def _copy_reverse(self):
        """Copie de la fin vers le début, bloc par bloc (sans saut : les zones '-' sont reprises ensuite)."""
        for pos, ln in reversed(list(self.map.pending())):
            end = pos + ln
            while end > pos:
                if self._should_stop():
                    return
                n = min(self.chunk, end - pos)
                start = end - n
                try:
                    data = self._read(start, n)
                    self._store(start, data)
                    if len(data) < n:
                        self.map.mark(start + len(data), n - len(data), "-")
                except OSError as e:
                    self.map.mark(start, n, "-")
                    self._note_bad(start, n, e)
                end = start
                self._tick()

    def _trim_pass(self):
        """Relit chaque bloc '-' secteur par secteur depuis les deux bords."""
        ss = self.ss
        for pos, ln in self.map.bad():
            left, right = pos, pos + ln
            for direction in (1, -1):
                fails = 0
                while left < right and fails < self.TRIM_MAX_FAILS:
                    if self._should_stop():
                        return
                    sec = left if direction == 1 else right - ss
                    data = None
                    for _ in range(self.retries):
                        try:
                            data = self._read(sec, ss)
                            break
                        except OSError:
                            pass
                    if data:
                        self._store(sec, data)
                        fails = 0
                    else:
                        fails += 1
                    if direction == 1:
                        left += ss
                    else:
                        right -= ss
                self._tick()

    def _finish(self, label):
        self._tick(force=True)
        st = self.map.stats()
        duree = max(time.time() - self._t0, 1e-6)
        self.stats = {"total": self.map.end - self.map.start, "lus": st["+"], "hs": st["-"],
                      "restant": st["/"], "mo_s": round(self._read_bytes / duree / (1 << 20), 2),
                      "duree": round(duree, 2), "interrompu": self.stopped}
        status = "WARN" if (self.stopped or st["-"]) else "OK"
        if self._bad_logged > self.LOG_BAD_MAX:
            self._log("WARN", "%d zones illisibles (premières : %s…)" % (self._bad_logged, ", ".join(self._bad_first)),
                      hs=st["-"])
        msg = "%s interrompue" % label if self.stopped else "%s terminée" % label
        self._log(status, msg, lus=st["+"], hs=st["-"], restant=st["/"],
                  mo_s=self.stats["mo_s"], duree_s=self.stats["duree"])
        return self.stats

    def _run(self, label, passes):
        self._t0 = time.time()
        self._read_bytes = 0
        self.stopped = False
        if self.fd is None:
            self.fd = os.open(self.source, os.O_RDONLY | O_BINARY)
        try:
            self._open_out()
            self._log("INFO", "%s démarrée" % label, source=self.source, debut="0x%X" % self.map.start,
                      fin="0x%X" % self.map.end, restant=self.map.stats()["/"], hs=self.map.stats()["-"])
            for p in passes:
                if self.stopped:
                    break
                p()
            return self._finish(label)
        finally:
            self.close()

    def run(self):
        """Lecture complète : copie rapide, balayage des zones sautées, puis découpage fin."""
        return self._run("lecture", (lambda: self._copy_pass(True), lambda: self._copy_pass(False),
                                     self._trim_pass))

    def retry_bad(self):
        """Relance uniquement les zones HS ('-')."""
        return self._run("relance zones HS", (self._trim_pass,))

    def close(self):
        for attr in ("out_fd", "fd"):
            fd = getattr(self, attr)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                setattr(self, attr, None)
