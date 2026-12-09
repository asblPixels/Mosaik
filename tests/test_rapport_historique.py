"""Rapport client complet (support, avant/après, résultat, devis, atelier) et historique des interventions."""
import base64
import csv
import io
import os
import sys
import datetime
from decimal import Decimal

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from turbo import client_report, historique  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def _fichiers():
    return [{"name": "a.jpg", "cat": "Images", "status": "complet", "size": 1000, "ext": "jpg", "sha256": "aa" * 32},
            {"name": "b.JPG", "cat": "Images", "status": "reconstruit", "size": 2000, "ext": "JPG", "sha256": "bb" * 32},
            {"name": "c.docx", "cat": "Documents", "status": "complet", "size": 500, "ext": "docx"}]


def test_resume_fichiers_statuts():
    r = client_report.resume_fichiers(_fichiers())
    assert r["total"] == 3 and r["volume"] == 3500 and r["statut"] == "reconstruit"
    assert r["exts"] == {"jpg": 2, "docx": 1} and r["lot"] and len(r["lot"]) == 64
    assert client_report.resume_fichiers([])["statut"] == "aucun"
    assert client_report.resume_fichiers([{"status": "complet"}])["statut"] == "complet"
    assert client_report.resume_fichiers(_fichiers() + [{"status": "partiel"}])["statut"] == "partiel"


def test_duree_et_euros():
    assert client_report.duree(38) == "38 s" and client_report.duree(252) == "4 min 12 s"
    assert client_report.duree(7500) == "2 h 05 min" and client_report.duree(None) == "–"
    assert client_report.euros(Decimal("1234.5")) == "1 234,50 €"


def test_devis_tva_21():
    d = client_report.devis_calcul({"lignes": [{"desc": "Récupération", "qte": "1", "pu": "90"},
                                               {"desc": "Clé USB", "qte": "2", "pu": "12,50"}, {"desc": "", "pu": ""}],
                                    "tva": True})
    assert d["ht"] == Decimal("115.00") and d["tva"] == Decimal("24.15") and d["ttc"] == Decimal("139.15")
    sans = client_report.devis_calcul({"lignes": [{"desc": "x", "qte": "3", "pu": "0.10"}]})
    assert sans["ht"] == Decimal("0.30") and sans["tva"] == 0 and sans["ttc"] == sans["ht"]
    assert client_report.devis_calcul({"lignes": []}) is None and client_report.devis_calcul(None) is None


@pytest.mark.parametrize("ligne", [{"desc": "x", "qte": "abc", "pu": "1"}, {"desc": "x", "qte": "1", "pu": "-5"},
                                   {"desc": "x", "qte": "1", "pu": "nan"}, {"desc": "x", "qte": "1e99", "pu": "1"},
                                   {"desc": "", "qte": "1", "pu": "5"}])
def test_devis_refuse_lignes_invalides(ligne):
    with pytest.raises(ValueError):
        client_report.devis_calcul({"lignes": [ligne]})


def test_devis_limite_de_lignes():
    with pytest.raises(ValueError):
        client_report.devis_calcul({"lignes": [{"desc": "x", "pu": "1"}] * (client_report.DEVIS_MAX_LIGNES + 1)})


def test_logo_uri(tmp_path):
    p = tmp_path / "l.png"
    p.write_bytes(PNG)
    assert client_report.logo_uri(str(p)).startswith("data:image/png;base64,")
    q = tmp_path / "x.png"
    q.write_bytes(b"pas une image")
    assert client_report.logo_uri(str(q)) == "" and client_report.logo_uri(str(tmp_path / "nope")) == ""


def test_etat_support_et_avant_apres():
    avant = {"health": {"title": "Disque en mauvais état", "raw": {"pending": 8}},
             "partitions": {"scheme": "MBR", "partitions": [], "problems": ["table corrompue"]}}
    apres = {"health": {"title": "Disque en mauvais état", "raw": {"pending": 8}},
             "partitions": {"scheme": "GPT", "partitions": [{"fs": "NTFS"}], "problems": []}}
    rows = dict(client_report.etat_support(apres))
    assert rows["Système de fichiers"] == "NTFS" and rows["Secteurs en attente"] == "8"
    html = client_report.build({"avant": avant, "apres": apres, "version": "t"})
    assert "Avant l'intervention" in html and "Après l'intervention" in html and "MBR" in html and "GPT" in html
    unique = client_report.build({"avant": apres, "apres": apres, "version": "t"})
    assert "Avant l'intervention" not in unique and "identique" in unique


