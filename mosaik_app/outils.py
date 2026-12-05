# -*- coding: utf-8 -*-
"""Boîte à outils : catégories et inventaire des outils de Mosaïk.

Chaque outil appartient à une catégorie. Les contrôleurs de l'API (mosaik_app/api/) déclarent
leurs routes avec l'identifiant de l'outil qu'elles servent (`@route(..., outil="image")`) ;
l'interface pourra construire sa boîte à outils à partir de GET /api/outils.

Ajouter un outil : une entrée dans OUTILS (catégorie existante), un contrôleur dans api/,
puis sa page dans l'interface (ui/js/). Une catégorie sans outil n'est pas affichée.
"""

# (identifiant, libellé, description courte) — ordre d'affichage
CATEGORIES = [
    ("sauver", "Sauver", "Retrouver des fichiers supprimés, perdus ou sur un disque abîmé."),
    ("reparer", "Réparer et vérifier", "Diagnostiquer et réparer les tables de partitions, vérifier un support."),
    ("copier", "Copier, cloner, découper", "Copier un disque secteur par secteur, cloner, découper une image."),
    ("formater", "Formater et partitionner", "Préparer un support : partitions et systèmes de fichiers."),
    ("effacer", "Effacer et détruire", "Effacer définitivement un disque avant de le donner ou de le recycler."),
    ("surveiller", "Surveiller", "Santé des disques (SMART) et rapports pour le client."),
]

# Outils existants : identifiant -> (catégorie, libellé). Aucun outil nouveau ici.
OUTILS = {
    "recuperation": ("sauver", "Récupération de fichiers"),
    "tri": ("sauver", "Organiser & rechercher"),
    "partitions": ("reparer", "Partitions : analyse, recherche et réparation"),
    "image": ("copier", "Image disque"),
    "effacement": ("effacer", "Effacement sécurisé"),
    "sante": ("surveiller", "Santé du disque"),
    "rapport": ("surveiller", "Rapport client"),
    "historique": ("surveiller", "Historique des interventions"),
}

_IDS = {c[0] for c in CATEGORIES}
assert all(cat in _IDS for cat, _ in OUTILS.values()), "catégorie inconnue dans OUTILS"


def inventaire():
    """Catégories dans l'ordre d'affichage, chacune avec ses outils (liste éventuellement vide)."""
    return [{"id": cid, "label": label, "description": desc,
             "outils": [{"id": oid, "label": lbl} for oid, (cat, lbl) in OUTILS.items() if cat == cid]}
            for cid, label, desc in CATEGORIES]
