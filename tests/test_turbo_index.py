#!/usr/bin/env python3
"""Test de l'index SQLite et de l'ouverture dans l'explorateur (commandes simulées)."""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from turbo import index_locator  # noqa: E402
from turbo.index_locator import Index, locate_and_open  # noqa: E402
from turbo.dense_logger import DenseLogger  # noqa: E402


class FakePopen:
    calls = []
    code = 0

    def __init__(self, cmd, **kw):
        assert "shell" not in kw or not kw["shell"]
        FakePopen.calls.append(cmd)

    def wait(self, timeout=None):
        return FakePopen.code


def main():
    tmp = tempfile.mkdtemp(prefix="mosaik_index_")
    try:
        files = {}
        for rel, size in (("Images/jpg/Vacances été.jpg", 2 * 1024 * 1024), ("Documents/pdf/Rapport.pdf", 300 * 1024),
                          ("Documents/docx/rapport final.docx", 20 * 1024 * 1024), ("Textes/txt/notes.txt", 100)):
            p = os.path.join(tmp, "dest", *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.truncate(size)
            files[rel] = p
        db = os.path.join(tmp, "index.sqlite")
        idx = Index(db)
        assert idx.journal_mode == "wal"
        idx.add({"current_path": files["Images/jpg/Vacances été.jpg"], "category": "Images", "status": "OK",
                 "orig_path": "/media/disque/DCIM/f000001.jpg"})
        n = idx.add_many([
            {"dest_path": files["Documents/pdf/Rapport.pdf"], "src": "/media/disque/f000002.bin",
             "category": "Documents", "ext": "pdf", "size": 300 * 1024, "status": "FIX"},
            {"current_path": files["Documents/docx/rapport final.docx"], "category": "Documents",
             "orig_path": "/media/disque/Travail/rapport final.docx", "status": "OK"},
            {"current_path": files["Textes/txt/notes.txt"], "category": "Textes", "status": "OK"},
        ])
        assert n == 3 and idx.count() == 4
        idx.add({"current_path": files["Textes/txt/notes.txt"], "category": "Textes", "status": "DUP"})  # upsert
        assert idx.count() == 4

        names = lambda rows: sorted(r["filename"] for r in rows)  # noqa: E731
        assert names(idx.search("RAPPORT")) == ["Rapport.pdf", "rapport final.docx"]
        assert names(idx.search("rapport final")) == ["rapport final.docx"]
        assert names(idx.search("rapport travail")) == ["rapport final.docx"]   # mot trouvé dans orig_path
        assert names(idx.search('"rapport final"')) == ["rapport final.docx"]
        assert names(idx.search("ÉTÉ")) == ["Vacances été.jpg"]
        assert names(idx.search("ext:pdf")) == ["Rapport.pdf"]
        assert names(idx.search("ext:pdf,docx")) == ["Rapport.pdf", "rapport final.docx"]
        assert names(idx.search("cat:images")) == ["Vacances été.jpg"]
        assert names(idx.search(">10M")) == ["rapport final.docx"]
        assert names(idx.search("<500K")) == ["Rapport.pdf", "notes.txt"]
        assert names(idx.search(">=1,5Mo cat:Doc")) == ["rapport final.docx"]
        assert names(idx.search("", category="Textes")) == ["notes.txt"]
        assert names(idx.search("", ext="jpg")) == ["Vacances été.jpg"]
        assert len(idx.search("", limit=2)) == 2
        st = idx.stats()
        assert st["Documents"]["count"] == 2 and st["Documents"]["bytes"] == 300 * 1024 + 20 * 1024 * 1024

        os.remove(files["Documents/pdf/Rapport.pdf"])
        r = idx.search("ext:pdf")[0]
        assert r["exists"] is False and r["missing"] is True
        assert idx.search("ext:docx")[0]["exists"] is True
        idx.close()
        idx2 = Index(db)
        assert idx2.count() == 4
        idx2.close()

        # Ouverture dans l'explorateur, par plateforme
        orig_popen, orig_plat, orig_which = index_locator.subprocess.Popen, index_locator._platform, index_locator._which
        index_locator.subprocess.Popen = FakePopen
        try:
            log = DenseLogger("TEST")
            doc = files["Documents/docx/rapport final.docx"]
            index_locator._platform = lambda: "win32"
            FakePopen.calls = []
            assert locate_and_open(doc, log)
            assert FakePopen.calls[-1] == 'explorer /select,"%s"' % os.path.normpath(doc)

            index_locator._platform = lambda: "darwin"
            assert locate_and_open(doc)
            assert FakePopen.calls[-1] == ["open", "-R", doc]

            index_locator._platform = lambda: "linux"
            index_locator._which = lambda name: "/usr/bin/" + name
            FakePopen.calls, FakePopen.code = [], 0
            assert locate_and_open(doc)
            cmd = FakePopen.calls[-1]
            assert cmd[0] == "dbus-send" and "org.freedesktop.FileManager1.ShowItems" in cmd
            assert cmd[-2].startswith("array:string:file://") and "%20" in cmd[-2]

            FakePopen.calls, FakePopen.code = [], 1        # pas de service D-Bus → xdg-open
            assert locate_and_open(doc)
            assert FakePopen.calls[-1] == ["xdg-open", os.path.dirname(doc)], FakePopen.calls

            index_locator._which = lambda name: None        # rien d'installé
            assert locate_and_open(doc) is False

            # Fichier disparu : WARN + dossier parent existant le plus proche
            index_locator._which = lambda name: "/usr/bin/" + name
            gone = os.path.join(tmp, "dest", "Documents", "disparu", "x.pdf")
            FakePopen.calls = []
            assert locate_and_open(gone, log)
            assert FakePopen.calls[-1] == ["xdg-open", os.path.join(tmp, "dest", "Documents")]
            assert any("[WARN]" in l for l in log.tail())
            index_locator._platform = lambda: "win32"
            assert locate_and_open(gone)
            assert FakePopen.calls[-1] == ["explorer", os.path.normpath(os.path.join(tmp, "dest", "Documents"))]
        finally:
            index_locator.subprocess.Popen = orig_popen
            index_locator._platform = orig_plat
            index_locator._which = orig_which
        print("OK")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
