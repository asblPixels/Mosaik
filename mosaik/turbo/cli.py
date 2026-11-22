"""Point d'entrée en ligne de commande : ``run`` (trier) et ``search`` (chercher).

  python -m mosaik.turbo.cli run SOURCE --dest DOSSIER [options]
  python -m mosaik.turbo.cli search "facture 2023" --dest DOSSIER [--open ID]
"""
import argparse
import json
import os
import sys

from . import __version__
from .carving import make_carver
from .index_locator import INDEX_NAME, Index, locate_and_open
from .pipeline import Pipeline
from .reporter import human


def build_parser(prog="mosaik-turbo"):
    ap = argparse.ArgumentParser(prog=prog, description="Mosaïk — tri, déduplication et indexation")
    ap.add_argument("--version", action="version", version="Mosaïk %s" % __version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="trier et indexer une source")
    r.add_argument("source", help="dossier, disque, partition, image (.img/.dd/.iso) ou smb:// nfs:// sftp://")
    r.add_argument("--dest", "--sortie", required=True, help="dossier de destination (arborescence propre)")
    r.add_argument("--move", action="store_true", help="déplacer au lieu de copier (sources dossier uniquement)")
    r.add_argument("--workers", type=int, help="nombre de workers (auto par défaut)")
    r.add_argument("--no-dedup", action="store_true", help="désactiver la déduplication")
    r.add_argument("--key-file", help="fichier contenant la clé / phrase de passe (LUKS, BitLocker, VeraCrypt)")
    r.add_argument("--net-user", help="utilisateur du partage réseau")
    r.add_argument("--net-password-file", help="fichier contenant le mot de passe réseau")
    r.add_argument("--check", action="store_true", help="vérifier le système de fichiers (sans écriture)")
    r.add_argument("--repair", action="store_true", help="réparer (uniquement sur la copie secteur)")
    r.add_argument("--fs", help="forcer le type de système de fichiers (ex. jfs, ext4, ntfs)")
    x = r.add_argument_group("Mode Bit-à-Bit (expert)")
    x.add_argument("--sector-mode", action="store_true", help="lire d'abord secteur par secteur vers une image")
    x.add_argument("--sector-size", type=int, default=512, choices=(512, 4096, 65536))
    x.add_argument("--offset-start", default="0", help="début (décimal, 0x hexadécimal, K/M/G)")
    x.add_argument("--offset-end", help="fin exclue (décimal, 0x hexadécimal, K/M/G)")
    x.add_argument("--retries", type=int, default=2, help="nouvelles tentatives par secteur")
    x.add_argument("--map", dest="map_path", help="fichier .map de reprise (compatible ddrescue)")
    x.add_argument("--retry-bad", action="store_true", help="relire les zones HS (-) du .map")
    x.add_argument("--no-carve", action="store_true", help="pas de recherche par signature")
    x.add_argument("--json", action="store_true", help="afficher le résultat final en JSON")
    s = sub.add_parser("search", help="chercher dans l'index")
    s.add_argument("query", nargs="?", default="")
    s.add_argument("--dest", "--index", required=True, help="dossier de destination ou fichier d'index")
    s.add_argument("--category")
    s.add_argument("--ext")
    s.add_argument("--limit", type=int, default=50)
    s.add_argument("--open", type=int, metavar="ID", help="ouvrir l'explorateur sur ce fichier")
    s.add_argument("--json", action="store_true")
    return ap


def _read_secret(path):
    if not path:
        return None
    with open(os.path.expanduser(path), "rb") as f:
        return f.read().rstrip(b"\r\n")


def cmd_run(a):
    cfg = {"source": a.source, "dest": a.dest, "move": a.move, "workers": a.workers, "dedup": not a.no_dedup,
           "key": _read_secret(a.key_file), "net_user": a.net_user,
           "net_password": (_read_secret(a.net_password_file) or b"").decode() or None,
           "check": a.check, "repair": a.repair, "fs": a.fs, "sector_mode": a.sector_mode,
           "sector_size": a.sector_size, "offset_start": a.offset_start, "offset_end": a.offset_end,
           "retries": a.retries, "map_path": a.map_path, "retry_bad": a.retry_bad, "carve": not a.no_carve}
    p = Pipeline(cfg, carver=make_carver() if not a.no_carve else None, stream=sys.stdout)
    st = p.run()
    if a.json:
        print(json.dumps(st["result"], ensure_ascii=False, indent=2))
    elif st["report"]:
        res = st["result"]
        print("\n%d fichiers · %s · %d doublons · rapport : %s" % (res.get("files", 0), human(res.get("bytes")),
                                                               res.get("duplicates", 0), st["report"].get("html")))
    return 0 if st["phase"] == "termine" else 1


def _index_path(p):
    return p if p.endswith((".sqlite", ".db")) else os.path.join(p, INDEX_NAME)


def cmd_search(a):
    path = _index_path(a.dest)
    if not os.path.exists(path):
        print("Index introuvable : %s" % path, file=sys.stderr)
        return 2
    idx = Index(path)
    try:
        if a.open is not None:
            row = idx.get(a.open)
            if not row:
                print("Identifiant inconnu : %d" % a.open, file=sys.stderr)
                return 2
            res = locate_and_open(row["current_path"])
            print(("EXISTE · OUVERT" if res["exists"] else "MANQUANT") + "  " + row["current_path"])
            return 0 if res["exists"] else 1
        rows = idx.search(a.query, a.category, a.ext, limit=a.limit)
    finally:
        idx.close()
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    for r in rows:
        print("%6d  %-8s  %-14s %9s  %s" % (r["id"], r["presence"], r["category"], human(r["size"]), r["current_path"]))
    print("%d résultat(s)" % len(rows))
    return 0


def main(argv=None, prog="mosaik-turbo"):
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(errors="replace")
        except Exception:
            pass
    a = build_parser(prog).parse_args(argv)
    return cmd_run(a) if a.cmd == "run" else cmd_search(a)


if __name__ == "__main__":
    sys.exit(main())
