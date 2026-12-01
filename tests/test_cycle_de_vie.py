"""Cycle de vie : instance unique, arrêt quand l'onglet est fermé, bouton Quitter, ancienne instance orpheline."""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def env(tmp, **kw):
    e = dict(os.environ, LOCALAPPDATA=tmp, MOSAIK_NAVIGATEUR="1", BROWSER="true", **kw)
    e.pop("DISPLAY", None)
    e.pop("WAYLAND_DISPLAY", None)
    return e


def launch(tmp, **kw):
    return subprocess.Popen([sys.executable, os.path.join(ROOT, "mosaik.py"), "--sans-root"],
                            env=env(tmp, **kw), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def instance(tmp, timeout=10):
    f = os.path.join(tmp, "Mosaik", "instance.json")
    for _ in range(int(timeout * 10)):
        if os.path.exists(f):
            try:
                return json.load(open(f, encoding="utf-8"))
            except ValueError:
                pass
        time.sleep(0.1)
    raise AssertionError("instance.json absent")


def call(d, path, post=False):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (d["port"], path), data=b"{}" if post else None,
                                 headers={"X-Mosaik-Token": d["token"], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read().decode("utf-8"))


def gone(p, timeout):
    try:
        p.wait(timeout)
        return True
    except subprocess.TimeoutExpired:
        return False


def test_instance_unique_et_onglet_ferme():
    with tempfile.TemporaryDirectory() as tmp:
        p = launch(tmp, MOSAIK_IDLE_EXIT="4")
        try:
            d = instance(tmp)
            assert call(d, "/api/ping")["ok"]
            second = launch(tmp)
            assert gone(second, 15), "le 2e lancement doit rendre la main au 1er"
            assert p.poll() is None, "le 1er Mosaïk doit rester ouvert"
            assert gone(p, 20), "onglet fermé et aucune tâche : Mosaïk doit s'arrêter seul"
            assert not os.path.exists(os.path.join(tmp, "Mosaik", "instance.json"))
        finally:
            p.kill()


def test_quitter_arrete_le_processus():
    with tempfile.TemporaryDirectory() as tmp:
        p = launch(tmp)
        try:
            d = instance(tmp)
            assert call(d, "/api/quit", post=True)["ok"]
            assert gone(p, 10), "Quitter doit terminer le processus"
        finally:
            p.kill()


def test_ancienne_instance_orpheline_remplacee():
    with tempfile.TemporaryDirectory() as tmp:
        old = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        os.makedirs(os.path.join(tmp, "Mosaik"))
        json.dump({"pid": old.pid, "port": 9, "token": "x"}, open(os.path.join(tmp, "Mosaik", "instance.json"), "w"))
        p = launch(tmp)
        try:
            assert gone(old, 15), "l'ancienne instance qui ne répond plus doit être arrêtée"
            for _ in range(100):
                if instance(tmp)["pid"] == p.pid:
                    break
                time.sleep(0.1)
            assert instance(tmp)["pid"] == p.pid
        finally:
            p.kill()
            old.kill()
