"""Journal des modifications NTFS ($UsnJrnl:$J) sur un volume synthétique : enregistrements v2, v3, v4,
dossier d'origine reconstruit (journal puis MFT), entrée MFT réutilisée, corbeille, écran et moteur NTFS."""
import os
import random
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import synth  # noqa: E402
from mosaik_outils import journal_usn, plugin  # noqa: E402
from turbo import fs_undelete, fs_usn  # noqa: E402
from turbo.partitions import FileReader  # noqa: E402

CS, REC = synth.CS, synth.REC
J_LCN, J_CREUX = 400, 100
T0 = 1764000000                     # fin novembre 2025


def _nt(t):
    return int((t + 11644473600) * 10 ** 7)


def _pad(b):
    return b + bytes(-len(b) % 8)


def usn_v2(rec, seq, prec, pseq, nom, raison, usn, t=T0, attr=0x20):
    n = nom.encode("utf-16-le")
    ln = (0x3C + len(n) + 7) & ~7
    return _pad(struct.pack("<IHHQQqqIIIIHH", ln, 2, 0, rec | seq << 48, prec | pseq << 48, usn, _nt(t),
                            raison, 0, 0, attr, len(n), 0x3C) + n)


def usn_v3(rec, seq, prec, pseq, nom, raison, usn, t=T0, attr=0x20):
    n = nom.encode("utf-16-le")
    ln = (0x4C + len(n) + 7) & ~7
    return _pad(struct.pack("<IHH", ln, 3, 0) + struct.pack("<QQQQ", rec | seq << 48, 0, prec | pseq << 48, 0)
                + struct.pack("<qqIIIIHH", usn, _nt(t), raison, 0, 0, attr, len(n), 0x4C) + n)


def usn_v4(rec, seq, usn):
    return struct.pack("<IHH", 0x50, 4, 0) + struct.pack("<QQQQ", rec | seq << 48, 0, 5 | 5 << 48, 0) \
        + struct.pack("<qIIIHH", usn, 0x2, 0, 0, 1, 16) + struct.pack("<qq", 0, 4096)


def _attr_j(runs_bytes, taille):
    nom = "$J".encode("utf-16-le")
    ro = 0x40 + len(nom)
    ro += -ro % 8
    ln = ro + len(runs_bytes)
    ln += -ln % 8
    a = bytearray(ln)
    struct.pack_into("<IIBBHHH", a, 0, 0x80, ln, 1, 2, 0x40, 0, 0)
    struct.pack_into("<QQH", a, 0x10, 0, J_CREUX + 1, ro)
    struct.pack_into("<QQQ", a, 0x28, (J_CREUX + 2) * CS, taille, taille)
    a[0x40:0x40 + len(nom)] = nom
    a[ro:ro + len(runs_bytes)] = runs_bytes
    return bytes(a)


def _racine_index(entrees):
    corps = b""
    for ref, nom in entrees:
        cle = synth._fname(11, nom)
        ln = (0x10 + len(cle) + 7) & ~7
        corps += struct.pack("<QHHHH", ref, ln, len(cle), 0, 0) + cle + bytes(ln - 0x10 - len(cle))
    corps += struct.pack("<QHHHH", 0, 0x10, 0, 2, 0)
    return struct.pack("<IIIB3x", 0x30, 1, 4096, 1) + struct.pack("<IIIB3x", 0x10, 0x10 + len(corps),
                                                                  0x10 + len(corps), 0) + corps


def _poser(vol, n, rec):
    o = 4 * CS + n * REC
    vol[o:o + REC] = rec


