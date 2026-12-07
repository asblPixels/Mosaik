import os
import re
import struct
import zlib

import pytest

from mosaik_outils import destruction


def _png(w, h, ctype, px):
    def chunk(k, b):
        return struct.pack(">I", len(b)) + k + b + struct.pack(">I", zlib.crc32(k + b) & 0xFFFFFFFF)
    n = {2: 3, 6: 4}[ctype]
    raw = b"".join(b"\x00" + px * w for _ in range(h))
    assert len(px) == n
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, ctype, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class FakeSanitize:
    """Effacement simulé : même interface que turbo.sanitize de Mosaïk Basic."""

    def __init__(self):
        self.state, self.result, self.calls = "inactif", None, []

    def inspect(self, dev):
        return {"device": dev, "model": "Samsung SSD 860", "serial": "S3Z9NB0K", "size": 500107862016,
                "rotational": False, "transport": "ata"}

    def safety_problems(self, dev, protected):
        return []

    def make_plan(self, dev, method, protected):
        return {"method": "ata-secure-erase", "label": "ATA Secure Erase", "guarantee": "élevée",
                "confirm_phrase": "EFFACER S3Z9NB0K", "token": "jeton", "commands": [["hdparm"]]}

    def execute(self, token, confirm, logger=None, report_dir=None, protected_paths=()):
        self.calls.append((token, confirm, logger, report_dir))
        self.state = "termine"
        self.result = {"serial": "S3Z9NB0K", "label": "ATA Secure Erase", "guarantee": "élevée",
                       "started": "2026-12-04T10:00:00", "finished": "2026-12-04T10:05:00",
                       "verification": {"changed": 64, "comparable": 64, "zeros_after": 64, "ok": True}}

    def status(self):
        return {"state": self.state, "message": "", "result": self.result}


class FakeHealth:
    @staticmethod
    def check(dev):
        return {"verdict": "bon", "title": "Disque en bonne santé", "source": "smartctl"}


class App:
    def __init__(self):
        self.routes = {}

    def add_route(self, method, path, handler):
        self.routes[(method, path)] = handler

    def call(self, method, etape, body=None):
        return self.routes[(method, "/api/pro/destruction/" + etape)](body)


@pytest.fixture
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("LOCALAPPDATA", str(data))
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    tier = ["pro"]
    fake = FakeSanitize()
    monkeypatch.setattr(destruction, "_basic", lambda: (fake, FakeHealth))
    monkeypatch.setattr(destruction, "zones_cachees", lambda dev, retirer=False: {"hpa": "absente", "dco": "absente"})
    app = App()
    destruction.register(app)
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "logo.png").write_bytes(_png(4, 3, 6, b"\x26\xef\xc5\x80"))
    (photos / "disque.png").write_bytes(_png(5, 5, 2, b"\x10\x20\x30"))
    (photos / "broye.jpg").write_bytes(b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08\x00\x10\x00\x20\x03"
                                       + b"\x00" * 9 + b"\xff\xd9")
    return app, tier, fake, data, photos


def _dossier(app, photos, emetteur=None):
    code, r = app.call("POST", "identification", {"device": "/dev/sdz", "photo": str(photos / "disque.png")})
    assert code == 200, r
    d = r["dossier"]
    code, plan = app.call("POST", "purge", {"dossier": d, "action": "plan"})
    assert code == 200 and plan["zones"]["hpa"] == "absente"
    code, r = app.call("POST", "purge", {"dossier": d, "action": "start", "token": plan["token"],
                                         "confirm": plan["confirm_phrase"]})
    assert code == 200 and r["purge"]["verification"]["ok"]
    code, r = app.call("POST", "physique", {"dossier": d, "methode": "broyage", "operateur": "Opérateur Test",
                                            "photo": str(photos / "broye.jpg"), "date": "2026-12-04T11:00:00"})
    assert code == 200, r
    code, r = app.call("POST", "certificat", {"dossier": d, "emetteur": emetteur or {}})
    assert code == 200, r
    return d, r


