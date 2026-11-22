#!/usr/bin/env python3
"""Test des rapports HTML / JSON / TXT (y compris chaînes piégées et données incomplètes)."""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from turbo.reporter import write_reports, human_size, french_date  # noqa: E402
from turbo.dense_logger import DenseLogger  # noqa: E402

EVIL = '<script>alert("x")</script>'


def main():
    tmp = tempfile.mkdtemp(prefix="mosaik_rapport_")
    try:
        data = {
            "source": "/dev/sdb1 " + EVIL, "dest": "/home/u/Récupération", "started": 1795000000,
            "finished": 1795000125, "bytes_total": 3 * 1024 ** 3, "files_total": 1234,
            "per_category": {"Images": {"count": 1000, "bytes": 2 * 1024 ** 3},
                             "Documents": {"count": 234, "bytes": 1024 ** 3}, EVIL: {"count": 1, "bytes": 0}},
            "statuses": {"OK": 1000, "FIX": 200, "DUP": 30, "WARN": 3, "ERR": 1},
            "repairs": [{"tool": "fsck", "status": "OK", "cmd": "fsck -n /dev/sdb1"},
                        {"tool": EVIL, "status": "ERR", "cmd": "x && y"}],
            "locked": [{"source": "/dev/sdc", "kind": "BitLocker", "reason": "clé requise"}],
            "skipped": [{"path": "/x/" + EVIL, "reason": "illisible"}],
            "duplicates": {"count": 30, "bytes": 5 * 1024 ** 2}, "mode": "montage",
            "log_tail": ["[12:00:00] [OK  ] [TRI] a → b", EVIL], "extra": {1, 2},
        }
        log = DenseLogger("TEST")
        out = write_reports(os.path.join(tmp, "rapports"), data, logger=log)
        for k in ("html", "json", "txt"):
            assert os.path.isfile(out[k]), out[k]
        js = json.load(open(out["json"], encoding="utf-8"))
        assert js["files_total"] == 1234 and js["_meta"]["generateur"] == "Mosaïk"
        page = open(out["html"], encoding="utf-8").read()
        assert "<title>Rapport Mosaïk</title>" in page
        assert "<script>" not in page and "&lt;script&gt;" in page
        assert "#26EFC5" in page and "Poppins" in page
        assert "http://" not in page and "https://" not in page and "<link" not in page
        assert "3,0 Go" in page and "2 min 05 s" in page
        assert "x &amp;&amp; y" in page
        txt = open(out["txt"], encoding="utf-8").read()
        assert "RAPPORT MOSAÏK" in txt and "1234" in txt and "BitLocker" in txt
        assert any("[OK  ] [RAPPORT]" in l for l in log.tail())

        # Données presque vides : doit fonctionner
        out2 = write_reports(os.path.join(tmp, "vide"), {})
        assert "Rapport Mosaïk" in open(out2["html"], encoding="utf-8").read()
        out3 = write_reports(os.path.join(tmp, "partiel"), {"duplicates": 4, "statuses": None, "per_category": {"A": 3}})
        assert json.load(open(out3["json"], encoding="utf-8"))["duplicates"] == 4

        assert human_size(0) == "0 o" and human_size(1536) == "1,5 Ko" and human_size(5 * 1024 ** 4) == "5,0 To"
        assert "novembre" in french_date(1795000000) or "décembre" in french_date(1795000000)
        print("OK")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
