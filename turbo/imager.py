"""Image disque secteur par secteur, à la façon de ddrescue et Clonezilla (Python pur).

  1. lecture des zones saines d'abord (gros blocs, saut exponentiel des zones qui résistent) ;
  2. balayage des zones sautées, puis « découpage » des zones abîmées par leurs deux bords ;
  3. « grattage » : chaque secteur encore illisible est retenté (nombre d'essais et durée bornés) ;
  4. carte des secteurs (.map, format GNU ddrescue) enregistrée en continu : une copie
     interrompue (coupure, disque débranché, arrêt) reprend exactement où elle s'était arrêtée ;
  5. empreintes SHA-256 et MD5 de l'image, fichier .sha256 (format sha256sum) et résumé .json ;
  6. compression facultative en .img.gz (gzip standard, par blocs de 4 Mio indépendants, avec
     un index .idx) : l'image compressée reste lisible par n'importe quel gunzip ET par Mosaïk
     en accès direct, pour récupérer les fichiers depuis l'image plutôt que depuis le disque malade ;
  7. vérification : l'image (ou l'image compressée décompressée) est relue et son empreinte
     comparée à celle calculée à l'écriture.

La source est ouverte en lecture seule (O_RDONLY) par turbo.sector_reader ; l'image de
destination ne peut pas être la source.
"""
import gzip
import hashlib
import json
import os
import threading
import time
import zlib

from turbo.sector_reader import SectorReader

GZ_BLOCK = 4 * 1024 * 1024


class RescueReader(SectorReader):
    """SectorReader + passe de grattage (chaque secteur illisible retenté)."""

    SCRAPE_BUDGET = 600.0          # secondes au maximum pour le grattage

    def _scrape_pass(self):
        ss = self.ss
        deadline = time.time() + self.SCRAPE_BUDGET
        for pos, ln in self.map.bad():
            sec = pos
            while sec < pos + ln:
                if self._should_stop() or time.time() > deadline:
                    return
                for _ in range(self.retries):
                    try:
                        self._store(sec, self._read(sec, ss))
                        break
                    except OSError:
                        pass
                sec += ss
                self._tick()

    def run(self):
        return self._run("image", (lambda: self._copy_pass(True), lambda: self._copy_pass(False),
                                   self._trim_pass, self._scrape_pass))


def hash_file(path, progress=None, stop=None):
    sha, md5 = hashlib.sha256(), hashlib.md5()
    size = os.path.getsize(path)
    done = 0
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(4 * 1024 * 1024), b""):
            if stop and stop():
                return None
            sha.update(b)
            md5.update(b)
            done += len(b)
            if progress:
                progress(done, size)
    return {"sha256": sha.hexdigest(), "md5": md5.hexdigest()}


def compress(raw, dest, block=GZ_BLOCK, progress=None, stop=None, level=6):
    """Compresse `raw` en gzip multi-membres (un membre par bloc) + index JSON `dest`.idx."""
    size = os.path.getsize(raw)
    offsets, sha = [], hashlib.sha256()
    tmp = dest + ".part"
    with open(raw, "rb") as f, open(tmp, "wb") as out:
        pos = 0
        while True:
            if stop and stop():
                out.close()
                os.remove(tmp)
                return None
            b = f.read(block)
            if not b:
                break
            sha.update(b)
            offsets.append(out.tell())
            out.write(gzip.compress(b, compresslevel=level, mtime=0))
            pos += len(b)
            if progress:
                progress(pos, size)
        end = out.tell()
    os.replace(tmp, dest)
    with open(dest + ".idx", "w", encoding="utf-8") as f:
        json.dump({"format": "mosaik-gz-index-1", "block": block, "size": size, "offsets": offsets, "end": end}, f)
    return sha.hexdigest()