def _texte(raw):
    parts = re.findall(rb"\((.*?)(?<!\\)\) Tj", raw)
    return " ".join(re.sub(rb"\\(.)", rb"\1", p).decode("cp1252") for p in parts)


def _check_pdf(raw):
    assert raw.startswith(b"%PDF-1.4\n") and raw.rstrip().endswith(b"%%EOF")
    start = int(re.search(rb"startxref\n(\d+)\n", raw).group(1))
    assert raw[start:start + 5] == b"xref\n"
    count = int(re.match(rb"xref\n0 (\d+)\n", raw[start:]).group(1))
    entries = re.findall(rb"(\d{10}) 00000 n \n", raw[start:])
    assert len(entries) == count - 1
    for i, off in enumerate(entries):
        assert raw[int(off):].startswith(b"%d 0 obj\n" % (i + 1))


def test_parcours_complet_effacement_simule(env):
    app, tier, fake, data, photos = env
    d, r = _dossier(app, photos)
    assert fake.calls == [("jeton", "EFFACER S3Z9NB0K", None, None)]      # ni journal ni certificat Basic
    raw = open(r["pdf"], "rb").read()
    _check_pdf(raw)
    texte = _texte(raw)
    for s in ("Certificat de destruction", r["numero"], r["sha256"], "S3Z9NB0K", "broyage", "Destroy",
              "Sanitization Details", "Pixel's ASBL", "ni par le NIST ni par une autorité publique"):
        assert s in texte, s
    assert raw.count(b"/Subtype /Image") == 2                           # photo du disque + photo JPEG
    # seuls le PDF et le registre sont écrits
    files = sorted(os.path.relpath(os.path.join(p, f), str(data)) for p, _, fs in os.walk(str(data)) for f in fs)
    assert files == [os.path.join("mosaik-pro", "certificats", r["numero"] + ".pdf"),
                     os.path.join("mosaik-pro", "destructions.json")]


def test_registre_et_verification(env):
    app, tier, fake, data, photos = env
    _, r1 = _dossier(app, photos)
    _, r2 = _dossier(app, photos)
    assert r1["numero"] != r2["numero"]
    code, v = app.call("GET", "verifier", {"numero": r1["numero"], "sha256": r1["sha256"]})
    assert code == 200 and v["ok"] and v["certificat"]["serie"] == "S3Z9NB0K"
    assert not app.call("GET", "verifier", {"numero": r1["numero"], "sha256": "0" * 64})[1]["ok"]
    assert not app.call("GET", "verifier", {"numero": "MP-inconnu"})[1]["ok"]
    code, f = app.call("GET", "pdf", {"numero": r2["numero"]})
    assert code == 200 and f["type"] == "application/pdf" and f["pdf_base64"].startswith("JVBERi0")


def test_empreinte_stable(env):
    app, tier, fake, data, photos = env
    d, r = _dossier(app, photos)
    dossier = destruction._DOSSIERS[d]
    a = destruction.donnees(dossier, destruction.emetteur({}), r["numero"])
    b = destruction.donnees(dossier, destruction.emetteur({}), r["numero"])
    assert destruction.empreinte(a) == destruction.empreinte(b) == r["sha256"]
    assert destruction.rendu(a, r["sha256"]) == destruction.rendu(b, r["sha256"])
    assert destruction.empreinte(dict(a, numero="autre")) != r["sha256"]


def test_emetteur_perso_avec_pro_seulement(env):
    app, tier, fake, data, photos = env
    perso = {"nom": "Atelier Martin", "tva": "BE0000000000", "logo": str(photos / "logo.png")}
    _, r = _dossier(app, photos, perso)
    raw = open(r["pdf"], "rb").read()
    assert b"Atelier Martin" in raw                                      # logo de l'atelier inclus dans Pro
    tier[0] = "pro"
    _, r = _dossier(app, photos, perso)
    raw = open(r["pdf"], "rb").read()
    _check_pdf(raw)
    assert b"Atelier Martin" in raw and b"/SMask" in raw                # logo PNG avec transparence


