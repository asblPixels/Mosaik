"""Robustesse de turbo/imager.py (et de sa carte .map) : carte abîmée, milliers de zones
illisibles sans inonder le journal, image .gz tronquée ou index corrompu."""
import json
import os
import tempfile

import pytest

from robust import MB, logger, warns, within
import synth
from turbo import fs_undelete as fu
from turbo import imager
from turbo import sector_reader as sr


def _src(tmp, data):
    p = os.path.join(tmp, "src.img")
    with open(p, "wb") as f:
        f.write(data)
    return p


def test_carte_abimee_reprise_sans_plantage():
    tmp = tempfile.mkdtemp()
    data = os.urandom(2 * MB)
    src = _src(tmp, data)
    dest = os.path.join(tmp, "img.img")
    with open(dest + ".map", "w") as f:
        f.write("# carte\n0x0 ?\n0x0 0x100000 +\nzzz 12 +\n0x100000 -5 -\n0x100000\n0x100000 0x100000 ?? \n")
    log = logger()
    res = within(30, imager.Imager(src, dest, verify=True, logger=log).run)
    assert res["verified"] is True
    with open(dest, "rb") as f:
        assert f.read()[MB:] == data[MB:]                     # zones invalides relues
    assert any("carte de lecture abîmée" in l for l in warns(log)), log.lines


def test_milliers_de_zones_illisibles_journal_plafonne(monkeypatch):
    tmp = tempfile.mkdtemp()
    src = _src(tmp, bytes(4 * MB))
    real = sr._pread

    def pread(fd, off, n):
        if (off // 4096) % 2:                                  # un bloc de 4 Kio sur deux illisible
            raise OSError(5, "simulé")
        return real(fd, off, n)
    monkeypatch.setattr(sr, "_pread", pread)
    log = logger()
    rd = sr.SectorReader(src, chunk=4096, logger=log)
    rd.TRIM_MAX_FAILS = 1
    within(50, rd.run)
    zone = [l for l in warns(log) if "zone illisible" in l]
    assert len(zone) <= sr.SectorReader.LOG_BAD_MAX, len(zone)
    assert any("zones illisibles (premières : 0x1000" in l for l in log.lines), log.tail(5)


def _gz(tmp):
    vol, exp = synth.fat16_volume([{"name": "A", "ext": "BIN", "long": "debut.bin", "data": os.urandom(5000),
                                    "deleted": True}])
    raw = _src(tmp, vol)
    gz = os.path.join(tmp, "img.img.gz")
    imager.compress(raw, gz, block=MB)
    return gz, vol, exp


def test_image_gz_tronquee_lisible_jusqu_a_la_coupure():
    tmp = tempfile.mkdtemp()
    gz, vol, exp = _gz(tmp)
    with open(gz, "r+b") as f:
        f.truncate(os.path.getsize(gz) // 2)
    g = imager.GzImage(gz)
    assert g.read(0, 512) == vol[:512]
    with pytest.raises(OSError):
        g.read(len(vol) - 512, 512)
    log = logger()
    res = within(20, fu.recover, g, [(0, "v")], os.path.join(tmp, "out"), logger=log)
    with open(res[0]["dest"], "rb") as f:
        assert f.read() == exp["debut.bin"]
    assert imager.verify_gz(gz, "0" * 64) is False


@pytest.mark.parametrize("idx", ["{pas du json", "[]", '{"format": "mosaik-gz-index-1", "block": 0, "size": 1,'
                                 ' "offsets": [0], "end": 5}', '{"format": "mosaik-gz-index-1", "block": 4,'
                                 ' "size": 100, "offsets": [0, -3], "end": 5}'])
def test_index_gz_corrompu_refuse_proprement(idx):
    tmp = tempfile.mkdtemp()
    gz, _v, _e = _gz(tmp)
    with open(gz + ".idx", "w") as f:
        f.write(idx)
    with pytest.raises(ValueError):
        imager.GzImage(gz)


def test_source_totalement_illisible(monkeypatch):
    tmp = tempfile.mkdtemp()
    src = _src(tmp, bytes(MB))

    def pread(fd, off, n):
        raise OSError(5, "simulé")
    monkeypatch.setattr(sr, "_pread", pread)
    res = within(50, imager.Imager(src, os.path.join(tmp, "o.img"), verify=False, scrape_budget=2).run)
    assert res["bad_bytes"] == MB and not res["interrupted"]
    json.dumps(res)
