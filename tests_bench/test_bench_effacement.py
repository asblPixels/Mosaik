"""Banc : effacement certifié (écrasement d'une loop + certificat PDF + vérification) via destruction.py
et le moteur d'effacement de Mosaïk Basic (turbo.sanitize, méthode « zero-fill » : blkdiscard -z)."""
import re
import time

import pytest

from mosaik_outils import destruction
from tests_bench.outils_bench import MIB, exiger_outils, exiger_root, lancer, lire, sha256_fichier, taille_bloc

pytestmark = pytest.mark.bench


class SanteFictive:
    @staticmethod
    def check(dev):
        return {"verdict": "inconnu", "title": "Disque virtuel (banc d'essai)", "source": "banc"}


def _texte_pdf(raw):
    parts = re.findall(rb"\((.*?)(?<!\\)\) Tj", raw)
    return " ".join(re.sub(rb"\\(.)", rb"\1", p).decode("cp1252") for p in parts)


def _pdf_valide(raw):
    assert raw.startswith(b"%PDF-1.4\n") and raw.rstrip().endswith(b"%%EOF")
    start = int(re.search(rb"startxref\n(\d+)\n", raw).group(1))
    assert raw[start:start + 5] == b"xref\n"
    entrees = re.findall(rb"(\d{10}) 00000 n \n", raw[start:])
    for i, off in enumerate(entrees):
        assert raw[int(off):].startswith(b"%d 0 obj\n" % (i + 1))


def test_effacement_certifie_loop(banc, monkeypatch, tmp_path, note):
    exiger_root()
    exiger_outils("blkdiscard", "lsblk")
    from turbo import sanitize
    dev = banc.loop("a_effacer.img", 16 * MIB)
    banc.remplir(dev, 11)
    reel = banc.garde(dev)
    avant = sha256_fichier(reel)
    assert any(lire(reel, i * 4096, 4096).strip(b"\0") for i in range(0, 64, 7))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "data"))
    monkeypatch.setattr(destruction, "_basic", lambda: (sanitize, SanteFictive))
    monkeypatch.setattr(destruction, "_protected", lambda: [])

    r = destruction.identification({"device": reel, "inventaire": "BENCH-001", "origine": "banc d'essai"})
    dossier = r["dossier"]
    assert r["identification"]["capacite"] == 16 * MIB
    plan = destruction.purge({"dossier": dossier, "action": "plan", "method": "zero-fill"})
    assert plan["method"] == "zero-fill" and not plan["problems"], plan.get("problems")
    destruction.purge({"dossier": dossier, "action": "start", "token": plan["token"], "confirm": plan["confirm_phrase"]})
    fin = time.time() + 120
    st = {}
    while time.time() < fin:
        st = destruction.purge({"dossier": dossier, "action": "status"})
        if st["state"] in ("termine", "erreur"):
            break
        time.sleep(0.3)
    assert st["state"] == "termine", st
    v = st["purge"]["verification"]
    note("vérification Basic", "%d/%d échantillons modifiés, %d à zéro après" % (v["changed"], v["comparable"], v["zeros_after"]))
    assert v["ok"] and v["changed"] == v["comparable"] > 0

    # le disque est réellement vide, et c'était bien un changement
    assert sha256_fichier(reel) != avant
    assert not any(lire(reel, o, MIB).strip(b"\0") for o in range(0, taille_bloc(reel), MIB))

    destruction.physique({"dossier": dossier, "methode": "broyage", "operateur": "Banc d'essai", "date": "2026-12-05T10:00:00"})
    c = destruction.certificat({"dossier": dossier, "emetteur": {}})
    raw = open(c["pdf"], "rb").read()
    _pdf_valide(raw)
    texte = _texte_pdf(raw)
    for s in ("Certificat de destruction", c["numero"], c["sha256"], "zero-fill" if "zero-fill" in texte else "Destroy"):
        assert s in texte, s
    note("certificat", "%s (%d octets)" % (c["numero"], len(raw)))
    assert destruction.verifier({"numero": c["numero"], "sha256": c["sha256"]})["ok"]
    assert not destruction.verifier({"numero": c["numero"], "sha256": "0" * 64})["ok"]


def test_effacement_refuse_un_disque_monte(banc, monkeypatch):
    """Garde-fou réel : un loop dont le système de fichiers est monté ne s'efface pas."""
    exiger_root()
    exiger_outils("mkfs.ext4", "lsblk")
    from turbo import sanitize
    dev = banc.loop("monte.img", 16 * MIB)
    lancer(["mkfs.ext4", "-q", "-F", banc.garde(dev)])
    banc.monter(dev)
    avant = sha256_fichier(dev)
    probs = sanitize.safety_problems(dev)
    assert any("monté" in p for p in probs), probs
    assert sha256_fichier(dev) == avant