def test_purge_impossible(env):
    app, tier, fake, data, photos = env
    d = app.call("POST", "identification", {"device": "/dev/sdz"})[1]["dossier"]
    assert app.call("POST", "certificat", {"dossier": d})[0] == 400
    assert app.call("POST", "purge", {"dossier": d, "action": "ignorer", "motif": "disque mort"})[0] == 200
    app.call("POST", "physique", {"dossier": d, "methode": "perçage", "operateur": "X"})
    code, r = app.call("POST", "certificat", {"dossier": d})
    assert code == 200 and b"disque mort" in open(r["pdf"], "rb").read()


def test_zones_cachees_hdparm():
    calls = []

    def run(cmd):
        calls.append(cmd)
        if cmd[1] == "-N":
            return 0, " max sectors   = 1000/2000, HPA is enabled\n", ""
        if cmd[1] == "--dco-identify":
            return 0, "DCO Revision: 0x0002\n\tReal max sectors: 3000\n", ""
        return 0, "", ""

    z = destruction.zones_cachees("/dev/sdz", run)              # détection : aucune commande modificatrice
    assert z["hpa"].startswith("présente") and z["dco"].startswith("présente") and z["a_retirer"]
    assert not any("--yes-i-know-what-i-am-doing" in c for c in calls)
    z = destruction.zones_cachees("/dev/sdz", run, retirer=True)
    assert z["hpa"].startswith("retirée") and z["dco"].startswith("retirée")
    assert ["hdparm", "--yes-i-know-what-i-am-doing", "-N", "p2000", "/dev/sdz"] in calls
    assert ["hdparm", "--yes-i-know-what-i-am-doing", "--dco-restore", "/dev/sdz"] in calls


def test_mon_atelier(env, tmp_path, monkeypatch):
    from mosaik_outils import atelier, stockage as lic
    monkeypatch.setattr(lic, "_data_dir", lambda: str(tmp_path))
    app, tier, fake, data, photos = env
    assert not atelier.enregistrer({"nom": ""})["ok"]
    (tmp_path / "faux.png").write_bytes(b"pas une image")
    assert not atelier.enregistrer({"nom": "Atelier Martin", "logo": str(tmp_path / "faux.png")})["ok"]
    assert atelier.enregistrer({"nom": "Atelier Martin", "tva": "BE0", "logo": str(photos / "logo.png")})["ok"]
    a = atelier.charger()
    assert a["nom"] == "Atelier Martin" and a["logo"].startswith(str(tmp_path))
    _, r = _dossier(app, photos, {})                                     # sans émetteur envoyé : « Mon atelier »
    assert b"Atelier Martin" in open(r["pdf"], "rb").read()
    atelier.action("effacer", {})
    assert atelier.charger() == {}


def test_zones_retrait_exige_confirmation(env, monkeypatch):
    app, tier, fake, data, photos = env
    vu = []
    monkeypatch.setattr(destruction, "zones_cachees", lambda dev, retirer=False: vu.append(retirer) or {"hpa": "absente", "dco": "absente"})
    d = app.call("POST", "identification", {"device": "/dev/sdz"})[1]["dossier"]
    app.call("POST", "purge", {"dossier": d, "action": "plan"})
    assert vu == [False]
    assert app.call("POST", "purge", {"dossier": d, "action": "zones", "confirm": "oui"})[0] == 400
    assert vu == [False]
    assert app.call("POST", "purge", {"dossier": d, "action": "zones", "confirm": destruction.ZONES_PHRASE})[0] == 200
    assert vu == [False, True]
    monkeypatch.setattr(FakeSanitize, "safety_problems", lambda self, dev, p: ["disque système"])
    assert app.call("POST", "purge", {"dossier": d, "action": "zones", "confirm": destruction.ZONES_PHRASE})[0] == 400
    assert vu == [False, True]
