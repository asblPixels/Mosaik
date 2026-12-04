"""Robustesse du lecteur .d64 de turbo/fs_universal.py : répertoire ou fichiers en boucle,
pistes hors limites, image tronquée, noms réservés, fuzzing déterministe."""
import os
import random
import tempfile

from robust import logger, warns, within
import synth
from turbo import fs_universal as fsu

DIRB = fsu._d64_offset(18, 1, 35)


def _d64(entries):
    data = bytearray(174848)
    bam = fsu._d64_offset(18, 0, 35)
    data[bam:bam + 2] = bytes([18, 1])
    data[DIRB:DIRB + 2] = bytes([0, 0xFF])
    for i, (name, t, s, content) in enumerate(entries):
        e = DIRB + i * 32
        data[e + 2], data[e + 3], data[e + 4] = 0x82, t, s
        data[e + 5:e + 21] = name.encode("ascii").ljust(16, b"\xa0")
        if content is not None and 1 <= t <= 35:
            o = fsu._d64_offset(t, s, 35)
            data[o:o + 2] = bytes([0, 1 + len(content)])
            data[o + 2:o + 2 + len(content)] = content
    return data


def _write(data, name="d.d64"):
    p = os.path.join(tempfile.mkdtemp(), name)
    with open(p, "wb") as f:
        f.write(bytes(data))
    return p


def test_repertoire_en_boucle_et_fichiers_abimes():
    data = _d64([("BON", 17, 0, b"OK!"), ("HORS", 40, 0, None), ("BOUCLE", 17, 3, None), ("CON", 17, 6, b"x")])
    data[DIRB:DIRB + 2] = bytes([18, 1])                       # le répertoire boucle sur lui-même
    o = fsu._d64_offset(17, 3, 35)
    data[o:o + 2] = bytes([17, 3])                             # fichier qui boucle
    log = logger()
    r = within(10, fsu.access, _write(data), tempfile.mkdtemp(), logger=log)
    assert r.mode == "extraction", r
    names = sorted(os.listdir(r.path))
    assert names == ["BON.prg", "BOUCLE.prg", "_CON.prg"], names
    with open(os.path.join(r.path, "BON.prg"), "rb") as f:
        assert f.read() == b"OK!"
    text = "\n".join(warns(log))
    assert "répertoire C64 abîmé" in text and "fichier C64 illisible" in text and "partiel" in text, text


def test_image_tronquee_forcee_en_c64():
    data = _d64([("BON", 17, 0, b"OK!")])
    log = logger()
    r = within(10, fsu.access, _write(data[:DIRB + 100], "t.bin"), tempfile.mkdtemp(), fstype="c64", logger=log)
    assert r.mode in ("extraction", "secteurs")


def test_fuzz_d64():
    base = bytes(_d64([("A%d" % i, 17, i, b"x" * 50) for i in range(8)]))
    o17 = fsu._d64_offset(17, 0, 35)
    zones = [(DIRB, DIRB + 256), (o17, o17 + 21 * 256)]
    rng = random.Random(64)
    out = tempfile.mkdtemp()

    def run():
        for i in range(300):
            p = _write(synth.mutate(base, rng, zones, truncate=0.05))
            fsu.d64_extract(p, os.path.join(out, str(i)), logger())
    within(50, run)
