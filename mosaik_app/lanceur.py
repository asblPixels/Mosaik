# -*- coding: utf-8 -*-
"""Lancement : options de la ligne de commande, mode texte (--cli), sous-commande
`mosaik turbo …`, élévation des droits (UAC sous Windows, pkexec/sudo/doas sous Linux)."""

import argparse
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import webbrowser

from . import etat
from .config import APP, ENTRY, HERE, VERSION, WINDOWS, FAMILIES, human
from .disques import same_physical_device
from .job import JOB
from .plateforme import is_admin
from .recuperation import run_scan
from .vie import serve


def cli(args):
    if same_physical_device(args.cli, args.sortie or etat.DEFAULT_OUT):
        sys.exit("Refusé : le dossier de sortie est sur le disque à récupérer.")
    types = [x.strip() for x in args.types.split(",") if x.strip()] if args.types else None
    inconnus = [x for x in types or [] if x not in FAMILIES]
    if inconnus:
        sys.exit("Types inconnus : %s. Types possibles : %s" % (", ".join(inconnus), ", ".join(FAMILIES)))
    cfg = {"source": args.cli, "out": args.sortie or etat.DEFAULT_OUT, "clone": args.cloner,
           "types": types,
           "aligned": not args.profond, "owner": None, "tsk": not args.sans_tsk,
           "carve": not args.sans_signatures, "hashdb": args.hachages}
    JOB.reset()
    JOB.running = True
    JOB.source = args.cli
    t = threading.Thread(target=run_scan, args=(cfg, JOB), daemon=True)
    t.start()
    shown = 0
    try:
        while t.is_alive():
            time.sleep(1)
            s = JOB.status()
            pct = 100.0 * s["pos"] / s["size"] if s["size"] else 0
            sys.stdout.write("\r  [%s] %5.1f %%  %s/s  fichiers : %d   " %
                             (s["phase"], pct, human(s["speed"]), s["total_files"]))
            sys.stdout.flush()
            for line in JOB.log[shown:]:
                sys.stdout.write("\n  " + line)
            shown = len(JOB.log)
    except KeyboardInterrupt:
        JOB.stop_flag = True
        t.join()
    print("\n  Résultat : %s" % JOB.out_dir)


def relaunch_as_admin_windows(argv):
    """Windows : redemande Mosaïk avec les droits administrateur (fenêtre UAC)."""
    import ctypes
    me = ENTRY
    py = sys.executable
    if py.lower().endswith("python.exe") and os.path.exists(py[:-10] + "pythonw.exe"):
        py = py[:-10] + "pythonw.exe"
    params = subprocess.list2cmdline(argv if getattr(sys, "frozen", False) else [me] + argv)
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", py, params, None, 1)
    if rc <= 32:
        print("Droits administrateur refusés. Pour analyser une image disque : mosaik --sans-root")
        return 1
    return 0


def relaunch_as_root(argv):
    """L'utilisateur lance Mosaïk normalement ; on demande le mot de passe
    administrateur (pkexec en graphique, sinon sudo), puis on ouvre le
    navigateur avec le compte de l'utilisateur."""
    me = ENTRY
    home = os.path.expanduser("~")
    extra = ["--owner", "%d:%d" % (os.getuid(), os.getgid()), "--no-browser",
             "--sortie", os.path.join(home, "Mosaik-recuperation")] + argv
    py = sys.executable or "python3"
    graphical = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    cmd = None
    if graphical and shutil.which("pkexec"):
        cmd = ["pkexec", py, me] + extra
    elif shutil.which("sudo"):
        cmd = ["sudo", py, me] + extra
    elif shutil.which("doas"):
        cmd = ["doas", py, me] + extra
    if not cmd:
        print("Impossible d'obtenir les droits administrateur (ni pkexec, ni sudo, ni doas).")
        print("Lancez : su -c '%s %s'" % (py, me))
        return 1
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, bufsize=1)
    opened = False
    try:
        for line in proc.stdout:
            if line.startswith("MOSAIK_URL ") and not opened:
                url = line.split(" ", 1)[1].strip()
                opened = True
                try:
                    webbrowser.open(url)
                except Exception:
                    pass
                continue
            sys.stdout.write(line)
            sys.stdout.flush()
        return proc.wait()
    except KeyboardInterrupt:
        try:
            proc.send_signal(signal.SIGINT)
        except Exception:
            pass
        return 0


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "demarrage":   # mosaik demarrage : réparer un Windows qui ne démarre plus
        sys.path.insert(0, HERE)
        from mosaik_outils.demarrage import cli as demarrage_cli
        if sys.stdout is None:                             # Mosaik.exe fenêtré : sortie via --journal uniquement
            sys.stdout = sys.stderr = open(os.devnull, "w")
        sys.exit(demarrage_cli(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "turbo":       # mosaik turbo run|search|open …
        sys.path.insert(0, HERE)
        from turbo.cli import main as turbo_main
        sys.exit(turbo_main(sys.argv[2:]))
    ap = argparse.ArgumentParser(prog="mosaik", description="%s — récupération visuelle de fichiers" % APP)
    ap.add_argument("--cli", metavar="SOURCE", help="mode texte : disque, partition ou image à analyser")
    ap.add_argument("--sortie", metavar="DOSSIER", help="dossier où enregistrer les fichiers")
    ap.add_argument("--types", help="familles de formats séparées par des virgules, parmi : " + ",".join(FAMILIES))
    ap.add_argument("--cloner", action="store_true", help="cloner d'abord le disque abîmé vers une image")
    ap.add_argument("--profond", action="store_true", help="chercher aussi hors des limites de secteur (plus lent)")
    ap.add_argument("--sans-tsk", action="store_true", help="ne pas utiliser The Sleuth Kit")
    ap.add_argument("--sans-signatures", action="store_true", help="ne pas faire la recherche par signature")
    ap.add_argument("--hachages", metavar="FICHIER", help="base de hachages (NSRL, md5sum…) pour repérer les fichiers connus")
    ap.add_argument("--sans-root", action="store_true", help="ne pas demander les droits (pour analyser une image)")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-browser", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--navigateur", dest="fenetre", action="store_false",
                    help="ouvrir l'interface dans le navigateur plutôt que dans sa propre fenêtre")
    ap.add_argument("--owner", help=argparse.SUPPRESS)
    ap.add_argument("--version", action="version", version="%s %s" % (APP, VERSION))
    args = ap.parse_args()

    if sys.stdout is None:                     # Mosaik.exe / pythonw : pas de console → journal
        logdir = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Mosaik")
        try:
            os.makedirs(logdir, exist_ok=True)
            sys.stdout = sys.stderr = open(os.path.join(logdir, "mosaik.log"), "w", encoding="utf-8", buffering=1)
        except OSError:
            sys.stdout = sys.stderr = open(os.devnull, "w")
    elif hasattr(sys.stdout, "reconfigure"):   # console Windows (cp1252) : pas de plantage sur les accents
        try:
            sys.stdout.reconfigure(errors="replace")
        except Exception:
            pass
    if sys.version_info < (3, 8):
        sys.exit("Python 3.8 ou plus récent est nécessaire.")
    if args.cli:
        return cli(args)
    if not is_admin() and not args.sans_root:
        passthru = [a for a in sys.argv[1:] if a not in ("--sans-root",)]
        if WINDOWS:
            sys.exit(relaunch_as_admin_windows(passthru))
        sys.exit(relaunch_as_root(passthru))
    serve(args)
