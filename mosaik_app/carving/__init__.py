# -*- coding: utf-8 -*-
"""Moteur de recherche profonde (carving) : retrouve les fichiers par leur signature et
recolle les fichiers fragmentés.

Ajouter un format : un carveur (méthode) dans le module de sa famille (images, documents,
multimedia, archives), sa signature dans signatures.py, sa famille dans config.FAMILIES /
FAMILY_GROUPS, et un cas dans tests/test_carving_formats.py. Les formats simples (signature, taille lue
dans l'en-tête ou marqueur de fin) s'ajoutent d'une ligne dans la table generiques.FORMATS.
"""

from .fragments import Layout, Carved, GapSearch
from .octets import u16be, u32be, u16le, u32le, HEADER_SIGS, looks_like_header
from .signatures import SIGNATURES
from .images import ImagesCarvers
from .documents import DocumentsCarvers
from .multimedia import MultimediaCarvers
from .archives import ArchivesCarvers
from .cameras import CamerasCarvers
from .messagerie import MessagerieCarvers
from .generiques import GeneriquesCarvers
from .chiffres import detecter_chiffre

__all__ = ["Layout", "Carved", "GapSearch", "Carvers", "SIGNATURES", "HEADER_SIGS", "looks_like_header",
           "u16be", "u32be", "u16le", "u32le", "detecter_chiffre"]


class Carvers(ImagesCarvers, DocumentsCarvers, MultimediaCarvers, ArchivesCarvers, CamerasCarvers,
              MessagerieCarvers, GeneriquesCarvers):
    """Un carveur par famille : getattr(carvers, famille)(position) -> Carved ou None."""

    def __init__(self, src, gaps, stop=None):
        self.src = src
        self.gaps = gaps
        self.stop = stop
