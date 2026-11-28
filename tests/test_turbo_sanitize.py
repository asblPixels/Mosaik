#!/usr/bin/env python3
"""Effacement sécurisé (sanitize) : analyse des outils, garde-fous, vérification.

Les tests destructifs n'utilisent qu'un périphérique loop créé pour l'occasion
(root + losetup requis, sinon ignorés).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from turbo import sanitize as s  # noqa: E402

NVME_ID_CTRL = json.dumps({"vid": 5197, "sn": "S4EWNX0R123456   ", "mn": "Samsung SSD 970 EVO Plus 1TB",
                           "oacs": 23, "fna": 4, "sanicap": 3})
HDPARM_I = """
/dev/sdb:

ATA device, with non-removable media
\tModel Number:       Samsung SSD 860 EVO 500GB
\tSerial Number:      S3Z1NB0K123456X
Commands/features:
\t   *\tSANITIZE feature set
\t   *\tCRYPTO_SCRAMBLE_EXT command
\t   *\tBLOCK_ERASE_EXT command
Security: 
\tMaster password revision code = 65534
\t\tsupported
\tnot\tenabled
\tnot\tlocked
\t\tfrozen
\tnot\texpired: security count
\t\tsupported: enhanced erase
\t2min for SECURITY ERASE UNIT. 8min for ENHANCED SECURITY ERASE UNIT.
"""


class Parsing(unittest.TestCase):
    def test_nvme_caps(self):
        c = s.parse_nvme_id_ctrl(NVME_ID_CTRL)
        self.assertEqual(c["serial"], "S4EWNX0R123456")
        self.assertTrue(c["sanitize_crypto"] and c["sanitize_block"] and c["format_crypto"] and c["format"])
        self.assertFalse(c["sanitize_overwrite"])
        self.assertEqual(s.parse_nvme_id_ctrl("pas du json"), {})

    def test_hdparm_caps(self):
        c = s.parse_hdparm_identify(HDPARM_I)
        self.assertEqual(c["serial"], "S3Z1NB0K123456X")
        self.assertTrue(c["security_supported"] and c["enhanced_erase"] and c["frozen"])
        self.assertFalse(c["locked"] or c["enabled"])
        self.assertEqual(c["erase_minutes"], 8)
        self.assertTrue(c["sanitize_crypto"] and c["sanitize_block"])
        c2 = s.parse_hdparm_identify(HDPARM_I.replace("\t\tfrozen", "\tnot\tfrozen")
                                     .replace("\t\tsupported: enhanced erase", "\tnot\tsupported: enhanced erase"))
        self.assertFalse(c2["frozen"] or c2["enhanced_erase"])

    def test_ata_sanitize_status(self):
        self.assertEqual(s.parse_ata_sanitize_status("State: SD2 Sanitize operation In Process\nProgress: 0x4000"),
                         "en_cours")
        self.assertEqual(s.parse_ata_sanitize_status("State: SD0 Sanitize Idle\nLast Sanitize Operation "
                                                     "Completed Without Error"), "ok")
        self.assertEqual(s.parse_ata_sanitize_status("Last Sanitize Operation Completed With Error"), "echec")

    def test_inspect_orders_methods_and_frozen(self):
        def fake(cmd, timeout=60):
            if cmd[0] == "nvme":
                return 0, NVME_ID_CTRL, ""
            return 0, HDPARM_I, ""
        orig_sys = s._sys
        try:
            s._sys = lambda name, rel, default="": {"size": "1000", "queue/rotational": "0"}.get(rel, default)
            n = s.inspect("/dev/nvme0n1", runner=fake)
            self.assertEqual(n["methods"][:4], ["nvme-sanitize-crypto", "nvme-sanitize-block",
                                                "nvme-format-crypto", "nvme-format-user"])
            a = s.inspect("/dev/sdb", runner=fake)
            self.assertEqual(a["methods"][:2], ["ata-sanitize-crypto", "ata-sanitize-block"])
            self.assertNotIn("ata-secure-erase", a["methods"])      # « frozen » : Secure Erase impossible
            self.assertTrue(a.get("frozen") and a["notes"])
            self.assertEqual(a["methods"][-1], "zero-fill")
        finally:
            s._sys = orig_sys

    def test_commands(self):
        info = {"device": "/dev/nvme0n1"}
        self.assertEqual(s.commands(info, "nvme-sanitize-crypto"), [["nvme", "sanitize", "/dev/nvme0", "--sanact=4"]])
        ata = s.commands({"device": "/dev/sdb"}, "ata-secure-erase-enhanced")
        self.assertIn("--security-erase-enhanced", ata[1])
        self.assertIn(s.ATA_PASSWORD, ata[0])                       # mot de passe documenté
        self.assertEqual(s.nvme_controller("/dev/nvme12n3"), "/dev/nvme12")


class Verification(unittest.TestCase):
    def test_offsets_cover_disk(self):
        size = 1 << 30
        offs = s.sample_offsets(size, seed="x")
        self.assertEqual(offs[0], 0)
        self.assertEqual(offs[-1], size - s.SAMPLE_SIZE)
        self.assertTrue(all(o % s.SAMPLE_SIZE == 0 for o in offs))
        self.assertGreaterEqual(len(offs), s.SAMPLES - 2)
        gaps = [b - a for a, b in zip(offs, offs[1:])]
        self.assertLess(max(gaps), size // 20)                     # aucune grande zone non contrôlée

    def test_verify(self):
        self.assertTrue(s.verify(["a", "b"], ["c:z", "d:z"])["ok"])
        self.assertFalse(s.verify(["a", "b"], ["a", "d"])["ok"])  # un échantillon inchangé
        self.assertTrue(s.verify(["0:z", "0:z"], ["0:z", "0:z"])["ok"])  # disque déjà vide


class Safeguards(unittest.TestCase):
    def test_token_phrase_expiry(self):
        plan = {"device": "/dev/nulle", "serial": "SN1", "size": 1, "confirm_phrase": "EFFACER SN1",
                "expires": time.time() + 60, "method": "zero-fill", "commands": [["true"]]}
        s._PLANS["t1"] = dict(plan)
        with self.assertRaises(s.SanitizeError):
            s.execute("t1", "EFFACER SN2")
        with self.assertRaises(s.SanitizeError):
            s.execute("t1", "EFFACER SN1")                         # jeton consommé par l'essai précédent
        s._PLANS["t2"] = dict(plan, expires=time.time() - 1)
        with self.assertRaisesRegex(s.SanitizeError, "expiré"):
            s.execute("t2", "EFFACER SN1")

    @unittest.skipIf(os.name == "nt", "Linux uniquement")
    def test_partition_refused(self):
        orig = os.path.exists
        try:
            os.path.exists = lambda p: True if p.endswith("/partition") or p.startswith(("/sys/class/block/", "/dev/")) \
                else orig(p)
            self.assertTrue(any("partition" in x for x in s.safety_problems("/dev/sdz1")))
        finally:
            os.path.exists = orig

    @unittest.skipUnless(os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0 and shutil.which("losetup")
                         and shutil.which("blkdiscard"), "root + losetup + blkdiscard requis")
    def test_real_erase_on_loop_device(self):
        tmp = tempfile.mkdtemp()
        img = os.path.join(tmp, "disque.img")
        with open(img, "wb") as f:
            f.write(os.urandom(16 << 20))
        loop = subprocess.run(["losetup", "--find", "--show", img], capture_output=True, text=True).stdout.strip()
        if not loop:
            self.skipTest("périphérique loop indisponible")
        try:
            plan = s.make_plan(loop, "zero-fill")
            self.assertEqual(plan["problems"], [])
            s.execute(plan["token"], plan["confirm_phrase"], report_dir=os.path.join(tmp, "certs")).join(120)
            st = s.status()
            self.assertEqual(st["state"], "termine", st)
            self.assertEqual(st["result"]["verification"]["changed"], st["result"]["verification"]["comparable"])
            with open(img, "rb") as f:
                self.assertFalse(f.read().strip(b"\x00"))
            self.assertTrue(os.path.exists(st["result"]["certificate"]))
        finally:
            subprocess.run(["losetup", "-d", loop])
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=1)
