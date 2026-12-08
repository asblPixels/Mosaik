"""Validation de flux compressés avec une fenêtre de sortie bornée."""

FENETRE = 64 * 1024
MEMOIRE_LZMA = 128 * 1024 * 1024


class ArretDecompression(Exception):
    """Le scan a demandé l'arrêt entre deux blocs."""


def blocs(dec, entree, stop=None):
    """Consomme une tranche d'entrée et vide la sortie par blocs."""
    zlib = hasattr(dec, "unconsumed_tail")
    while not dec.eof:
        if stop and stop():
            raise ArretDecompression
        sortie = dec.decompress(entree, FENETRE)
        yield sortie
        if dec.eof:
            return
        if zlib:
            entree = dec.unconsumed_tail
            if not entree and len(sortie) < FENETRE:
                return
        elif dec.needs_input:
            return
        else:
            entree = b""


def verifier_bloc(dec, entree, crc, taille, attendue, stop=None):
    """Met à jour le contrôle ZIP en rejetant tout dépassement de la taille annoncée."""
    import zlib

    for sortie in blocs(dec, entree, stop) if dec is not None else (entree,):
        taille += len(sortie)
        if taille > attendue:
            raise zlib.error("taille ZIP dépassée")
        crc = zlib.crc32(sortie, crc)
    return crc, taille