def test_rapport_complet(tmp_path):
    atelier = {"nom": "Atelier <Martin>", "adresse": "1 rue X", "tva": "BE0123", "email": "a@b.be",
               "telephone": "0470", "logo_uri": "data:image/png;base64," + base64.b64encode(PNG).decode()}
    data = {"client": "M. Dupont", "date": "2026-12-05T14:30:00", "duree": 252, "outil": "Récupération de fichiers",
            "atelier": atelier, "version": "8", "support": {"model": "WDC WD10", "serial": "WD-123", "capacity": 10 ** 12},
            "job": {"source": "/dev/sdb", "size": 10 ** 12, "files": _fichiers(), "dups": 1},
            "devis": {"lignes": [{"desc": "Récupération", "qte": "1", "pu": "90"}], "tva": True},
            "image": {"hashes": {"sha256": "ab" * 32, "md5": "cd" * 16}, "verified": True}}
    out = client_report.write(data, str(tmp_path), "r.html")
    h = open(out, encoding="utf-8").read()
    assert "Atelier &lt;Martin&gt;" in h and "<img class='logo'" in h and "5 décembre 2026 à 14:30" in h
    assert "WD-123" in h and "4 min 12 s" in h and "Reconstruit" in h and "Devis / prestation" in h
    assert "108,90 €" in h and "TVA 21 %" in h and "ab" * 32 in h and "Empreinte du lot" in h
    assert "<Martin>" not in h and "http://" not in h.replace("http://www.w3.org", "")


def test_rapport_sans_atelier_ni_devis():
    h = client_report.build({"version": "8"})
    assert "Devis / prestation" not in h and "Mosaïk" in h


def test_atelier_info_defaut_et_perso(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    a = client_report.atelier_info()
    assert a["nom"] == "Pixel's ASBL" and a["logo_uri"].startswith("data:image/png;base64,")
    logo = tmp_path / "logo.png"
    logo.write_bytes(PNG)
    from mosaik_outils import atelier
    assert atelier.enregistrer({"nom": "Atelier Martin", "email": "m@x.be", "telephone": "0470", "logo": str(logo)})["ok"]
    a = client_report.atelier_info()
    assert a["nom"] == "Atelier Martin" and a["email"] == "m@x.be" and a["logo_uri"].startswith("data:image/png")


# ── Historique ──
def _fiche(client="Dupont", rapport="", statut="complet"):
    return {"client": client, "outil": "Récupération de fichiers", "duree": 90, "rapport": rapport,
            "support": {"modele": "WDC WD10", "serie": "WD-123", "taille": 10 ** 12, "source": "/dev/sdb"},
            "resultat": {"statut": statut, "fichiers": 3, "resume": "3 fichier(s)"}}


def test_historique_ajouter_lire_lister(tmp_path):
    d = str(tmp_path / "h")
    t0 = datetime.datetime(2026, 12, 5, 10, 0, 0)
    a = historique.ajouter(_fiche("Dupont"), d, t0)
    b = historique.ajouter(_fiche("Martin <b>", statut="partiel"), d, t0 + datetime.timedelta(hours=1))
    assert historique.ID_RE.match(a) and a != b
    assert len([n for n in os.listdir(d) if n.endswith(".json")]) == 2          # un fichier par intervention
    assert [e["id"] for e in historique.lister("", d)] == [b, a]                # plus récent d'abord
    assert historique.lire(a, d)["client"] == "Dupont" and historique.lire(a, d)["date"] == "2026-12-05T10:00:00"
    assert [e["id"] for e in historique.lister("martin partiel", d)] == [b]
    assert [e["id"] for e in historique.lister("wd-123", d)] == [b, a]
    assert historique.lister("introuvable", d) == []
    assert historique.lister("", str(tmp_path / "absent")) == []


def test_historique_identifiants_invalides(tmp_path):
    d = str(tmp_path)
    for mauvais in ("../../etc/passwd", "20261205-100000-zzzz", "", None, 5, "a/b"):
        assert historique.lire(mauvais, d) is None and historique.chemin_rapport(mauvais, d) is None
    (tmp_path / "20261205-100000-abcd.json").write_text("pas du json", encoding="utf-8")
    (tmp_path / "20261205-100001-abcd.json").write_text("[1]", encoding="utf-8")
    assert historique.lister("", d) == []


def test_historique_chemin_rapport(tmp_path):
    d = str(tmp_path / "h")
    rap = tmp_path / "r.html"
    rap.write_text("<html>ok</html>", encoding="utf-8")
    secret = tmp_path / "secret.txt"
    secret.write_text("x", encoding="utf-8")
    a = historique.ajouter(_fiche(rapport=str(rap)), d)
    b = historique.ajouter(_fiche(rapport=str(secret)), d)
    c = historique.ajouter(_fiche(rapport=str(tmp_path / "absent.html")), d)
    assert historique.chemin_rapport(a, d) == str(rap)
    assert historique.chemin_rapport(b, d) is None and historique.chemin_rapport(c, d) is None   # seulement des .html


def test_historique_fiche_nettoyee(tmp_path):
    d = str(tmp_path)
    i = historique.ajouter({"client": "x" * 999, "duree": "abc", "support": "pas un dict", "resultat": {"fichiers": -4}}, d)
    e = historique.lire(i, d)
    assert len(e["client"]) == 200 and e["duree"] == 0 and e["resultat"]["fichiers"] == 0 and e["support"]["taille"] == 0


def test_export_csv_neutralise_les_formules(tmp_path):
    d = str(tmp_path)
    historique.ajouter(_fiche("=HYPERLINK(\"http://x\")"), d)
    historique.ajouter(_fiche("Dupont; Jean"), d)
    txt = historique.export_csv(historique.lister("", d))
    assert txt.startswith("﻿")
    rows = list(csv.reader(io.StringIO(txt.lstrip("﻿")), delimiter=";"))
    assert tuple(rows[0]) == historique.CHAMPS_CSV and len(rows) == 3
    clients = {r[1] for r in rows[1:]}
    assert "'=HYPERLINK(\"http://x\")" in clients and "Dupont; Jean" in clients


def test_dossier_historique(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert historique.dossier().startswith(str(tmp_path)) and historique.dossier().endswith("historique")


def test_noter_avant_et_job_ended():
    from mosaik_app import etat
    from mosaik_app.job import Job
    etat.AVANT.update({"health": None, "partitions": None})
    etat.noter_avant("health", {"v": 1}, "/dev/sdb")
    etat.noter_avant("health", {"v": 2}, "/dev/sdb")                      # le premier constat est gardé
    assert etat.avant_pour("/dev/sdb") == {"health": {"v": 1}} and etat.avant_pour("/dev/sdc") == {}
    etat.noter_avant("health", {"v": 3}, "/dev/sdc")                      # autre support : on repart de zéro
    assert etat.avant_pour("/dev/sdc") == {"health": {"v": 3}}
    etat.AVANT.update({"health": None, "partitions": None})
    j = Job()
    assert j.ended == 0.0
    j.phase = "termine"
    assert j.ended > 0
    j.reset()
    assert j.ended == 0.0


# ── API (contrôleurs appelés directement) ──
@pytest.fixture
def api(tmp_path, monkeypatch):
    from mosaik_app import etat
    from mosaik_app.api import historique as api_h, rapport as api_r
    from mosaik_app.job import JOB
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "data"))
    monkeypatch.setattr(etat, "DEFAULT_OUT", str(tmp_path / "out"))
    JOB.reset()
    JOB.files = _fichiers()
    JOB.source, JOB.size, JOB.kind = "/dev/sdb", 10 ** 9, "recup"
    JOB.started = 100.0
    JOB.phase = "termine"
    JOB.ended = 352.0
    etat.LAST.update({"health": None, "partitions": None, "image": None})
    etat.AVANT.update({"health": None, "partitions": None})
    yield api_r, api_h
    JOB.reset()


