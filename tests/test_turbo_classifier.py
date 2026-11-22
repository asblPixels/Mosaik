#!/usr/bin/env python3
"""Test du tri : signatures, correction d'extension, doublons (copie, déplacement, parallèle)."""
import io
import os
import shutil
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from turbo.classifier import Classifier, identify  # noqa: E402
from turbo.dense_logger import DenseLogger  # noqa: E402


def make_docx():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document>Bonjour</w:document>")
    return b.getvalue()


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + os.urandom(200)
JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + os.urandom(5000) + b"\xff\xd9"
PDF = b"%PDF-1.4\n" + b"1 0 obj << >> endobj\n" * 50 + b"%%EOF\n"
MP3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + os.urandom(3000)
TXT = "Bonjour, ceci est un texte récupéré.\nDeuxième ligne sans délimiteur régulier.\n".encode("utf-8")


def build(src):
    os.makedirs(src)
    files = {
        "f000123.bin": make_docx(),
        "f000124.bin": PNG,
        "f000125": JPG,
        "rapport.pdf": PDF,
        "f000127.dat": MP3,
        "notes.txt": TXT,
        "copie_photo.jpg": JPG,                                  # doublon exact du jpg
        "autre.jpg": JPG[:-100] + os.urandom(100),                # même taille, contenu différent
        "123456": b"PK\x03\x04" + b"\x00" * 10,                   # zip tronqué
    }
    for name, data in files.items():
        with open(os.path.join(src, name), "wb") as f:
            f.write(data)
    return files


def check_basic(res, dest, move):
    by = {os.path.basename(r["src"]): r for r in res}
    assert by["f000123.bin"]["ext"] == "docx" and by["f000123.bin"]["category"] == "Documents"
    assert by["f000123.bin"]["status"] == "FIX"
    assert by["f000123.bin"]["dest_path"].endswith(os.path.join("Documents", "docx", "f000123.docx"))
    assert by["f000124.bin"]["ext"] == "png" and by["f000124.bin"]["category"] == "Images"
    assert by["f000124.bin"]["status"] == "FIX"
    assert by["f000125"]["ext"] == "jpg" and by["f000125"]["status"] == "DUP"  # copie_photo.jpg traité avant
    assert by["rapport.pdf"]["status"] == "OK" and by["rapport.pdf"]["category"] == "Documents"
    assert by["f000127.dat"]["ext"] == "mp3" and by["f000127.dat"]["category"] == "Audio"
    assert by["notes.txt"]["status"] == "OK" and by["notes.txt"]["category"] == "Textes"
    assert by["autre.jpg"]["status"] == "OK", by["autre.jpg"]
    dup = [r for r in res if r["status"] == "DUP"]
    assert len(dup) == 1, dup
    assert os.path.basename(dup[0]["src"]) in ("copie_photo.jpg", "f000125")
    assert os.sep + "_Doublons" + os.sep + "Images" + os.sep in dup[0]["dest_path"]
    assert os.path.exists(dup[0]["dest_path"])
    assert os.path.exists(dup[0]["duplicate_of"]), "l'original doit être à sa place finale"
    for r in res:
        assert r["status"] != "ERR", r
        assert os.path.exists(r["dest_path"])
        assert os.path.exists(r["src"]) != move


def main():
    tmp = tempfile.mkdtemp(prefix="mosaik_tri_")
    try:
        # Identification seule
        src = os.path.join(tmp, "src")
        build(src)
        assert identify(os.path.join(src, "f000123.bin")) == ("docx", "Documents")
        assert identify(os.path.join(src, "notes.txt")) == ("txt", "Textes")

        # Mode copie
        log = DenseLogger("TEST")
        c = Classifier(os.path.join(tmp, "dest_copie"), logger=log)
        res = list(c.walk(src))
        check_basic(res, c.dest_root, move=False)
        assert c.stats["statuses"]["DUP"] == 1
        assert any("[DUP ]" in l for l in log.tail())
        assert any("[FIX ]" in l and "f000123.bin" in l for l in log.tail())

        # Mode déplacement : l'original déplacé reste la référence (correctif)
        src2 = os.path.join(tmp, "src2")
        build(src2)
        c2 = Classifier(os.path.join(tmp, "dest_dep"), move_files=True)
        res2 = list(c2.walk(src2))
        check_basic(res2, c2.dest_root, move=True)
        # Doublon traité après coup, alors que l'original a été déplacé
        late = os.path.join(tmp, "tardif.jpg")
        with open(late, "wb") as f:
            f.write(JPG)
        r = c2.process(late)
        assert r["status"] == "DUP", r
        assert not os.path.exists(late)
        assert c2.stats["statuses"]["DUP"] == 2

        # Collision de noms
        c3 = Classifier(os.path.join(tmp, "dest_coll"), dedup=False)
        for d in ("a", "b"):
            os.makedirs(os.path.join(tmp, d))
            with open(os.path.join(tmp, d, "f1.bin"), "wb") as f:
                f.write(PNG)
        p1 = c3.process(os.path.join(tmp, "a", "f1.bin"))["dest_path"]
        p2 = c3.process(os.path.join(tmp, "b", "f1.bin"))["dest_path"]
        assert p1.endswith("f1.png") and p2.endswith("f1 (2).png"), (p1, p2)

        # Parallèle : 200 fichiers dont 20 doublons, 8 fils
        src4 = os.path.join(tmp, "src4")
        os.makedirs(src4)
        paths = []
        for i in range(180):
            p = os.path.join(src4, "f%06d.bin" % i)
            with open(p, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n" + (b"%06d" % i) * 50)   # tous de même taille
            paths.append(p)
        for i in range(20):
            sub = os.path.join(src4, "sous%02d" % i)
            os.makedirs(sub)
            p = os.path.join(sub, "f%06d.bin" % i)                    # même nom ET même contenu
            shutil.copyfile(paths[i], p)
            paths.append(p)
        c4 = Classifier(os.path.join(tmp, "dest_par"))
        with ThreadPoolExecutor(8) as ex:
            res4 = list(ex.map(c4.process, paths))
        statuses = [r["status"] for r in res4]
        assert statuses.count("DUP") == 20, statuses.count("DUP")
        assert statuses.count("ERR") == 0
        dests = [os.path.normcase(r["dest_path"]) for r in res4]
        assert len(set(dests)) == 200, "collision de noms"
        assert all(os.path.exists(d) for d in dests)
        assert c4.stats["files"] == 200
        print("OK")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
