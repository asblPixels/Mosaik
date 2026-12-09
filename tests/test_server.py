"""Serveur local : l'interface et l'API répondent (jeton obligatoire), et les nouveaux outils
(partitions, image disque, santé, rapport client) fonctionnent de bout en bout par l'API."""
import html as _html
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

import pytest

import re as _re
VERSION = _re.search(r'VERSION = "(.+?)"', open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mosaik_app", "config.py"), encoding="utf-8").read()).group(1)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import synth  # noqa: E402


def _port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture(scope="module")
def server():
    tmp = tempfile.mkdtemp()
    port = _port()
    env = dict(os.environ, HOME=tmp, USERPROFILE=tmp)
    p = subprocess.Popen([sys.executable, os.path.join(ROOT, "mosaik.py"), "--no-browser", "--sans-root",
                          "--port", str(port), "--sortie", os.path.join(tmp, "sortie")],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    url = None
    t0 = time.time()
    while time.time() - t0 < 20:
        line = p.stdout.readline()
        if line.startswith("MOSAIK_URL "):
            url = line.split()[1]
            break
    assert url, "le serveur n'a pas démarré"
    tok = url.split("t=")[1]
    yield {"base": "http://127.0.0.1:%d" % port, "tok": tok, "tmp": tmp}
    p.terminate()
    p.wait(10)


def call(srv, path, body=None, tok=True):
    req = urllib.request.Request(srv["base"] + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"X-Mosaik-Token": srv["tok"] if tok else "", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
        return r.status, (json.loads(data) if "json" in r.headers.get("Content-Type", "") else data.decode("utf-8"))


def wait(srv, limit=60):
    t0 = time.time()
    while time.time() - t0 < limit:
        _, s = call(srv, "/api/status")
        if not s["running"] and s["phase"] in ("termine", "arrete", "erreur"):
            return s
        time.sleep(0.3)
    raise AssertionError("tâche trop longue")


def test_interface_et_securite(server):
    code, html = call(server, "/?t=" + server["tok"], tok=False)
    assert code == 200 and "Que voulez-vous faire" in html and "__TOKEN__" not in html and VERSION in html
    with pytest.raises(urllib.error.HTTPError) as e:
        call(server, "/api/info", tok=False)
    assert e.value.code == 403
    code, info = call(server, "/api/info")
    assert info["version"] == VERSION and "tiff" in info["families"] and info["groups"]
    with urllib.request.urlopen(server["base"] + "/fonts/PlusJakartaSans-Regular.woff2") as r:
        assert r.status == 200
    # page : jeton injecté dans la balise meta, CSP sans script en ligne
    with urllib.request.urlopen(server["base"] + "/?t=" + server["tok"]) as r:
        page, csp = r.read().decode("utf-8"), r.headers.get("Content-Security-Policy", "")
    assert '<meta name="mosaik-token" content="%s">' % server["tok"] in page
    contenu = _re.search(r'<meta name="mosaik-languages" content="([^"]+)">', page)
    assert contenu
    langues = json.loads(_html.unescape(contenu.group(1)))
    assert set(langues) == {"fr", "en", "nl"}
    for langue, dictionnaire in langues.items():
        with urllib.request.urlopen(server["base"] + "/ui/lang/" + langue + ".json") as r:
            assert dictionnaire == json.load(r)
        assert dictionnaire["nav.accueil"] != "nav.accueil"
    assert "script-src 'self'" in csp and "script-src 'self' 'unsafe-inline'" not in csp
    # style et scripts de l'interface : publics (sans jeton ni donnée personnelle), liste blanche de noms
    for path, mime in (("/ui/mosaik.css", "text/css"), ("/ui/js/base.js", "text/javascript"),
                       ("/ui/js/demarrage.js", "text/javascript"), ("/ui/lang/fr.json", "application/json"),
                       ("/ui/lang/nl.json", "application/json")):
        with urllib.request.urlopen(server["base"] + path) as r:
            body = r.read().decode("utf-8")
            assert r.status == 200 and r.headers["Content-Type"].startswith(mime) and server["tok"] not in body
    for path in ("/ui/../mosaik.py", "/ui/js/../../mosaik.py", "/ui/inconnu.js", "/ui/mosaik.html", "/ui/lang/de.json", "/ui/lang/../js/base.js"):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(server["base"] + path)
        assert e.value.code in (403, 404)
    code, outils = call(server, "/api/outils")
    cats = [c["id"] for c in outils["categories"]]
    assert cats == ["sauver", "reparer", "copier", "formater", "effacer", "surveiller"]
    assert {o["id"] for c in outils["categories"] for o in c["outils"]} >= {"recuperation", "image", "partitions",
                                                                              "sante", "effacement", "rapport", "tri"}


def _disk(tmp):
    vol, _ = synth.fat16_volume([{"name": "PHOTO~1", "ext": "JPG", "long": "Photo.jpg", "data": os.urandom(9000),
                                  "deleted": True}])
    d = bytearray(1024 * 1024) + bytearray(vol)
    d[0:512] = synth.mbr([(1024 * 1024, len(vol), 0x06)], len(d))
    p = os.path.join(tmp, "disque.img")
    with open(p, "wb") as f:
        f.write(d)
    return p


def test_partitions_image_sante_rapport(server):
    img = _disk(server["tmp"])
    _, a = call(server, "/api/partitions/analyze", {"source": img})
    assert a["scheme"] == "MBR" and a["partitions"][0]["fs"] == "FAT16"
    call(server, "/api/partitions/scan", {"source": img, "deep": False})
    s = wait(server)
    assert s["kind"] == "partitions" and s["result"]["candidates"][0]["fs"] == "FAT16"
    _, r = call(server, "/api/partitions/repair", {"source": img, "mode": "mbr", "target": "copy",
                                                  "chosen": s["result"]["candidates"]})
    assert r["ok"] and "reparee" in r["message"]
    dest = os.path.join(server["tmp"], "images")
    _, r = call(server, "/api/image/start", {"source": img, "dest": dest, "compress": True, "verify": True})
    s = wait(server)
    assert s["phase"] == "termine", s["log"]
    assert s["result"]["verified"] is True and s["result"]["final"].endswith(".img.gz")
    _, h = call(server, "/api/health?dev=" + img)
    assert h["available"] is False
    call(server, "/api/start", {"source": s["result"]["final"], "out": os.path.join(server["tmp"], "recup"),
                                "types": ["jpg"], "tsk": True, "carve": True})
    s = wait(server)
    assert s["phase"] == "termine" and any(f["origin"] == "Photo.jpg" for f in s["files"]), s["log"]
    _, r = call(server, "/api/report/client", {"client": "Test", "notes": "ok"})
    _, html = call(server, "/api/report/client")
    assert "Rapport de récupération" in html and "Photo.jpg" in html and "Test" in html


def test_selection_locale_authentifiee(server, tmp_path):
    (tmp_path / "sous-dossier").mkdir()
    (tmp_path / "disque.img").write_bytes(b"image")
    requete = "/api/selection?" + urllib.parse.urlencode({"path": str(tmp_path)})
    with pytest.raises(urllib.error.HTTPError) as erreur:
        call(server, requete, tok=False)
    assert erreur.value.code == 403
    _, contenu = call(server, requete)
    assert [e["nom"] for e in contenu["entrees"]] == ["sous-dossier", "disque.img"]
    _, contenu = call(server, requete + "&kind=folder")
    assert [e["nom"] for e in contenu["entrees"]] == ["sous-dossier"]
