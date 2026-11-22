"""Point d'entrée en ligne de commande de Mosaïk Turbo.

  mosaik turbo run  --source SOURCE --dest DOSSIER [options]
  mosaik turbo search "mots" --dest DOSSIER
  mosaik turbo open  "chemin"
"""
import argparse
import json
import os
import sys

from .dense_logger import DenseLogger


def build_parser():
    ap = argparse.ArgumentParser(prog="mosaik turbo", description="Mosaïk Turbo : trier, dédoublonner, indexer et rechercher")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run", help="lancer le pipeline complet")
    r.add_argument("--source", required=True, help="disque, partition, image, dossier ou partage réseau")
    r.add_argument("--dest", required=True, help="dossier de destination (arborescence propre)")
    r.add_argument("--deplacer", action="store_true", help="déplacer au lieu de copier (dossier source uniquement)")
    r.add_argument("--cle", help="phrase secrète (LUKS, BitLocker, VeraCrypt)")
    r.add_argument("--fichier-cle", help="fichier clé")
    r.add_argument("--sans-supprimes", action="store_true", help="n'extraire que les fichiers existants")
    r.add_argument("--verifier", action="store_true", help="vérifier le système de fichiers (sans modifier)")
    r.add_argument("--reparer", action="store_true", help="réparer (uniquement sur une image, jamais sur un disque)")
    g = r.add_argument_group("mode bit-à-bit (expert)")
    g.add_argument("--secteurs", action="store_true", help="forcer la lecture secteur par secteur")
    g.add_argument("--taille-secteur", type=int, default=512, choices=(512, 4096, 65536))
    g.add_argument("--offset-debut", default="0", help="ex. 0, 1M, 0x1F400")
    g.add_argument("--offset-fin", default=None)
    g.add_argument("--essais", type=int, default=1, help="nouvelles tentatives par secteur illisible")
    g.add_argument("--map", help="fichier .map (format ddrescue) pour reprendre une lecture")
    g.add_argument("--relancer-hs", action="store_true", help="ne relire que les zones HS (-) du .map")
    g.add_argument("--sans-signatures", action="store_true", help="pas de recherche par signature")
    g.add_argument("--taches", type=int, help="nombre de tâches parallèles (auto par défaut)")
    s = sub.add_parser("search", help="rechercher dans l'index")
    s.add_argument("requete", help='mots, filtres ext:pdf cat:Images >10M')
    s.add_argument("--dest", required=True, help="dossier contenant mosaik_index.sqlite")
    s.add_argument("--json", action="store_true")
    o = sub.add_parser("open", help="ouvrir l'explorateur sur un fichier")
    o.add_argument("chemin")
    return ap


def cfg_from_args(a):
    from .sector_reader import parse_offset
    return {"source": a.source, "dest": a.dest, "move": a.deplacer, "key": a.cle, "keyfile": a.fichier_cle,
            "include_deleted": not a.sans_supprimes, "check": a.verifier or a.reparer, "repair": a.reparer,
            "force_sectors": a.secteurs or a.relancer_hs, "sector_size": a.taille_secteur,
            "offset_start": parse_offset(a.offset_debut) if a.offset_debut else 0,
            "offset_end": parse_offset(a.offset_fin) if a.offset_fin else None,
            "retries": a.essais, "map_path": a.map, "retry_bad_only": a.relancer_hs,
            "carve": not a.sans_signatures, "workers": a.taches}


def main(argv=None):
    a = build_parser().parse_args(argv)
    if a.cmd == "run":
        from .pipeline import TurboRun
        os.makedirs(a.dest, exist_ok=True)
        log = DenseLogger("TURBO", sink=print, file=os.path.join(os.path.abspath(a.dest), "mosaik.log"))
        run = TurboRun(cfg_from_args(a), logger=log)
        try:
            run.run()
        except KeyboardInterrupt:
            run.stop()
        for k, p in run.reports.items():
            print("Rapport %s : %s" % (k.upper(), p))
        return 1 if run.error else 0
    if a.cmd == "search":
        from .index_locator import Index
        from .pipeline import INDEX_NAME
        idx = Index(os.path.join(a.dest, INDEX_NAME))
        res = idx.search(a.requete)
        if a.json:
            print(json.dumps(res, ensure_ascii=False, indent=1))
        else:
            for r in res:
                print("%s  %-10s %10s  %s" % ("EXISTE  " if r.get("exists") else "MANQUANT", r.get("category", "")[:10],
                                             r.get("size", ""), r.get("current_path", "")))
            print("%d résultat(s)" % len(res))
        return 0
    if a.cmd == "open":
        from .index_locator import locate_and_open
        return 0 if locate_and_open(a.chemin) else 1
    build_parser().print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
