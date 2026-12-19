"""Export du contenu des fichiers : lecture exacte, sans le cache de blocs de 1 Mio.
Un petit fichier ne doit plus coûter un bloc entier ; résultat et tolérance aux zones illisibles inchangés."""
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from mosaik_app.source import Source  # noqa: E402
from turbo import fs_undelete  # noqa: E402

MIO = 1024 * 1024


def _image(tmp_path, taille=4 * MIO, graine=7):
    data = random.Random(graine).randbytes(taille)
    p = tmp_path / "disque.img"
    p.write_bytes(data)
    return str(p), data


def _compter(src):
    demandes = []
    brut = src._pread

    def pread(n, off):
        demandes.append((off, n))
        return brut(n, off)
    src._pread = pread
    return demandes


def test_lecture_exacte_ne_lit_que_la_plage(tmp_path):
    chemin, data = _image(tmp_path)
    src = Source(chemin)
    try:
        demandes = _compter(src)
        assert src.read_exact(2 * MIO + 1234, 5000) == data[2 * MIO + 1234:2 * MIO + 6234]
        assert demandes == [(2 * MIO + 1234, 5000)]
        # read() garde son cache de blocs (métadonnées) : un bloc entier pour 5000 octets
        demandes.clear()
        assert src.read(3 * MIO + 10, 5000) == data[3 * MIO + 10:3 * MIO + 5010]
        assert demandes == [(3 * MIO, MIO)]
        # bornes : fin du support et hors du support
        assert src.read_exact(len(data) - 100, 5000) == data[-100:]
        assert src.read_exact(len(data), 10) == b"" and src.read_exact(-1, 10) == b""
    finally:
        src.close()


def test_export_petit_fichier_lit_sa_taille_et_pas_un_mio(tmp_path):
    chemin, data = _image(tmp_path)
    src = Source(chemin)
    try:
        demandes = _compter(src)
        entree = {"runs": [(1 * MIO + 4096, 8192), (None, 4096), (3 * MIO, 3000)], "size": 15288, "path": "a.pdf"}
        dest = tmp_path / "sortie" / "a.pdf"
        n = fs_undelete.extract(src, entree, str(dest))
        attendu = data[MIO + 4096:MIO + 12288] + bytes(4096) + data[3 * MIO:3 * MIO + 3000]
        assert n == len(attendu) and dest.read_bytes() == attendu
        assert sum(k for _o, k in demandes) == 8192 + 3000          # avant : 2 Mio (deux blocs de 1 Mio)
    finally:
        src.close()


def test_export_taille_valide_et_lecteur_sans_lecture_exacte(tmp_path):
    chemin, data = _image(tmp_path)
    entree = {"runs": [(MIO, 10000)], "size": 10000, "valid": 6000, "path": "b.bin"}
    attendu = data[MIO:MIO + 6000] + bytes(4000)
    src = Source(chemin)
    try:
        fs_undelete.extract(src, entree, str(tmp_path / "b1.bin"))
    finally:
        src.close()

    class Lecteur:                                   # autre lecteur (image, partition…) : chemin inchangé
        def read(self, off, n):
            return data[off:off + n]
    fs_undelete.extract(Lecteur(), entree, str(tmp_path / "b2.bin"))
    assert (tmp_path / "b1.bin").read_bytes() == attendu == (tmp_path / "b2.bin").read_bytes()


def test_zone_illisible_remplie_de_zeros_comme_avant(tmp_path):
    chemin, data = _image(tmp_path)
    src = Source(chemin)
    try:
        brut = src._pread
        mauvais = (MIO + 65536, MIO + 2 * 65536)               # une unité de 64 Kio illisible

        def pread(n, off):
            if off < mauvais[1] and mauvais[0] < off + n:
                raise OSError(5, "Input/output error")
            return brut(n, off)
        src._pread = pread
        b = src.read_exact(MIO, 3 * 65536)
        assert b == data[MIO:MIO + 65536] + bytes(65536) + data[MIO + 2 * 65536:MIO + 3 * 65536]
        assert src.bad_sectors == 65536 // 512
    finally:
        src.close()


def test_blocs_du_balayage_places_dans_le_cache(tmp_path):
    """Recherche par signature : les blocs que le balayage vient de lire ne sont pas redemandés au disque."""
    chemin, data = _image(tmp_path, taille=5 * MIO + 300)
    src = Source(chemin)
    try:
        src.prime(MIO // 2, data[MIO // 2:4 * MIO + 10])       # seuls les blocs 1, 2 et 3 sont entiers
        demandes = _compter(src)
        assert src.read(MIO + 5, 3 * MIO - 10) == data[MIO + 5:4 * MIO - 5]
        assert demandes == []
        assert src.read(10, 100) == data[10:110] and demandes == [(0, MIO)]   # bloc 0 incomplet : lu
        # dernier bloc, plus court que 1 Mio : accepté seulement s'il est complet
        demandes.clear()
        src.prime(5 * MIO, data[5 * MIO:])
        assert src.read(5 * MIO + 1, 50) == data[5 * MIO + 1:5 * MIO + 51] and demandes == []
    finally:
        src.close()