class GzImage:
    """Lecture en accès direct d'une image .img.gz produite par compress()."""

    def __init__(self, path):
        try:
            with open(path + ".idx", encoding="utf-8") as f:
                idx = json.load(f)
        except (ValueError, UnicodeDecodeError) as e:
            raise ValueError("Index d'image compressée illisible (%s) : %s.idx" % (e.__class__.__name__, path))
        if not isinstance(idx, dict) or idx.get("format") != "mosaik-gz-index-1":
            raise ValueError("Index d'image compressée inconnu")
        block, size, offsets, end = idx.get("block"), idx.get("size"), idx.get("offsets"), idx.get("end")
        ints = lambda *v: all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in v)   # noqa: E731
        if not (ints(block, size, end) and block > 0 and isinstance(offsets, list) and ints(*offsets)
                and len(offsets) == (size + block - 1) // block
                and all(a <= b for a, b in zip(offsets, offsets[1:] + [end]))):
            raise ValueError("Index d'image compressée incohérent : %s.idx" % path)
        self.controles = idx.get("crc32")
        if self.controles is not None and (not isinstance(self.controles, list)
                or len(self.controles) != len(offsets)
                or any(type(c) is not int or not 0 <= c <= 0xffffffff for c in self.controles)):
            raise ValueError("Contrôles de blocs incohérents dans l’index")
        self.path, self.block, self.size = path, block, size
        self.offsets = offsets + [end]
        self.f = open(path, "rb")
        self.lock = threading.Lock()
        self.cache = {}
        self.order = []

    def _blk(self, i):
        with self.lock:
            if i in self.cache:
                return self.cache[i]
            if i + 1 >= len(self.offsets):
                raise OSError(5, "bloc %d absent de l'image compressée" % i)
            self.f.seek(self.offsets[i])
            raw = self.f.read(self.offsets[i + 1] - self.offsets[i])
            if self.controles is not None and int.from_bytes(raw[-8:-4], "little") != self.controles[i]:
                raise OSError(5, "Bloc incompatible avec l’index de l’image")
            try:
                flux = zlib.decompressobj(31)
                attendu = min(self.block, self.size - i * self.block)
                b = flux.decompress(raw, attendu + 1)
                if not flux.eof or flux.unused_data:
                    raise OSError(5, "bloc compressé incomplet ou trop volumineux")
            except zlib.error as e:
                # image .gz tronquée ou abîmée : le bloc est vu comme une zone illisible (OSError),
                # les autres blocs restent lisibles
                raise OSError(5, "bloc %d de l'image compressée illisible (%s)" % (i, e))
            if len(b) != min(self.block, self.size - i * self.block):
                raise OSError(5, "bloc %d de l'image compressée de taille inattendue" % i)
            self.cache[i] = b
            self.order.append(i)
            if len(self.order) > 8:
                self.cache.pop(self.order.pop(0), None)
            return b

    def read(self, off, n):
        if off >= self.size or n <= 0:
            return b""
        n = min(n, self.size - off)
        out = []
        while n > 0:
            i, rel = divmod(off, self.block)
            piece = self._blk(i)[rel:rel + n]
            if not piece:
                break
            out.append(piece)
            off += len(piece)
            n -= len(piece)
        return b"".join(out)

    def close(self):
        self.f.close()


def verify_gz(path, expected_sha, progress=None, stop=None):
    """Décompresse tout le .gz (gzip standard) et compare l'empreinte SHA-256."""
    sha = hashlib.sha256()
    total = os.path.getsize(path)
    with open(path, "rb") as f:
        d = zlib.decompressobj(31)
        while True:
            if stop and stop():
                return None
            b = f.read(4 * 1024 * 1024)
            if not b:
                break
            while b:
                try:
                    sha.update(d.decompress(b))
                except zlib.error:
                    return False
                if d.eof:
                    b = d.unused_data
                    d = zlib.decompressobj(31)
                else:
                    b = b""
            if progress:
                progress(f.tell(), total)
        sha.update(d.flush())
    return sha.hexdigest() == expected_sha


