"""Moteur « Ultra Turbo » de l'imageur : mêmes fichiers octet pour octet que Mosaïk Basic, plus vite.

- compression .img.gz : les blocs de 4 Mio sont compressés en parallèle sur tous les cœurs
  (zlib libère le GIL), puis écrits dans l'ordre ;
- empreintes : SHA-256 et MD5 calculés en parallèle, pendant la lecture du bloc suivant.
"""
import gzip
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor

GZ_BLOCK = 4 * 1024 * 1024
CORES = max(1, min(8, os.cpu_count() or 1))


def compress(raw, dest, block=GZ_BLOCK, progress=None, stop=None, level=6):
    """Identique à turbo.imager.compress (format, index, empreinte), en parallèle."""
    size = os.path.getsize(raw)
    offsets, sha = [], hashlib.sha256()
    tmp = dest + ".part"
    window = CORES * 2                         # blocs en vol : mémoire bornée (~ 2 x cœurs x 4 Mio)
    with open(raw, "rb") as f, open(tmp, "wb") as out, ThreadPoolExecutor(CORES) as pool:
        pending, pos, eof = [], 0, False
        while pending or not eof:
            while not eof and len(pending) < window:
                b = f.read(block)
                if not b:
                    eof = True
                    break
                sha.update(b)
                pending.append((len(b), pool.submit(gzip.compress, b, compresslevel=level, mtime=0)))
            if stop and stop():
                out.close()
                os.remove(tmp)
                return None
            n, fut = pending.pop(0)
            offsets.append(out.tell())
            out.write(fut.result())
            pos += n
            if progress:
                progress(pos, size)
        end = out.tell()
    os.replace(tmp, dest)
    with open(dest + ".idx", "w", encoding="utf-8") as f:
        json.dump({"format": "mosaik-gz-index-1", "block": block, "size": size, "offsets": offsets, "end": end}, f)
    return sha.hexdigest()


def hash_file(path, progress=None, stop=None):
    """Identique à turbo.imager.hash_file : SHA-256 et MD5 en parallèle, lecture anticipée."""
    sha, md5 = hashlib.sha256(), hashlib.md5()
    size, done = os.path.getsize(path), 0
    with open(path, "rb") as f, ThreadPoolExecutor(3) as pool:
        nxt = pool.submit(f.read, 4 * 1024 * 1024)
        while True:
            b = nxt.result()
            if not b:
                break
            if stop and stop():
                return None
            nxt = pool.submit(f.read, 4 * 1024 * 1024)
            a = pool.submit(sha.update, b)
            md5.update(b)
            a.result()
            done += len(b)
            if progress:
                progress(done, size)
    return {"sha256": sha.hexdigest(), "md5": md5.hexdigest()}


def register(app, allowed):
    """Remplace les étapes de l'imageur ; sans licence (ou essai fini), la version Basic reprend la main."""
    if not hasattr(app, "set_turbo"):
        return
    import turbo.imager as ti
    for name, fast in (("compress", compress), ("hash_file", hash_file)):
        base = getattr(ti, name)
        app.set_turbo(name, lambda *a, _f=fast, _b=base, **k: (_f if allowed("ultra_turbo") else _b)(*a, **k))
