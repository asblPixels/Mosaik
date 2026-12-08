import bz2
import lzma
import zlib

import pytest

from mosaik_app.carving.decompression import FENETRE, blocs, verifier_bloc


@pytest.mark.parametrize("codec", [zlib, bz2, lzma])
def test_sortie_bornee_et_fin_du_flux(codec):
    donnees = b"x" * (4 * FENETRE + 13)
    dec = codec.decompressobj() if codec is zlib else (
        bz2.BZ2Decompressor() if codec is bz2 else lzma.LZMADecompressor())
    sortie = list(blocs(dec, codec.compress(donnees) + b"apres"))
    assert max(map(len, sortie)) <= FENETRE
    assert b"".join(sortie) == donnees
    assert dec.eof and dec.unused_data == b"apres"


def test_taille_zip_depassee():
    with pytest.raises(zlib.error):
        verifier_bloc(zlib.decompressobj(), zlib.compress(b"x" * (2 * FENETRE)), 0, 0, FENETRE)


def test_arret_durant_un_bloc_compresse():
    from mosaik_app.carving.decompression import ArretDecompression

    dec = zlib.decompressobj()
    arret = False
    flux = blocs(dec, zlib.compress(b"x" * (4 * FENETRE)), lambda: arret)
    assert len(next(flux)) == FENETRE
    arret = True
    with pytest.raises(ArretDecompression):
        next(flux)
    assert not dec.eof
