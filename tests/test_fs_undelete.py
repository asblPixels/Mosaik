"""Récupération des fichiers supprimés par le système de fichiers (FAT16, exFAT, NTFS), moteur intégré."""
import os
import random
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import synth  # noqa: E402
from turbo import fs_undelete  # noqa: E402
from turbo.partitions import FileReader  # noqa: E402


def _data(n, seed):
    r = random.Random(seed)
    return bytes(r.randrange(256) for _ in range(n))


def _write(tmp, data, name="vol.img"):
    p = os.path.join(tmp, name)
    with open(p, "wb") as f:
        f.write(data)
    return p


def _collect(out):
    got = {}
    for root, _d, fs in os.walk(out):
        for f in fs:
            p = os.path.join(root, f)
            with open(p, "rb") as fh:
                got[os.path.relpath(p, out).replace(os.sep, "/")] = fh.read()
    return got


def test_fat16_noms_longs_et_dossiers():
    files = [
        {"name": "PHOTO~1", "ext": "JPG", "long": "Photo de vacances.jpg", "data": _data(9000, 1), "deleted": True},
        {"name": "GARDE", "ext": "TXT", "data": _data(3000, 2), "deleted": False},
        {"name": "RAPPOR~1", "ext": "PDF", "long": "Rapport annuel.pdf", "data": _data(20000, 3), "deleted": True,
         "dir": "Documents"},
        {"name": "SANSLFN", "ext": "DOC", "data": _data(5000, 4), "deleted": True},
    ]
    vol, _exp = synth.fat16_volume(files)
    tmp = tempfile.mkdtemp()
    with FileReader(_write(tmp, vol)) as r:
        v = fs_undelete.open_volume(r, 0)
        assert v and v.kind == "FAT16"
        ents = {e["path"]: e for e in v.walk()}
        assert set(ents) == {"Photo de vacances.jpg", "Documents/Rapport annuel.pdf", "_ANSLFN.DOC"}, ents.keys()
        out = os.path.join(tmp, "out")
        res = fs_undelete.recover(r, [(0, "volume")], out)
    got = _collect(out)
    assert got["volume_FAT16/Photo de vacances.jpg"] == files[0]["data"]
    assert got["volume_FAT16/Documents/Rapport annuel.pdf"] == files[2]["data"]
    assert got["volume_FAT16/_ANSLFN.DOC"] == files[3]["data"]
    assert all(x["status"] == "probable" for x in res)


def test_fat16_fichiers_existants_en_option():
    files = [{"name": "GARDE", "ext": "TXT", "data": _data(3000, 2)}]
    vol, _ = synth.fat16_volume(files)
    tmp = tempfile.mkdtemp()
    with FileReader(_write(tmp, vol)) as r:
        v = fs_undelete.open_volume(r, 0)
        assert v.walk() == []
        live = v.walk(include_live=True)
        assert len(live) == 1 and live[0]["status"] == "intact" and live[0]["path"] == "GARDE.TXT"


def test_exfat_supprime_contigu():
    files = [{"name": "Vidéo du mariage.mp4", "data": _data(50000, 5), "deleted": True},
             {"name": "présent.txt", "data": _data(1000, 6), "deleted": False}]
    vol, _ = synth.exfat_volume(files)
    tmp = tempfile.mkdtemp()
    with FileReader(_write(tmp, vol)) as r:
        v = fs_undelete.open_volume(r, 0)
        assert v and v.kind == "exFAT"
        ents = v.walk()
        assert [e["path"] for e in ents] == ["Vidéo du mariage.mp4"]
        assert ents[0]["status"] == "intact"
        out = os.path.join(tmp, "out")
        fs_undelete.recover(r, [(0, "volume")], out)
    assert _collect(out)["volume_exFAT/Vidéo du mariage.mp4"] == files[0]["data"]


def test_ntfs_mft_noms_chemins_fragments_residents():
    files = [
        {"name": "Contrat signé.pdf", "data": _data(30000, 7), "deleted": True, "dir": "Administratif"},
        {"name": "fragmenté.docx", "data": _data(20000, 8), "deleted": True, "fragmented": True},
        {"name": "petit.txt", "data": b"Bonjour Mosaik\n" * 20, "deleted": True, "resident": True},
        {"name": "toujours là.txt", "data": _data(5000, 9), "deleted": False},
    ]
    vol, _ = synth.ntfs_volume(files)
    tmp = tempfile.mkdtemp()
    with FileReader(_write(tmp, vol)) as r:
        v = fs_undelete.open_volume(r, 0)
        assert v and v.kind == "NTFS"
        ents = {e["path"]: e for e in v.walk()}
        assert set(ents) == {"Administratif/Contrat signé.pdf", "fragmenté.docx", "petit.txt"}, ents.keys()
        assert ents["Administratif/Contrat signé.pdf"]["status"] == "probable"
        assert abs(ents["petit.txt"]["mtime"] - 1700000000) < 2
        out = os.path.join(tmp, "out")
        fs_undelete.recover(r, [(0, "partition1")], out)
    got = _collect(out)
    assert got["partition1_NTFS/Administratif/Contrat signé.pdf"] == files[0]["data"]
    assert got["partition1_NTFS/fragmenté.docx"] == files[1]["data"]
    assert got["partition1_NTFS/petit.txt"] == files[2]["data"]
    st = os.stat(os.path.join(out, "partition1_NTFS", "petit.txt"))
    assert abs(st.st_mtime - 1700000000) < 2


def test_ntfs_clusters_reattribues_signales():
    files = [{"name": "ancien.jpg", "data": _data(8192, 10), "deleted": True}]
    vol, _ = synth.ntfs_volume(files)
    vol = bytearray(vol)
    # on marque le cluster 64 comme réutilisé dans $Bitmap (enregistrement 6, données résidentes)
    tmp = tempfile.mkdtemp()
    with FileReader(_write(tmp, bytes(vol))) as r:
        v = fs_undelete.open_volume(r, 0)
        v._bitmap()
        v.bitmap = bytearray(v.bitmap)
        v.bitmap[64 // 8] |= 1 << (64 % 8)
        e = v.walk()[0]
        assert e["status"] == "écrasé ?"


def test_safe_component():
    assert fs_undelete.safe_component("../../etc/passwd") == ".._.._etc_passwd"
    assert fs_undelete.safe_component("CON.txt") == "_CON.txt"
    assert fs_undelete.safe_component("a:b*c?") == "a_b_c_"


def test_integration_mosaik_moteur_integre():
    """Disque MBR + FAT16 : la récupération par noms du moteur intégré passe par mosaik.run_scan."""
    import mosaik
    files = [{"name": "LETTRE~1", "ext": "ODT", "long": "Lettre à Marie.odt", "data": _data(7000, 11), "deleted": True}]
    vol, _ = synth.fat16_volume(files)
    disk = bytearray(1024 * 1024) + bytearray(vol)
    disk[0:512] = synth.mbr([(1024 * 1024, len(vol), 0x06)], len(disk))
    tmp = tempfile.mkdtemp()
    img = _write(tmp, bytes(disk), "disque.img")
    job = mosaik.Job()
    job.running = True
    mosaik.run_scan({"source": img, "out": os.path.join(tmp, "out"), "carve": False, "native": True}, job)
    assert job.phase == "termine", job.log
    names = [f for f in job.files if f["origin"] == "Lettre à Marie.odt"]
    assert names and open(names[0]["path"], "rb").read() == files[0]["data"]
    assert os.path.exists(os.path.join(job.out_dir, "partitions.txt"))
