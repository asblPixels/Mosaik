#!/usr/bin/env python3
"""Tests fonctionnels du moteur mosaik.turbo (bibliothèque standard uniquement)."""
import datetime
import io
import os
import re
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from mosaik.turbo import adaptive, classifier, crypto_lock, fs_universal, mounter, reporter  # noqa: E402
from mosaik.turbo import repair_runner  # noqa: E402
from mosaik.turbo.dense_logger import DenseLogger  # noqa: E402
from mosaik.turbo.index_locator import Index, open_command  # noqa: E402
from mosaik.turbo.pipeline import Pipeline  # noqa: E402
from mosaik.turbo.sector_reader import BAD, DONE, TODO, SectorMap, SectorReader, parse_offset  # noqa: E402
from mosaik.turbo.syscmd import Runner  # noqa: E402

LINE = re.compile(r"^\[\d\d:\d\d:\d\d\] \[(OK|FIX|DUP|WARN|ERR|INFO)\] \[[^\]]+\] [^\n|]+( \| .+)?$")


def quiet():
    return DenseLogger()


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mosaik-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self, *p):
        return os.path.join(self.tmp, *p)

    def write(self, rel, data):
        p = self.path(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p


class TestLogger(unittest.TestCase):
    def test_one_line_per_event_and_counters(self):
        clock = lambda: datetime.datetime(2026, 1, 2, 3, 4, 5)  # noqa: E731
        lg = DenseLogger(clock=clock)
        line = lg.dup("dedup", "doublon\nisolé", taille=12, key="secret")
        self.assertEqual(line, "[03:04:05] [DUP] [dedup] doublon isolé | taille=12 key=***")
        lg.ok("x", "a")
        lg.err("x", "b", erreur=OSError("disque"))
        for ln in lg.tail():
            self.assertRegex(ln, LINE)
        self.assertEqual(lg.summary()["DUP"], 1)
        self.assertEqual(lg.summary()["ERR"], 1)
        with self.assertRaises(ValueError):
            lg.log("BAVARD", "x", "y")


class TestSectorMap(Tmp):
    def test_parse_offset(self):
        self.assertEqual(parse_offset("0x1000"), 4096)
        self.assertEqual(parse_offset("4096"), 4096)
        self.assertEqual(parse_offset("2K"), 2048)
        self.assertEqual(parse_offset("1M"), 1 << 20)
        self.assertIsNone(parse_offset(""))
        with self.assertRaises(ValueError):
            parse_offset("abc")

    def test_extension_on_resume_keeps_done_and_bad(self):
        mp = self.path("r.map")
        m = SectorMap(mp, 0, 4096)
        m.set(0, 1024, DONE)
        m.set(1024, 512, BAD)
        m.save()
        m2 = SectorMap(mp, 0, 8192)              # plage élargie
        self.assertEqual(m2.status_at(0), DONE)
        self.assertEqual(m2.status_at(1024), BAD)
        self.assertEqual(m2.status_at(2048), TODO)
        self.assertEqual(m2.status_at(6000), TODO)   # zone ajoutée : à traiter
        self.assertEqual(m2.totals()[DONE], 1024)
        self.assertEqual(sum(n for _s, n, _st in m2.segments), 8192)

    def test_ddrescue_format(self):
        mp = self.path("d.map")
        m = SectorMap(mp, 0, 2048)
        m.set(0, 512, DONE)
        m.save()
        lines = [ln for ln in open(mp) if not ln.startswith("#")]
        self.assertRegex(lines[0], r"^0x[0-9A-F]+\s+\?\s+1")
        self.assertRegex(lines[1], r"^0x00000000\s+0x00000200\s+\+")
        self.assertRegex(lines[2], r"^0x00000200\s+0x00000600\s+/")


class TestSectorReader(Tmp):
    def _source(self, size=64 * 1024):
        data = bytes((i * 7) % 251 for i in range(size))
        return self.write("src.img", data), data

    def test_bad_sectors_skipped_then_resumed(self):
        src, data = self._source()
        bad = {8192, 8704}
        healthy = [False]

        def flaky(fd, n, off):
            if not healthy[0] and any(off <= b < off + n for b in bad):
                raise OSError(5, "I/O error")
            return os.pread(fd, n, off) if hasattr(os, "pread") else (os.lseek(fd, off, 0), os.read(fd, n))[1]

        out = self.path("copy.img")
        r = SectorReader(src, out, sector_size=512, retries=1, block_sectors=8, logger=quiet(), read_fn=flaky)
        tot = r.run()
        self.assertEqual(tot[BAD], 1024)
        self.assertEqual(r.bad_sectors, 2)
        got = open(out, "rb").read()
        self.assertEqual(got[8192:9216], b"\x00" * 1024)
        self.assertEqual(got[:8192], data[:8192])
        # reprise : le support « guérit », seules les zones HS sont relues
        healthy[0] = True
        r2 = SectorReader(src, out, sector_size=512, retry_bad=True, logger=quiet(), read_fn=flaky)
        self.assertEqual(r2.run()[BAD], 0)
        self.assertEqual(r2.bytes_read, 1024)
        self.assertEqual(open(out, "rb").read(), data)

    def test_offsets_and_range_extension(self):
        src, data = self._source()
        out = self.path("part.img")
        SectorReader(src, out, sector_size=4096, offset_start="0x1000", offset_end="16K", logger=quiet()).run()
        self.assertEqual(open(out, "rb").read(), data[4096:16384])
        r = SectorReader(src, out, sector_size=4096, offset_start="0x1000", offset_end="32K", logger=quiet())
        r.run()
        self.assertEqual(r.bytes_read, 16384)        # seule l'extension est lue
        self.assertEqual(open(out, "rb").read(), data[4096:32768])

    def test_sector_size_validation(self):
        src, _ = self._source(4096)
        with self.assertRaises(ValueError):
            SectorReader(src, self.path("x"), sector_size=1000)


def jpeg(n=3000, seed=1):
    return b"\xff\xd8\xff\xe0" + bytes((i * seed) % 256 for i in range(n)) + b"\xff\xd9"


def docx_bytes():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w/>")
    return b.getvalue()


class TestClassifier(Tmp):
    def test_identify(self):
        cases = {
            "f123456.doc": (jpeg(), "jpg", "Images", True),
            "sans_ext": (b"%PDF-1.7\n" + b"x" * 100, "pdf", "PDF", True),
            "rapport.zip": (docx_bytes(), "docx", "Documents", True),
            "photo.jpeg": (jpeg(), "jpg", "Images", False),
            "base.bin": (b"SQLite format 3\x00" + b"\x00" * 100, "sqlite", "Bases_de_donnees", True),
            "son.dat": (b"RIFF\x00\x00\x00\x00WAVEfmt " + b"\x00" * 64, "wav", "Audio", True),
            "film": (b"\x00\x00\x00\x18ftypisom" + b"\x00" * 64, "mp4", "Videos", True),
            "liste.txt": (b"a;b;c\n1;2;3\n4;5;6\n", "txt", "Documents", False),
        }
        for name, (data, ext, cat, fixed) in cases.items():
            info = classifier.identify(self.write("id/" + name, data))
            self.assertEqual((info["ext"], info["category"], info["fixed"]), (ext, cat, fixed), name)

    def _messy(self):
        self.write("src/a/f000001.bin", jpeg(5000, 3))
        self.write("src/b/copie.jpg", jpeg(5000, 3))              # doublon exact
        self.write("src/c/autre.jpg", jpeg(5000, 5))              # même taille, contenu différent
        big = b"Z" * 200000
        self.write("src/d/gros1", b"%PDF-1.4" + big + b"1")
        self.write("src/d/gros2", b"%PDF-1.4" + big + b"2")       # même début (hash rapide égal)
        self.write("src/e/gros3", b"%PDF-1.4" + big + b"1")       # doublon complet
        self.write("src/f/rapport", docx_bytes())

    def test_funnel_dedup_with_move(self):
        """Bugfix 1 : en mode déplacement, les doublons suivants sont comparés au fichier déplacé."""
        self._messy()
        dest = self.path("dest")
        idx = Index(os.path.join(dest, "i.sqlite"))
        cl = classifier.Classifier(dest, quiet(), idx, move_files=True, workers=3)
        st = cl.organize(self.path("src"))
        idx.commit()
        self.assertEqual(st["files"], 7)
        self.assertEqual(st["duplicates"], 2)
        dups = [f for r, _d, fs in os.walk(os.path.join(dest, "_Doublons")) for f in fs]
        self.assertEqual(len(dups), 2)
        self.assertFalse(any(fs for _r, _d, fs in os.walk(self.path("src"))))   # tout a été déplacé
        for refs in cl.dedup.seen_by_size.values():
            for p in refs:
                self.assertTrue(os.path.exists(p), p)
                self.assertTrue(p.startswith(dest))
        self.assertTrue(os.path.exists(os.path.join(dest, "Documents", "docx", "rapport.docx")))
        self.assertEqual(idx.count(), 7)
        idx.close()

    def test_copy_mode_keeps_source_and_skips_dest_inside_source(self):
        self._messy()
        dest = self.path("src", "trie")
        cl = classifier.Classifier(dest, quiet(), None, move_files=False)
        st = cl.organize(self.path("src"))
        self.assertEqual(st["files"], 7)
        self.assertTrue(os.path.exists(self.path("src/a/f000001.bin")))
        st2 = classifier.Classifier(self.path("x"), quiet()).organize(self.path("src"))
        self.assertEqual(st2["files"], 7 + 0 + 7)   # la 2e passe voit la source + l'arbre trié


    def test_root_exclusion(self):
        self.write("rec/LISEZMOI.txt", b"rapport")
        self.write("rec/sub/LISEZMOI.txt", b"vrai fichier")
        self.write("rec/a.pdf", b"%PDF-1.4 x")
        st = classifier.Classifier(self.path("o"), quiet(), exclude=["LISEZMOI.txt"]).organize(self.path("rec"))
        self.assertEqual(st["files"], 2)


class TestFsDetection(unittest.TestCase):
    def buf(self, size=fs_universal.HEAD_SIZE):
        return bytearray(size)

    def test_signatures(self):
        def put(b, off, data):
            b[off:off + len(data)] = data
            return b
        b = self.buf()
        put(b, 1080, b"\x53\xef")
        put(b, 1024 + 0x60, struct.pack("<I", 0x40))
        self.assertEqual(fs_universal.detect_signature(bytes(b)), "ext4")
        b = self.buf(); put(b, 1080, b"\x53\xef"); put(b, 1024 + 0x5C, struct.pack("<I", 4))
        self.assertEqual(fs_universal.detect_signature(bytes(b)), "ext3")
        checks = [(0x8000, b"JFS1", "jfs"), (0, b"XFSB", "xfs"), (0x10040, b"_BHRfS_M", "btrfs"),
                  (3, b"NTFS    ", "ntfs"), (3, b"EXFAT   ", "exfat"), (82, b"FAT32   ", "vfat"),
                  (1024, b"H+", "hfsplus"), (0x10034, b"ReIsEr2Fs", "reiserfs"), (4086, b"SWAPSPACE2", "swap"),
                  (0x8001, b"CD001", "iso9660"), (544, struct.pack("<I", 0x42465331), "befs"),
                  (8192 + 1372, struct.pack("<I", 0x00011954), "ufs"), (0, b"DOS\x01", "affs"),
                  (32, b"NXSB", "apfs"), (0, b"hsqs", "squashfs")]
        for off, sig, name in checks:
            self.assertEqual(fs_universal.detect_signature(bytes(put(self.buf(), off, sig))), name, name)
        self.assertEqual(fs_universal.detect_signature(b"\x00" * 1024, 174848), "c64")
        self.assertIsNone(fs_universal.detect_signature(bytes(self.buf())))

    def test_plan_fallbacks_end_with_sector(self):
        self.assertEqual(fs_universal.plan("jfs"), ["mount", "sector"])
        self.assertEqual(fs_universal.plan("ntfs")[:3], ["mount", "tsk", "7z"])
        self.assertEqual(fs_universal.plan(None), ["sector"])
        self.assertIn("c1541", fs_universal.plan("c64"))


class TestCryptoAndMount(Tmp):
    def test_crypto_detection_and_locked_status(self):
        luks = self.write("luks.img", b"LUKS\xba\xbe\x00\x02" + b"\x00" * 8192)
        bl = self.write("bl.img", b"\xeb\x58\x90-FVE-FS-" + b"\x00" * 8192)
        rnd = self.write("vc.img", os.urandom(65536))
        self.assertEqual(crypto_lock.detect(luks), "luks")
        self.assertEqual(crypto_lock.detect(bl), "bitlocker")
        self.assertEqual(crypto_lock.detect(rnd), "veracrypt?")
        lg = quiet()
        self.assertEqual(crypto_lock.unlock(luks, None, lg).status, "LOCKED")
        self.assertEqual(crypto_lock.unlock(rnd, None, lg).status, "ENCRYPTED")
        run = Runner(dry_run=True)
        res = crypto_lock.unlock(luks, "phrase secrète", lg, run)
        self.assertEqual(res.status, "UNLOCKED")
        self.assertIn("--readonly", run.history[0])
        self.assertNotIn("phrase secrète", " ".join(run.history[0]) + " ".join(lg.tail()))

    def test_mount_commands_are_read_only(self):
        cmd = mounter.mount_cmd("/dev/sdb1", "/mnt/x", "ext4")
        self.assertEqual(cmd[:3], ["mount", "-t", "ext4"])
        opts = cmd[cmd.index("-o") + 1].split(",")
        self.assertEqual(opts[0], "ro")
        self.assertIn("noload", opts)
        self.assertIn("norecovery", mounter.mount_options("xfs"))
        self.assertTrue(mounter.mount_options("jfs").startswith("ro"))
        net = mounter.parse_network("smb://alice:pw@nas.local/photos/2023")
        self.assertEqual((net["scheme"], net["host"], net["user"]), ("smb", "nas.local", "alice"))
        cmd, sub = mounter.network_cmd(net, "/mnt/n", True, "/tmp/c")
        self.assertIn("//nas.local/photos", cmd)
        self.assertTrue(cmd[-1].startswith("ro,"))
        self.assertEqual(sub, "2023")
        self.assertNotIn("pw", " ".join(cmd))
        cmd, _ = mounter.network_cmd(mounter.parse_network("sftp://bob@srv:2222/data"), "/mnt/s")
        self.assertEqual(cmd[:3], ["sshfs", "-o", "ro,reconnect,ServerAliveInterval=15"])
        cmd, _ = mounter.network_cmd(mounter.parse_network("nfs://srv/export"), "/mnt/f")
        self.assertIn("srv:/export", cmd)
        self.assertEqual(mounter.source_kind("smb://x/y"), "network")
        self.assertEqual(mounter.source_kind(self.tmp), "directory")

    def test_repair_refused_on_original(self):
        lg = quiet()
        r = repair_runner.check("ext4", "/dev/null", lg, repair=True, is_copy=False, runner=Runner(dry_run=True))
        self.assertEqual(r.action, "vérification")
        self.assertIn("-n", repair_runner.command("jfs", "/dev/x"))
        self.assertIn("--readonly", repair_runner.command("btrfs", "/dev/x"))


class TestIndexReport(Tmp):
    def test_live_presence_and_open_command(self):
        idx = Index(self.path("i.sqlite"))
        p1 = self.write("a/facture_2023.pdf", b"%PDF")
        idx.add("facture_2023.pdf", "pdf", "PDF", 4, 0, "/orig/facture_2023.pdf", p1, "OK")
        idx.add("facture_2022.pdf", "pdf", "PDF", 4, 0, "/orig/x", self.path("a/disparu.pdf"), "OK")
        idx.add("photo.jpg", "jpg", "Images", 4, 0, "/orig/p", self.path("p.jpg"), "OK")
        idx.commit()
        res = idx.search("facture")
        self.assertEqual([r["presence"] for r in res], ["MANQUANT", "EXISTE"])
        self.assertEqual(len(idx.search("2023 facture")), 1)
        self.assertEqual(len(idx.search("", category="Images")), 1)
        self.assertEqual(len(idx.search("50%")), 0)
        self.assertEqual(idx.db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        idx.close()
        self.assertEqual(open_command(p1, "win32")[0], "explorer")
        self.assertEqual(open_command(p1, "darwin")[:2], ["open", "-R"])
        self.assertEqual(open_command(p1, "linux"), ["xdg-open", os.path.dirname(p1)])

    def test_report_formats(self):
        data = {"source": "/s", "dest": "/d", "duration": 2, "bytes": 4_000_000, "files": 3, "duplicates": 1,
                "fixed": 1, "errors": 0, "by_category": {"Images": {"count": 3, "bytes": 4_000_000}},
                "repairs": [{"status": "OK", "fs": "jfs", "action": "vérification", "target": "/dev/x"}],
                "locked": [{"status": "LOCKED", "device": "/dev/y", "kind": "luks"}], "method": "dossier"}
        paths = reporter.write(self.tmp, data)
        self.assertEqual(set(paths), {"html", "json", "txt"})
        txt = open(paths["txt"], encoding="utf-8").read()
        self.assertIn("2.00 Mo/s", txt)
        self.assertIn("LOCKED", txt)
        self.assertIn("<table>", open(paths["html"], encoding="utf-8").read())


class TestPipeline(Tmp):
    def test_directory_pipeline(self):
        self.write("src/f1.doc", jpeg(4000, 7))
        self.write("src/x/f1_copy", jpeg(4000, 7))
        self.write("src/notes.txt", b"bonjour\n" * 20)
        p = Pipeline({"source": self.path("src"), "dest": self.path("out")})
        st = p.run()
        self.assertEqual(st["phase"], "termine", st["log"])
        self.assertEqual(st["result"]["files"], 3)
        self.assertEqual(st["result"]["duplicates"], 1)
        for f in ("mosaik_rapport.html", "mosaik_rapport.json", "mosaik_rapport.txt", "mosaik.log"):
            self.assertTrue(os.path.exists(self.path("out", "_Rapport", f)), f)
        for ln in open(self.path("out", "_Rapport", "mosaik.log"), encoding="utf-8"):
            self.assertRegex(ln.rstrip("\n"), LINE)
        self.assertTrue(os.path.exists(self.path("src", "f1.doc")))     # source intacte

    def test_raw_image_sector_mode_with_carver(self):
        img = self.write("raw.img", os.urandom(4096) + jpeg(8000, 9) + b"\x00" * 4096)

        def fake_carver(image, out, logger, stop):
            data = open(image, "rb").read()
            i = data.find(b"\xff\xd8\xff\xe0")
            j = data.find(b"\xff\xd9", i) + 2
            p = os.path.join(out, "carve", "jpg_%x.jpg" % i)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "wb").write(data[i:j])
            return out

        p = Pipeline({"source": img, "dest": self.path("out"), "sector_mode": True, "sector_size": 512},
                     carver=fake_carver, runner=Runner())
        st = p.run()
        self.assertEqual(st["phase"], "termine", st["log"])
        self.assertEqual(st["result"]["files"], 1, st["log"])
        self.assertTrue(os.path.exists(self.path("out", "_Travail", "image-secteurs.img.map")))
        self.assertIn("secteur", st["result"]["method"])

    def test_locked_volume_reported_not_blocking(self):
        img = self.write("luks.img", b"LUKS\xba\xbe\x00\x02" + b"\x00" * 70000)
        st = Pipeline({"source": img, "dest": self.path("out")}).run()
        self.assertEqual(st["phase"], "termine")
        self.assertEqual(st["result"]["locked"][0]["status"], "LOCKED")

    def test_refuses_source_inside_dest(self):
        os.makedirs(self.path("out", "src"))
        st = Pipeline({"source": self.path("out", "src"), "dest": self.path("out")}).run()
        self.assertEqual(st["phase"], "erreur")


class TestHttpApi(Tmp):
    """Serveur local réel : jeton obligatoire, tri, recherche, ouverture limitée à l'index."""

    def test_server_endpoints(self):
        import json
        import subprocess
        import time
        import urllib.request
        self.write("src/f1.doc", jpeg(3000, 11))
        port = 18000 + os.getpid() % 1000
        proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "mosaik.py"), "--sans-root", "--no-browser",
                                 "--port", str(port)], stdout=subprocess.PIPE, text=True)
        try:
            url = proc.stdout.readline().split(" ", 1)[1].strip()
            token = url.split("t=")[1]
            base = "http://127.0.0.1:%d" % port

            def call(path, body=None, tok=token):
                req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                             headers={"X-Mosaik-Token": tok, "Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(req, timeout=10) as r:
                        return r.status, r.read()
                except urllib.error.HTTPError as e:
                    return e.code, e.read()

            self.assertEqual(call("/api/turbo/status", tok="mauvais")[0], 403)
            code, page = call("/")
            self.assertEqual(code, 200)
            self.assertIn(b"Bit-\xc3\xa0-Bit", page)
            self.assertEqual(call("/classique")[0], 200)
            self.assertEqual(call("/fonts/InstrumentSans-Regular.woff2", tok="")[0], 200)
            dest = self.path("out")
            code, body = call("/api/turbo/run", {"source": self.path("src"), "dest": dest})
            self.assertEqual(code, 200, body)
            for _ in range(100):
                st = json.loads(call("/api/turbo/status")[1])
                if st["phase"] in ("termine", "erreur"):
                    break
                time.sleep(0.1)
            self.assertEqual(st["phase"], "termine", st)
            res = json.loads(call("/api/turbo/search?q=f1&dest=" + urllib.request.quote(dest))[1])
            self.assertEqual(res["results"][0]["filename"], "f1.jpg")
            self.assertEqual(res["results"][0]["presence"], "EXISTE")
            self.assertEqual(call("/api/turbo/open", {"id": 999, "dest": dest})[0], 404)
            self.assertEqual(call("/api/turbo/report?dest=" + urllib.request.quote(dest))[0], 200)
            self.assertEqual(call("/api/turbo/run", {"source": self.path("nope"), "dest": dest})[0], 400)
        finally:
            proc.terminate()
            proc.wait(10)


class TestAdaptive(unittest.TestCase):
    def test_recommendations(self):
        self.assertGreater(adaptive.recommend("/", cpu=8, ram=8 << 30, kind="nvme")["workers"], 8)
        self.assertEqual(adaptive.recommend("/", cpu=8, ram=8 << 30, kind="usb")["workers"], 2)
        self.assertLessEqual(adaptive.recommend("/", cpu=8, ram=8 << 30, kind="network")["workers"], 4)
        self.assertEqual(adaptive.recommend("/", cpu=32, ram=512 << 20, kind="nvme")["workers"], 2)


class TestNeutrality(unittest.TestCase):
    def test_no_internal_references(self):
        banned = re.compile(r"z\s*pixels|pixel'?s\s*asbl|asblpixels\.be", re.I)
        files = [os.path.join(ROOT, "mosaik_ui-v2.html")]
        for r, _d, fs in os.walk(os.path.join(ROOT, "mosaik")):
            files += [os.path.join(r, f) for f in fs if f.endswith(".py")]
        for f in files:
            if os.path.exists(f):
                self.assertIsNone(banned.search(open(f, encoding="utf-8").read()), f)


if __name__ == "__main__":
    unittest.main(verbosity=1)