def test_api_rapport_enregistre_une_fiche(api):
    api_r, api_h = api
    code, r = api_r.report_api({"client": "Mme Durand", "devis": {"lignes": [{"desc": "Prestation", "qte": "2", "pu": "50"}], "tva": True}})
    assert code == 200 and r["historique"] and os.path.isfile(r["path"])
    h = open(r["path"], encoding="utf-8").read()
    assert "Mme Durand" in h and "4 min 12 s" in h and "121,00 €" in h
    code, lst = api_h._liste({"q": ["durand"]})
    assert code == 200 and len(lst["fiches"]) == 1 and lst["fiches"][0]["resultat"]["statut"] == "reconstruit"
    code, page, mime = api_h._rapport({"id": [r["historique"]]})
    assert code == 200 and b"Mme Durand" in page and mime.startswith("text/html")
    code, data, mime, extra = api_h._csv({"q": ["durand"]})
    assert code == 200 and mime.startswith("text/csv") and "attachment" in extra["Content-Disposition"]
    assert b"Mme Durand" in data
    assert api_h._rapport({"id": ["../../x"]})[0] == 404


def test_api_rapport_sans_historique_et_devis_invalide(api):
    api_r, api_h = api
    code, r = api_r.report_api({"client": "X", "historique": False})
    assert code == 200 and r["historique"] is None and api_h._liste({})[1]["fiches"] == []
    code, r = api_r.report_api({"devis": {"lignes": [{"desc": "x", "qte": "1", "pu": "abc"}]}})
    assert code == 400 and "invalide" in r["erreur"]
    assert api_h._liste({})[1]["fiches"] == []
