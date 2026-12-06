# -*- coding: utf-8 -*-
"""Cycle de vie : serveur local, fenêtre d'application (pywebview), instance unique,
arrêt automatique quand l'onglet est fermé (watchdog), arrêt propre."""

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import ThreadingHTTPServer

from . import etat
from .config import APP, HERE, VERSION, WINDOWS
from .job import JOB
from .plateforme import is_admin

LIFE = etat.LIFE


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def open_browser(url):
    """Ouvre le navigateur en tant qu'utilisateur normal (jamais en root)."""
    try:
        if WINDOWS or not is_admin():
            webbrowser.open(url)
            return
    except Exception:
        pass


# ═════════════════════════════════════════════════════════════════════════════
#  Cycle de vie : fenêtre d'application, instance unique, arrêt propre


IDLE_EXIT = int(os.environ.get("MOSAIK_IDLE_EXIT") or 150)       # mode navigateur : arrêt si l'onglet est fermé depuis 2 min 30 (et aucune tâche)


def instance_file():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "Mosaik", "instance.json")


def busy():
    """Une tâche tourne-t-elle (récupération, image, partitions, tri, effacement) ?"""
    try:
        if JOB.running or (etat.TURBO and etat.TURBO.running):
            return True
    except Exception:
        pass
    return False


def bye(code=0):
    """Arrêt immédiat et complet du processus (rien ne reste en mémoire)."""
    JOB.stop_flag = True
    try:
        with open(instance_file(), encoding="utf-8") as f:
            mine = json.load(f).get("pid") == os.getpid()
        if mine:                                  # fichier refermé avant suppression (obligatoire sous Windows)
            os.remove(instance_file())
    except Exception:
        pass
    try:
        sys.stdout.flush()
    except Exception:
        pass
    os._exit(code)


def close_window():
    w = LIFE["window"]
    if w:
        try:
            w.destroy()
        except Exception:
            pass


def focus_window():
    w = LIFE["window"]
    if w:
        try:
            # Pendant le chargement de la page, toucher à la fenêtre bloque WebView2 (et la croix ensuite) :
            # on attend que la page soit chargée.
            if not w.events.loaded.wait(15):
                return
            w.restore()
            w.show()            # pas de « on_top » : il fige WebView2 sous Windows (pywebview 6.2, vu par py-spy)
        except Exception:
            pass
    elif LIFE["url"]:
        open_browser(LIFE["url"])


def kill_pid(pid):
    if not pid or pid == os.getpid():
        return
    try:
        if WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10)
        else:
            os.kill(pid, signal.SIGKILL)
    except Exception:
        pass