class Imager:
    """Crée une image d'un disque (ou d'une partition, ou d'une image) avec carte et empreintes.

    on_map(pos, length, status) : appelé pour colorer la mosaïque ('+', '-', '/').
    on_phase(nom, fait, total)  : progression de chaque étape."""

    def __init__(self, source, dest, map_path=None, compress=False, keep_raw=None, verify=True,
                 retries=2, scrape_budget=600.0, sector_size=512, logger=None, stop=None,
                 on_map=None, on_phase=None, reader_cls=RescueReader, chunk=1024 * 1024, reverse=False):
        if not dest.lower().endswith((".img", ".dd", ".raw", ".bin")):
            dest += ".img"
        self.source, self.dest = source, dest
        self.map_path = map_path or dest + ".map"
        self.compress, self.verify = compress, verify
        self.keep_raw = (not compress) if keep_raw is None else keep_raw
        self.retries, self.scrape_budget, self.ss = retries, scrape_budget, sector_size
        self.chunk, self.reverse = chunk, reverse
        self.logger, self.stop = logger, stop
        self.on_map, self.on_phase = on_map, on_phase
        self.reader_cls = reader_cls
        self.result = {}
        self._last_sync = 0.0

    def _log(self, status, msg, **m):
        if self.logger:
            self.logger.log(status, "IMAGE", msg, **m)

    def _phase(self, name, done, total):
        if self.on_phase:
            self.on_phase(name, done, total)

    def _sync(self, reader, force=False):
        now = time.time()
        if not self.on_map or (not force and now - self._last_sync < 0.5):
            return
        self._last_sync = now
        for pos, ln, st in reader.map.blocks:
            self.on_map(pos, ln, st)

    def run(self):
        src_real = os.path.realpath(self.source)
        for p in (self.dest, self.dest + ".gz"):
            if os.path.realpath(p) == src_real:
                raise ValueError("L'image ne peut pas être écrite sur la source elle-même.")
        resumed = os.path.exists(self.map_path)
        rd = self.reader_cls(self.source, out_image=self.dest, sector_size=self.ss,
                             retries=self.retries, map_path=self.map_path, logger=self.logger, stop=self.stop,
                             chunk=self.chunk, reverse=self.reverse)
        rd.SCRAPE_BUDGET = self.scrape_budget

        def prog(done, total):
            self._phase("lecture", done, total)
            self._sync(rd)
        rd.progress = prog
        if resumed:
            st0 = rd.map.stats()
            self._log("INFO", "reprise d'une copie interrompue", deja_lus=st0["+"], restant=st0["/"], hs=st0["-"])
        t0 = time.time()
        stats = rd.run()
        self._sync(rd, force=True)
        bad = rd.map.bad()
        res = {"source": self.source, "image": self.dest, "map": self.map_path, "size": rd.size,
               "read": stats["lus"], "bad_bytes": stats["hs"], "remaining": stats["restant"],
               "bad_zones": [[a, n] for a, n in bad][:1000], "resumed": resumed,
               "interrupted": stats["interrompu"], "duration": round(time.time() - t0, 1),
               "compressed": None, "hashes": None, "verified": None}
        self.result = res
        if stats["interrompu"]:
            self._log("WARN", "copie interrompue : relancez pour reprendre", map=self.map_path)
            self._write_json()
            return res
        hashes = hash_file(self.dest, progress=lambda d, t: self._phase("empreinte", d, t), stop=self.stop)
        if hashes is None:
            res["interrupted"] = True
            return res
        res["hashes"] = hashes
        with open(self.dest + ".sha256", "w", encoding="utf-8", newline="\n") as f:
            f.write("%s  %s\n" % (hashes["sha256"], os.path.basename(self.dest)))
        self._log("OK", "image écrite", sha256=hashes["sha256"][:16] + "…", hs=stats["hs"])
        final = self.dest
        if self.compress:
            gz = self.dest + ".gz"
            sha = compress(self.dest, gz, progress=lambda d, t: self._phase("compression", d, t), stop=self.stop)
            if sha is None:
                res["interrupted"] = True
                return res
            res["compressed"] = gz
            res["compressed_size"] = os.path.getsize(gz)
            with open(gz + ".sha256", "w", encoding="utf-8", newline="\n") as f:
                f.write("%s  %s\n" % (hashes["sha256"], os.path.basename(self.dest)))
            final = gz
        if self.verify:
            if self.compress:
                ok = verify_gz(res["compressed"], hashes["sha256"],
                               progress=lambda d, t: self._phase("vérification", d, t), stop=self.stop)
            else:
                h2 = hash_file(self.dest, progress=lambda d, t: self._phase("vérification", d, t), stop=self.stop)
                ok = None if h2 is None else h2["sha256"] == hashes["sha256"]
            res["verified"] = ok
            self._log("OK" if ok else "ERR", "vérification de l'image : %s" % ("conforme" if ok else "ÉCHEC"))
            if ok is False:
                self._write_json()
                return res
        if self.compress and not self.keep_raw and res.get("verified") is not False:
            os.remove(self.dest)
            res["image_removed"] = True
        res["final"] = final
        self._write_json()
        return res

    def _write_json(self):
        with open(self.dest + ".json", "w", encoding="utf-8") as f:
            json.dump(self.result, f, ensure_ascii=False, indent=1)
