"""Point d'entrée en ligne de commande de Mosaïk Turbo.

  mosaik turbo run  --source SOURCE --dest DOSSIER [options]
  mosaik turbo search "mots" --dest DOSSIER
  mosaik turbo open  "chemin"
  mosaik turbo effacer [DISQUE] [--methode M] [--confirmer "EFFACER <n° de série>"]
"""
import argparse
import json
import os
import sys

from .dense_logger import DenseLogger
from .sanitize import METHODS as SANITIZE_METHODS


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
    e = sub.add_parser("effacer", help="effacement sécurisé d'un SSD (DÉFINITIF) — sans --confirmer : plan seul")
    e.add_argument("disque", nargs="?", help="disque entier, ex. /dev/nvme0n1 ou /dev/sdb ; sans argument : liste")
    e.add_argument("--methode", choices=sorted(SANITIZE_METHODS),
                   help="méthode (par défaut : la plus sûre que le disque propose)")
    e.add_argument("--confirmer", metavar="PHRASE", help='phrase exacte « EFFACER <n° de série> » pour lancer')
    e.add_argument("--certificat", default=os.path.expanduser("~/Mosaik-effacements"),
                   help="dossier des certificats d'effacement")
    return ap


def cmd_effacer(a):
    from . import sanitize as s
    if not a.disque:
        for d in s.candidates():
            print("%-14s %10.1f Go  %-4s %-28s %-20s %s" % (
                d["path"], d["size"] / 1e9, "SSD" if d["ssd"] else "HDD", d["model"][:28], d["serial"][:20],
                "INTERDIT : " + " ; ".join(d["problems"]) if d["problems"] else "possible"))
        return 0
    try:
        plan = s.make_plan(a.disque, a.methode)
    except s.SanitizeError as e:
        print("Refusé : %s" % e)
        return 2
    print("Disque    : %s — %s (n° de série %s, %.1f Go)" % (plan["device"], plan["model"] or "?", plan["serial"],
                                                             plan["size"] / 1e9))
    print("Méthodes  : %s" % ", ".join(plan["methods"]))
    print("Choisie   : %s — garantie %s" % (plan["label"], plan["guarantee"]))
    for c in plan["commands"]:
        print("Commande  : %s" % " ".join(c))
    for n in plan["notes"]:
        print("Remarque  : %s" % n)
    if plan["problems"]:
        print("INTERDIT  : %s" % " ; ".join(plan["problems"]))
        return 2
    if not a.confirmer:
        print("\nRien n'a été effacé. Pour lancer l'effacement DÉFINITIF, relancez avec :")
        print('  --confirmer "%s"' % plan["confirm_phrase"])
        return 0
    log = DenseLogger("SANITIZE", sink=print)
    try:
        t = s.execute(plan["token"], a.confirmer, logger=log, report_dir=a.certificat)
    except s.SanitizeError as e:
        print("Refusé : %s" % e)
        return 2
    t.join()
    st = s.status()
    if st["result"] and st["result"].get("certificate"):
        print("Certificat : %s" % st["result"]["certificate"])
    return 0 if st["state"] == "termine" else 1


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
    if a.cmd == "effacer":
        return cmd_effacer(a)
    if a.cmd == "open":
        from .index_locator import locate_and_open
        return 0 if locate_and_open(a.chemin) else 1
    build_parser().print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