def take_over_previous():
    """Un Mosaïk tourne déjà ? On remet sa fenêtre devant (True = ce lancement s'arrête).
    S'il ne répond plus (ancienne version restée en mémoire), on l'arrête et on continue."""
    try:
        with open(instance_file(), encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return False
    import urllib.request
    try:
        req = urllib.request.Request("http://127.0.0.1:%d/api/focus" % int(d["port"]), data=b"{}",
                                     headers={"X-Mosaik-Token": d["token"], "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as r:
            if r.status == 200:
                return True                       # sa fenêtre (ou son onglet) est remise au premier plan
    except Exception:
        pass
    kill_pid(d.get("pid"))                        # ancienne version restée en mémoire, ou bloquée : on la ferme
    time.sleep(0.5)
    return False


def write_instance(port):
    try:
        os.makedirs(os.path.dirname(instance_file()), exist_ok=True)
        with open(instance_file(), "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "port": port, "token": etat.TOKEN, "version": VERSION}, f)
    except OSError:
        pass


def idle_watchdog():
    """Mode navigateur : quand l'onglet est fermé et qu'aucune tâche ne tourne, Mosaïk s'arrête seul."""
    while True:
        time.sleep(min(15, IDLE_EXIT / 3))
        if LIFE["ping"] and time.time() - LIFE["ping"] > IDLE_EXIT and not busy():
            print("Onglet fermé : arrêt de Mosaïk.", flush=True)
            bye()


def ask_quit_while_busy():
    """Fermeture de la fenêtre pendant une tâche : on demande confirmation (boîte Windows native)."""
    if not busy():
        return True
    msg = "Une tâche est en cours. Quitter Mosaïk quand même ?\n\nLes fichiers déjà récupérés sont conservés."
    if WINDOWS:
        try:
            import ctypes
            return ctypes.windll.user32.MessageBoxW(None, msg, APP, 0x4 | 0x30 | 0x40000) == 6   # Oui/Non, avertissement, premier plan
        except Exception:
            return True
    return True


WEBVIEW2_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"     # installateur officiel « Evergreen »


def webview2_installed():
    import winreg
    for root, base in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients"),
                       (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients"),
                       (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\EdgeUpdate\Clients")):
        try:
            with winreg.OpenKey(root, base + "\\" + WEBVIEW2_GUID) as k:
                if winreg.QueryValueEx(k, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            pass
    return False


def ensure_webview2():
    """Windows sans WebView2 (fréquent sur Windows 10) : l'installe depuis Microsoft, une seule fois,
    après vérification de la signature Microsoft. Sans réseau : repli sur le navigateur."""
    if webview2_installed():
        return True
    import subprocess
    import tempfile
    import urllib.request
    print("WebView2 absent : installation du composant Microsoft pour la fenêtre de Mosaïk…", flush=True)
    try:
        path = os.path.join(tempfile.mkdtemp(prefix="mosaik-"), "MicrosoftEdgeWebview2Setup.exe")
        with urllib.request.urlopen(WEBVIEW2_URL, timeout=60) as r, open(path, "wb") as f:
            f.write(r.read(20 * 1024 * 1024))
        ps = ("$s = Get-AuthenticodeSignature -LiteralPath $env:MOSAIK_SETUP; "
              "if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match 'O=Microsoft Corporation') { 'ok' }")
        chk = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                             timeout=60, env=dict(os.environ, MOSAIK_SETUP=path), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if chk.stdout.strip() != "ok":
            print("WebView2 : signature Microsoft non valide, installation annulée.", flush=True)
            return False
        subprocess.run([path, "/silent", "/install"], timeout=600)
    except Exception as e:
        print("WebView2 : installation impossible (%s)." % e, flush=True)
        return False
    return webview2_installed()


def run_window(url):
    """Ouvre Mosaïk dans sa propre fenêtre d'application (moteur Edge WebView2 sous Windows).
    Bloque jusqu'à la fermeture. Renvoie False si c'est impossible (on passera alors par le navigateur)."""
    if os.environ.get("MOSAIK_NAVIGATEUR"):
        return False
    try:
        import faulthandler
        faulthandler.enable(file=sys.stdout, all_threads=True)
        import logging
        logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="[fenetre] %(name)s %(levelname)s %(message)s")
        if WINDOWS and not ensure_webview2():
            print("WebView2 absent : ouverture dans le navigateur.", flush=True)
            return False
        # Le carillon de l'animation d'ouverture doit pouvoir jouer sans clic préalable.
        os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--autoplay-policy=no-user-gesture-required")
        import webview
        if WINDOWS:
            from webview.platforms import winforms
            if getattr(winforms, "renderer", "") != "edgechromium":
                print("WebView2 absent : ouverture dans le navigateur.", flush=True)
                return False
        elif not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return False
    except Exception as e:
        print("Fenêtre d'application indisponible (%s) : ouverture dans le navigateur." % e, flush=True)
        return False
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        win = webview.create_window(APP, url, width=1320, height=860, min_size=(960, 620),
                                    background_color="#F5F7F8", text_select=True)
        win.events.closing += lambda: ask_quit_while_busy()
        LIFE["window"] = win
        store = os.path.join(os.path.dirname(instance_file()), "fenetre")
        icon = os.path.join(HERE, "assets", "mosaik.ico" if WINDOWS else "mosaik-256.png")   # WinForms n'accepte que .ico
        print("Fenêtre d'application ouverte.", flush=True)
        webview.start(debug=bool(os.environ.get("MOSAIK_DEBUG")), private_mode=False, storage_path=store, icon=icon if os.path.exists(icon) else None)
        print("Fenêtre d'application fermée.", flush=True)
    except Exception as e:
        LIFE["window"] = None
        print("Fenêtre d'application impossible (%s) : ouverture dans le navigateur." % e, flush=True)
        return False
    return True


def serve(args):
    from .api.serveur import Handler
    if args.owner:
        uid, gid = (int(x) for x in args.owner.split(":"))
        etat.OWNER = (uid, gid)
    if args.sortie:
        etat.DEFAULT_OUT = args.sortie
    if not args.no_browser and not args.port and take_over_previous():
        print("Mosaïk est déjà ouvert : sa fenêtre est remise au premier plan.", flush=True)
        return
    from . import pro
    pro.load()
    port = args.port or free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    url = "http://127.0.0.1:%d/?t=%s" % (port, etat.TOKEN)
    LIFE["url"] = url
    write_instance(port)
    print("MOSAIK_URL " + url, flush=True)
    print("\n  %s %s — Pixel's ASBL" % (APP, VERSION))
    print("  Interface : %s" % url)
    print("  (Ctrl+C pour quitter)\n", flush=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    if not args.no_browser and getattr(args, "fenetre", True) and run_window(url):
        bye()                                     # fenêtre fermée : tout s'arrête, rien ne reste en mémoire
    if not args.no_browser:
        open_browser(url)
    threading.Thread(target=idle_watchdog, daemon=True).start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
