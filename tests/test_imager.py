"""Image disque : zones saines d'abord, secteurs défectueux simulés, carte .map, reprise,
compression gzip à accès direct, empreintes et vérification, récupération depuis l'image."""
import gzip
import hashlib
import os
import random
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from turbo import imager, sector_reader as sr  # noqa: E402

MB = 1024 * 1024
BAD = [(3 * MB + 4096, 8192), (6 * MB, 512)]          # zones illisibles simulées


def _source(tmp, size=8 * MB):
    r = random.Random(7)
    data = bytearray(r.randrange(256) for _ in range(size // 4)) * 4
    data[MB:2 * MB] = bytes(MB)                        # zone vide (compressible)
    p = os.path.join(tmp, "malade.img")
    with open(p, "wb") as f:
        f.write(data)
    return p, bytes(data)


def _faulty(real):
    calls = {"n": 0}

    def pread(fd, off, n):
        calls["n"] += 1
        for a, ln in BAD:
            if off < a + ln and a < off + n:
                raise OSError(5, "Erreur d'entrée/sortie simulée")
        return real(fd, off, n)
    return pread, calls


def test_image_avec_secteurs_defectueux_et_verification():
    tmp = tempfile.mkdtemp()
    src, data = _source(tmp)
    real = sr._pread
    sr._pread, _calls = _faulty(real)
    try:
        dest = os.path.join(tmp, "out", "image.img")
        os.makedirs(os.path.dirname(dest))
        marks = []
        res = imager.Imager(src, dest, compress=True, keep_raw=True, verify=True,
                            on_map=lambda a, n, s: marks.append(s)).run()
    finally:
        sr._pread = real
    assert res["bad_bytes"] == sum(n for _a, n in BAD), res
    assert [tuple(z) for z in res["bad_zones"]] == BAD
    assert res["verified"] is True and not res["interrupted"]
    with open(dest, "rb") as f:
        img = f.read()
    expect = bytearray(data)
    for a, n in BAD:
        expect[a:a + n] = bytes(n)                    # zones illisibles laissées à zéro
    assert img == bytes(expect)
    assert res["hashes"]["sha256"] == hashlib.sha256(img).hexdigest()
    assert open(dest + ".sha256").read().split()[0] == res["hashes"]["sha256"]
    # carte au format ddrescue : zones '-' retrouvées par un nouveau lecteur
    m = sr.SectorMap(dest + ".map", len(data))
    assert m.bad() == BAD
    # .img.gz : gzip standard ET accès direct
    gz = res["compressed"]
    with open(gz, "rb") as f:
        assert gzip.decompress(f.read()) == img
    g = imager.GzImage(gz)
    for off, n in ((0, 100), (4 * MB - 10, 30), (len(img) - 5, 50), (123456, 3 * MB)):
        assert g.read(off, n) == img[off:off + n]
    g.close()
    assert "+" in marks and "-" in marks


def test_reprise_apres_interruption():
    tmp = tempfile.mkdtemp()
    src, data = _source(tmp)
    dest = os.path.join(tmp, "image.img")
    n = {"k": 0}

    def stop():
        n["k"] += 1
        return n["k"] > 3                              # coupure après quelques blocs
    r1 = imager.Imager(src, dest, verify=False, stop=stop).run()
    assert r1["interrupted"] and r1["remaining"] > 0
    assert os.path.exists(dest + ".map")
    real = sr._pread
    reads = []

    def spy(fd, off, ln):
        reads.append(off)
        return real(fd, off, ln)
    sr._pread = spy
    try:
        r2 = imager.Imager(src, dest, verify=True).run()
    finally:
        sr._pread = real
    assert r2["resumed"] and not r2["interrupted"] and r2["verified"]
    assert min(reads) >= 3 * MB - 1                    # le début déjà copié n'est pas relu
    with open(dest, "rb") as f:
        assert f.read() == data


def test_compression_sans_garder_l_image_brute_et_recuperation_depuis_le_gz():
    import mosaik
    tmp = tempfile.mkdtemp()
    size = 4 * MB
    data = bytearray(size)
    jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + \
        b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + bytes(random.Random(3).randrange(1, 255) for _ in range(9000)).replace(b"\xff", b"\xfe") + b"\xff\xd9"
    data[2 * MB:2 * MB + len(jpeg)] = jpeg
    src = os.path.join(tmp, "carte.img")
    with open(src, "wb") as f:
        f.write(data)
    res = imager.Imager(src, os.path.join(tmp, "copie.img"), compress=True).run()
    assert res["verified"] and res.get("image_removed") and not os.path.exists(os.path.join(tmp, "copie.img"))
    assert res["final"].endswith(".img.gz") and res["compressed_size"] < size // 4
    s = mosaik.Source(res["final"])
    assert s.size == size and s.read(2 * MB, len(jpeg)) == jpeg
    s.close()
    job = mosaik.Job()
    job.running = True
    mosaik.run_scan({"source": res["final"], "out": os.path.join(tmp, "out"), "tsk": False, "types": ["jpg"],
                     "min_size": 0}, job)
    assert job.phase == "termine", job.log
    assert any(open(f["path"], "rb").read() == jpeg for f in job.files)


def test_destination_differente_de_la_source():
    tmp = tempfile.mkdtemp()
    src, _ = _source(tmp, size=MB)
    try:
        imager.Imager(src, src).run()
    except ValueError:
        return
    raise AssertionError("l'image a pu écraser la source")


def test_lecture_inversee():
    """La lecture de la fin vers le début donne une image identique."""
    import os as _os
    from turbo.sector_reader import SectorReader
    tmp = tempfile.mkdtemp()
    src = _os.path.join(tmp, "d.bin")
    data = _os.urandom(5 * 65536 + 1536)
    open(src, "wb").write(data)
    out = _os.path.join(tmp, "o.img")
    r = SectorReader(src, out_image=out, chunk=65536, reverse=True)
    r.run() if hasattr(r, "run") else r._copy_pass(False)
    assert open(out, "rb").read() == data