def volume_avec_journal(journal=None, index=True):
    """Volume NTFS : Photos (#16) dont l'entrée a été réutilisée (séq. 2), vacances.jpg (#17) supprimé dedans,
    rapport.docx supprimé dont l'entrée #20 a été réutilisée, a.txt mis à la corbeille."""
    files = [{"name": "vacances.jpg", "data": bytes(range(256)) * 40, "deleted": True, "dir": "Photos"}]
    vol, _ = synth.ntfs_volume(files)
    vol = bytearray(vol)
    R, A = synth._record, synth._attr_resident
    _poser(vol, 16, R([A(0x10, synth._stdinfo(T0)), A(0x30, synth._fname(5, "Nouveau dossier"))], 3, seq=2))
    _poser(vol, 20, R([A(0x10, synth._stdinfo(T0)), A(0x30, synth._fname(5, "autre.txt")), A(0x80, b"x")], 1, seq=4))
    attrs = [A(0x30, synth._fname(5, "$Extend"))]
    if index:
        attrs.append(A(0x90, _racine_index([(30, "$UsnJrnl")]), name="$I30"))
    _poser(vol, 11, R(attrs, 3, seq=11))
    if journal is None:
        journal = (usn_v2(16, 1, 5, 5, "Photos", 0x100, 100, attr=0x10)
                   + usn_v3(17, 1, 16, 1, "vacances.jpg", 0x200, 200)
                   + usn_v3(17, 1, 16, 1, "vacances.jpg", 0x80000200, 300)
                   + usn_v4(18, 1, 400))
        journal += bytes(4096 - len(journal))                     # fin de page : remplissage nul
        journal += (usn_v2(20, 3, 5, 5, "rapport.docx", 0x80000200, 500, t=T0 + 60)
                    + usn_v2(22, 1, 5, 5, "$Recycle.Bin", 0x100, 550, attr=0x16)
                    + usn_v2(21, 1, 5, 5, "a.txt", 0x1000, 600, t=T0 + 120)
                    + usn_v2(21, 1, 22, 1, "$RAB12CD.txt", 0x2000, 610, t=T0 + 120)
                    + usn_v2(21, 1, 22, 1, "$RAB12CD.txt", 0x80002000, 620, t=T0 + 120))
    assert len(journal) <= 2 * CS
    taille = J_CREUX * CS + len(journal)
    runs = b"\x01" + bytes([J_CREUX]) + synth._runlist([(J_LCN, 2)])
    _poser(vol, 30, R([A(0x30, synth._fname(11, "$UsnJrnl", pseq=11)), _attr_j(runs, taille)], 1, seq=1))
    vol[J_LCN * CS:J_LCN * CS + len(journal)] = journal
    return bytes(vol)


def _ouvrir(data):
    tmp = tempfile.mkdtemp()
    p = os.path.join(tmp, "vol.img")
    with open(p, "wb") as f:
        f.write(data)
    return FileReader(p), p


def test_lecture_v2_v3_v4_et_recents():
    r, _ = _ouvrir(volume_avec_journal())
    with r:
        v = fs_undelete.open_volume(r, 0)
        j = fs_usn.Journal(v)
        assert j.trouve and j.v4 == 1 and len(j.evenements) == 8
        rec = j.recents()
        assert [x["action"] for x in rec] == ["mis à la corbeille", "supprimé", "supprimé"]
        cor, rap, vac = rec
        assert cor["chemin"] == "a.txt" and "$Recycle.Bin/$RAB12CD.txt" in cor["note"]
        assert rap["chemin"] == "rapport.docx" and rap["mft"] == "réutilisée" and "recherche profonde" in rap["note"]
        assert vac["chemin"] == "Photos/vacances.jpg" and vac["dossier"] == "/Photos" and vac["mft"] == "présente"
        assert abs(vac["date"] - T0) < 1 and "supprimé" in vac["raisons"]
        assert [x["nom"] for x in j.disparus()] == ["rapport.docx"]


