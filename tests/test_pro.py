# -*- coding: utf-8 -*-
"""Branchement facultatif de Mosaïk Pro : sans mosaik_pro rien ne change ; avec, seulement /api/pro/*."""
import sys
import types

from mosaik_app import pro
from mosaik_app.api import serveur  # noqa: F401  (enregistre les routes de Basic)
from mosaik_app.api.routes import ROUTES
from mosaik_app.job import JOB


def test_outils_avances_charges():
    assert pro.load() is True
    assert "/api/pro/outil/ecran" in ROUTES["GET"] and "/api/pro/surveillance" in ROUTES["GET"]


def test_avec_pro(monkeypatch):
    seen = {}

    def register(app):
        app.add_route("GET", "/api/pro/x", lambda body: (200, {"q": body}))
        app.add_route("POST", "/api/pro/y", lambda body: (200, body))
        app.add_route("GET", "/api/info", lambda body: (200, {}))      # refusé : route de Basic
        app.add_route("GET", "/api/autre", lambda body: (200, {}))     # refusé : hors /api/pro/
        app.add_tool({"id": "t", "name": "T", "panel": "<script>alert(1)</script>"})
        seen["app"] = app
        return True

    monkeypatch.setitem(sys.modules, "mosaik_outils", types.SimpleNamespace(register=register))
    pro.TOOLS.clear()
    info = ROUTES["GET"]["/api/info"]
    try:
        assert pro.load() is True
        assert ROUTES["GET"]["/api/pro/x"]({"a": ["1"], "b": []}) == (200, {"q": {"a": "1"}})
        assert ROUTES["POST"]["/api/pro/y"](None) == (200, {})
        assert ROUTES["GET"]["/api/info"] is info and "/api/autre" not in ROUTES["GET"]
        assert pro.TOOLS == [{"id": "t", "name": "T"}]          # pas de HTML venu du module
        app = seen["app"]
        app.pause_job()
        assert JOB.paused and JOB.status()["paused"]
        app.resume_job()
        assert JOB.should_stop() is False
    finally:
        ROUTES["GET"].pop("/api/pro/x", None)
        ROUTES["POST"].pop("/api/pro/y", None)
        pro.TOOLS.clear()
        JOB.reset()


def test_pro_casse(monkeypatch):
    def register(app):
        raise RuntimeError("module abîmé")
    monkeypatch.setitem(sys.modules, "mosaik_outils", types.SimpleNamespace(register=register))
    assert pro.load() is False


def test_arret_pendant_pause():
    JOB.reset()
    JOB.paused, JOB.stop_flag = True, True
    assert JOB.should_stop() is True       # ne reste pas bloqué
    JOB.reset()


def test_set_turbo(monkeypatch):
    import turbo.imager as ti
    monkeypatch.setattr(ti, "compress", ti.compress)        # restauré après le test
    monkeypatch.setattr(ti, "hash_file", ti.hash_file)
    fast = lambda *a, **k: "ultra"
    pro.App().set_turbo("compress", fast)
    pro.App().set_turbo("Imager", fast)                     # refusé : hors liste
    assert ti.compress is fast and not hasattr(ti, "Imager") or ti.Imager is not fast


def test_hexa(tmp_path):
    from mosaik_app.api import hexa
    p = tmp_path / "d.img"
    p.write_bytes(b"\x00" * 512 + b"MOSAIK" + b"\xff" * 1018)
    d = hexa.dump(str(p), 600)
    assert d["offset"] == 512 and d["lines"][0].startswith("000000000200  4D 4F 53 41 49 4B") and "MOSAIK" in d["lines"][0]
    assert hexa._hex({"src": ["/etc/passwd-inexistant"]})[0] == 400
