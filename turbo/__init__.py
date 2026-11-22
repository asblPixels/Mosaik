"""Mosaïk Turbo — remise en ordre des données récupérées.

Pipeline : source (disque, image, dossier, partage réseau, volume chiffré)
→ accès en lecture seule → tri par type réel → dédoublonnage → index SQLite
→ recherche instantanée → rapport HTML / JSON / TXT.
"""
__all__ = ["dense_logger", "crypto_lock", "mounter", "fs_universal", "repair_runner",
           "sector_reader", "classifier", "index_locator", "reporter", "perf", "cli"]