def test_moteur_ntfs_retrouve_le_dossier_reutilise():
    data = volume_avec_journal()
    r, _ = _ouvrir(data)
    with r:
        ents = {e["path"]: e for e in fs_undelete.open_volume(r, 0).walk()}
    assert "Photos/vacances.jpg" in ents and "journal USN" in ents["Photos/vacances.jpg"]["note"]
    # sans journal : le fichier reste orphelin (comportement d'avant)
    vide = bytearray(data)
    vide[J_LCN * CS:(J_LCN + 2) * CS] = bytes(2 * CS)
    r, _ = _ouvrir(bytes(vide))
    with r:
        ents = {e["path"] for e in fs_undelete.open_volume(r, 0).walk()}
    assert "_Orphelins/vacances.jpg" in ents


def test_recover_signale_les_disparus():
    r, _ = _ouvrir(volume_avec_journal())
    msgs = []
    with r:
        fs_undelete.recover(r, [(0, "volume")], tempfile.mkdtemp(), log=msgs.append)
    assert any("journal USN" in m and "rapport.docx" in m for m in msgs)


def test_index_abime_repli_par_balayage():
    r, _ = _ouvrir(volume_avec_journal(index=False))
    with r:
        j = fs_usn.Journal(fs_undelete.open_volume(r, 0))
    assert j.trouve and len(j.recents()) == 3


def test_morceaux_coupes_au_milieu_d_un_enregistrement(monkeypatch):
    monkeypatch.setattr(fs_usn, "BLOC", 40)            # chaque enregistrement est coupé entre deux lectures
    r, _ = _ouvrir(volume_avec_journal())
    with r:
        j = fs_usn.Journal(fs_undelete.open_volume(r, 0))
    assert len(j.evenements) == 8 and j.v4 == 1


def test_plafond_lit_la_fin_du_journal():
    r, _ = _ouvrir(volume_avec_journal())
    with r:
        j = fs_usn.Journal(fs_undelete.open_volume(r, 0), cap=CS)
    assert {e["nom"] for e in j.evenements} == {"rapport.docx", "$Recycle.Bin", "a.txt", "$RAB12CD.txt"}


def test_octets_quelconques_sans_exception():
    rng = random.Random(7)
    base = usn_v2(20, 3, 5, 5, "rapport.docx", 0x200, 500) + usn_v3(17, 1, 16, 1, "x.jpg", 0x200, 501)
    for _ in range(300):
        b = bytearray(base)
        for _k in range(rng.randrange(1, 12)):
            b[rng.randrange(len(b))] = rng.randrange(256)
        b = bytes(b[:rng.randrange(len(b) + 1)])
        recs, arret = fs_usn.lire_enregistrements(b, fin=True)
        assert arret == len(b) and all(e["nom"] for e in recs)
    assert fs_usn.lire_enregistrements(bytes(4096), fin=True) == ([], 4096)
    assert fs_usn.lire_enregistrements(os.urandom(5000), fin=True)[1] == 5000


def test_volume_sans_journal():
    vol, _ = synth.ntfs_volume([{"name": "a.txt", "data": b"x" * 5000, "deleted": True}])
    r, _ = _ouvrir(vol)
    with r:
        v = fs_undelete.open_volume(r, 0)
        assert not fs_usn.Journal(v).trouve and v.journal() is None


def test_ecran_fichiers_supprimes():
    assert plugin.OUTILS["journal_usn"] is journal_usn
    _r, p = _ouvrir(volume_avec_journal())
    _r.close()
    res = journal_usn.lister(p)
    assert res["ok"] and res["message"].startswith("3 ")
    txt = "\n".join(res["lignes"])
    assert "Photos/vacances.jpg" in txt and "recherche profonde" in txt and "corbeille" in txt
    res = journal_usn.lister(p, "docx")
    assert res["message"].startswith("1 ")
    assert not journal_usn.action("lister", {"source": ""})["ok"]
    assert not journal_usn.action("lister", {"source": os.path.join(tempfile.mkdtemp(), "absent.img")})["ok"]
    assert journal_usn._chemin_source("e:") == "\\\\.\\E:"
