# -*- coding: utf-8 -*-
"""Mosaïk — récupérateur visuel de fichiers pour disques endommagés ou fragmentés.
Pixel's ASBL — https://www.asblpixels.be

Paquet de l'application (le point d'entrée reste mosaik.py). Carte du code : CONTRIBUTING.md.

  config        version, chemins, constantes, familles de formats
  plateforme    Linux / Windows : droits, lectures alignées, taille des disques
  source        lecture seule tolérante aux secteurs illisibles
  carving/      recherche profonde par signature et recollage des fragments
  sleuthkit     The Sleuth Kit (facultatif), empreintes, bases de hachages
  disques       liste des disques, sécurité « même disque », outils externes, SMART
  job           tâche en cours (état, journal, mosaïque)
  clonage       ddrescue ou moteur intégré
  recuperation  moteur de récupération (run_scan)
  outils        boîte à outils : catégories et inventaire
  etat          état partagé du serveur (jeton, dossier de sortie, tri en cours…)
  api/          serveur HTTP local et contrôleurs par domaine
  vie           fenêtre, instance unique, watchdog, arrêt propre
  lanceur       ligne de commande, mode texte, élévation des droits

Aucune dépendance : uniquement la bibliothèque standard de Python 3 (>= 3.8).
"""

# Exe Windows sans console : aucun processus enfant (smartctl, outils TSK, PowerShell…) ne doit ouvrir de fenêtre noire.
import os as _os, sys as _sys, subprocess as _sp
if _os.name == "nt" and getattr(_sys, "frozen", False):
    class _Popen(_sp.Popen):
        def __init__(self, *a, **k):
            k["creationflags"] = k.get("creationflags", 0) | 0x08000000      # CREATE_NO_WINDOW
            super().__init__(*a, **k)
    _sp.Popen = _Popen
    # Outils natifs embarqués dans l'exe (smartctl…) : trouvés en priorité, rien à installer.
    _emb = _os.path.join(getattr(_sys, "_MEIPASS", ""), "outils")
    if _os.path.isdir(_emb):
        _os.environ["PATH"] = _emb + _os.pathsep + _os.environ.get("PATH", "")
