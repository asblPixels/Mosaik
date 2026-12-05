"""Ultra Turbo : mêmes octets que la version Basic (référence recopiée ici)."""
import gzip
import hashlib
import os

from mosaik_outils import ultra_turbo as ut


def ref_compress(raw, block):
    out, offs = b"", []
    with open(raw, "rb") as f:
        for b in iter(lambda: f.read(block), b""):
            offs.append(len(out))
            out += gzip.compress(b, compresslevel=6, mtime=0)
    return out, offs


def test_compression_identique(tmp_path):
    raw = tmp_path / "d.img"
    raw.write_bytes(os.urandom(300_000) + b"\0" * 500_000 + os.urandom(123_457))
    sha = ut.compress(str(raw), str(tmp_path / "d.img.gz"), block=65536)
    data, offs = ref_compress(str(raw), 65536)
    assert (tmp_path / "d.img.gz").read_bytes() == data
    assert sha == hashlib.sha256(raw.read_bytes()).hexdigest()
    import json
    idx = json.loads((tmp_path / "d.img.gz.idx").read_text())
    assert idx["offsets"] == offs and idx["end"] == len(data) and idx["size"] == raw.stat().st_size
    assert gzip.decompress(data) == raw.read_bytes()


def test_empreintes_identiques(tmp_path):
    p = tmp_path / "x"
    p.write_bytes(os.urandom(9 * 1024 * 1024 + 17))
    b = p.read_bytes()
    assert ut.hash_file(str(p)) == {"sha256": hashlib.sha256(b).hexdigest(), "md5": hashlib.md5(b).hexdigest()}


def test_arret(tmp_path):
    p = tmp_path / "x"
    p.write_bytes(os.urandom(300_000))
    assert ut.compress(str(p), str(tmp_path / "x.gz"), block=65536, stop=lambda: True) is None
    assert not (tmp_path / "x.gz.part").exists() and ut.hash_file(str(p), stop=lambda: True) is None


def test_licence_a_chaque_appel(monkeypatch):
    import sys, types
    ti = types.SimpleNamespace(compress=lambda *a, **k: "basic", hash_file=lambda *a, **k: "basic")
    monkeypatch.setitem(sys.modules, "turbo", types.SimpleNamespace(imager=ti))
    monkeypatch.setitem(sys.modules, "turbo.imager", ti)
    got, ok = {}, [False]
    app = types.SimpleNamespace(set_turbo=lambda n, f: got.__setitem__(n, f))
    monkeypatch.setattr(ut, "hash_file", lambda *a, **k: "ultra")
    ut.register(app, lambda fid: ok[0])
    assert got["hash_file"]("p") == "basic"        # pas de licence : version Basic
    ok[0] = True
    assert got["hash_file"]("p") == "ultra"        # essai démarré en cours de route : Ultra Turbo
