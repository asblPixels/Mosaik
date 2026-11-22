"""Mosaïk Turbo : transforme un chaos de données (récupérations brutes, supports
endommagés, clés USB, volumes serveurs, systèmes de fichiers exotiques ou
verrouillés) en une arborescence propre, dédupliquée, indexée, avec un rapport.

Uniquement la bibliothèque standard de Python (>= 3.8). Les outils système
(mount, cryptsetup, tsk_recover, 7z, fsck…) sont utilisés s'ils sont présents.
Toutes les sources sont ouvertes en lecture seule (RO) par défaut.
"""

__version__ = "2.3.0"
