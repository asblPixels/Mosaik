# -*- coding: utf-8 -*-
"""Volume NTFS dont le secteur de démarrage a disparu (reformatage, partition supprimée) :
Mosaïk retrouve la MFT sur le disque et récupère les fichiers avec leur nom."""
import os

from synth import CS, ntfs_volume
from turbo import fs_undelete


class Img:
    def __init__(self, data):
        self.data = data
        self.size = len(data)

    def read(self, off, n):
        return self.data[off:off + n]


def test_mft_retrouvee_sans_secteur_de_demarrage(tmp_path):
    files = [{"name": "photo.jpg", "data": os.urandom(9000), "deleted": True, "dir": "Vacances"},
             {"name": "note.txt", "data": b"bonjour", "deleted": True, "resident": True}]
    vol, expected = ntfs_volume(files)
    vol = bytearray(vol)
    vol[0:512] = bytes(512)                       # secteur de démarrage effacé
    vol[-512:] = bytes(512)                       # et sa copie de secours
    start = 3 * 1024 * 1024 + 512 * 7             # partition perdue, début non aligné sur le Mo
    disk = Img(os.urandom(start) + bytes(vol) + os.urandom(65536))
    assert fs_undelete.open_volume(disk, start) is None
    lost = fs_undelete.find_lost_ntfs(disk, block=1 << 20)
    assert [(s, cs) for s, cs, _, _ in lost] == [(start, CS)]
    s, cs, mft, rs = lost[0]
    out = fs_undelete.recover(disk, [(s, "ntfs_retrouve1", (cs, mft, rs))], str(tmp_path))
    got = {o["path"]: open(o["dest"], "rb").read() for o in out}
    assert got == expected


def test_rien_a_trouver():
    assert fs_undelete.find_lost_ntfs(Img(os.urandom(2 << 20)), block=1 << 20) == []
