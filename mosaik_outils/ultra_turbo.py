"""Moteur « Ultra Turbo » de l'imageur : mêmes fichiers octet pour octet que Mosaïk Basic, plus vite.

- compression .img.gz : les blocs de 4 Mio sont compressés en parallèle sur tous les cœurs
  (zlib libère le GIL), puis écrits dans l'ordre ;
- empreintes : SHA-256 et MD5 calculés en parallèle, pendant la lecture du bloc suivant.
"""
import gzip
import hashlib
import json
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor

GZ_BLOCK = 4 * 1024 * 1024
CORES = max(1, min(8, os.cpu_count() or 1))


def compress(raw, dest, block=GZ_BLOCK, progress=None, stop=None, level=6):
    """Identique à turbo.imager.compress (format, index, empreinte), en parallèle."""
    size = os.path.getsize(raw)
    offsets, controles, sha = [], [], hashlib.sha256()
    if block <= 0:
        raise ValueError("Taille de bloc invalide")
    with tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(dest))) as stage:
        tmp = os.path.join(stage, "archive")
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
                if not pending:
                    break
                n, fut = pending.pop(0)
                offsets.append(out.tell())
                membre = fut.result()
                controles.append(int.from_bytes(membre[-8:-4], "little"))
                out.write(membre)
                pos += n
                if progress:
                    progress(pos, size)
            end = out.tell()
        with open(os.path.join(stage, "index"), "w", encoding="utf-8") as f:
            json.dump({"format": "mosaik-gz-index-1", "block": block, "size": size, "offsets": offsets, "end": end,
                       "crc32": controles}, f)
        os.replace(tmp, dest)
        os.replace(os.path.join(stage, "index"), dest + ".idx")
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


def register(app):
    """Remplace les étapes de l'imageur ; les étapes de base restent en repli."""
    if not hasattr(app, "set_turbo"):
        return
    import turbo.imager as ti
    for name, fast in (("compress", compress), ("hash_file", hash_file)):
        base = getattr(ti, name)
        app.set_turbo(name, lambda *a, _f=fast, _b=base, **k: _f(*a, **k))
