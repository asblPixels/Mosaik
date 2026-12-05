import os

from mosaik_outils import deverrouillage as d, plugin


def test_chercher(tmp_path):
    k = "123456-234567-345678-456789-567890-678901-789012-890123"
    (tmp_path / "BitLocker Recovery Key.txt").write_text(
        "Identifiant : 1A2B3C4D-1111-2222-3333-444455556666\nClé de récupération :\n" + k, encoding="utf-16")
    (tmp_path / "photo.jpg").write_bytes(k.encode())       # ignoré : pas un fichier texte
    r = d.chercher(str(tmp_path))
    assert r["ok"] and len(r["lignes"]) == 1 and k in r["lignes"][0] and "1A2B3C4D" in r["lignes"][0]
    assert not d.chercher(str(tmp_path / "absent"))["ok"]


def test_entrees_refusees(monkeypatch):
    called = []
    monkeypatch.setattr(d, "_run", lambda *a, **k: called.append(a) or (0, "", ""))
    assert not d.deverrouiller("E:", "")["ok"]
    if d.WINDOWS:
        assert not d.deverrouiller("E:; rm", "x")["ok"]
    else:
        assert not d.deverrouiller("/dev/sdb2; rm -rf /", "x")["ok"]
        assert d.deverrouiller("/dev/sdb2", "secret")["ok"]
        cmd, secret = called[-1]
        assert "--readonly" in cmd and "secret" not in cmd and secret == "secret"   # clé par l'entrée standard


def test_routes_verrouillees(monkeypatch):
    monkeypatch.setattr(plugin, "allowed", lambda fid: False)
    assert plugin._ecran({"id": "dechiffrement"})[0] == 403
    assert plugin._action({"id": "dechiffrement", "action": "lister"})[0] == 403
    assert plugin._ecran({"id": "inconnu"})[0] == 404
    monkeypatch.setattr(plugin, "allowed", lambda fid: True)
    code, e = plugin._ecran({"id": "dechiffrement"})
    assert code == 200 and e["actions"] and os.sep


def test_veracrypt(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(d, "_run", lambda *a, **k: called.append(a) or (0, "", ""))
    assert not d.veracrypt("-–option", "x")["ok"] and not d.veracrypt("/dev/sdb1", "")["ok"]
    if not d.WINDOWS:
        monkeypatch.setattr(d.os, "makedirs", lambda *a, **k: None)
        assert d.veracrypt("/dev/sdb1", "motdepasse")["ok"]
        cmd, secret = called[-1]
        assert "-m=ro" in cmd and "motdepasse" not in cmd and secret.strip() == "motdepasse"
