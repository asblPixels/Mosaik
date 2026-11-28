#!/usr/bin/env python3
"""Outils de référence intégrés : GNU ddrescue (clonage), smartctl (santé du disque)."""
import importlib.util
import os
import shutil
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.dirname(HERE)
spec = importlib.util.spec_from_file_location("mosaik_app", os.path.join(ROOT, "mosaik.py"))
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)

ATA_OK = {"model_name": "WDC WD10EZEX", "smart_status": {"passed": True}, "power_on_time": {"hours": 1234},
          "ata_smart_attributes": {"table": [{"id": 5, "raw": {"value": 0}}, {"id": 197, "raw": {"value": 0}},
                                             {"id": 198, "raw": {"value": 0}}]}}
ATA_BAD = {"smart_status": {"passed": True},
           "ata_smart_attributes": {"table": [{"id": 5, "raw": {"value": 120}}, {"id": 197, "raw": {"value": 8}},
                                              {"id": 198, "raw": {"value": 3}}]}}
NVME_WORN = {"smart_status": {"passed": False},
             "nvme_smart_health_information_log": {"media_errors": 2, "percentage_used": 103}}


class Smart(unittest.TestCase):
    def test_healthy(self):
        h = M.parse_smart(ATA_OK)
        self.assertEqual(h["warnings"], [])
        self.assertEqual(h["hours"], 1234)

    def test_failing_ata(self):
        w = " ".join(M.parse_smart(ATA_BAD)["warnings"])
        self.assertIn("8 secteur(s) instable(s), 3 illisible(s)", w)
        self.assertIn("120 secteurs déjà remplacés", w)

    def test_worn_nvme(self):
        w = M.parse_smart(NVME_WORN)["warnings"]
        self.assertEqual(len(w), 3)

    def test_no_data(self):
        self.assertIsNone(M.parse_smart({"json_format_version": [1, 0]}))


class DdrescueMap(unittest.TestCase):
    def test_read_map(self):
        tmp = tempfile.mkdtemp()
        try:
            p = os.path.join(tmp, "x.map")
            with open(p, "w") as f:
                f.write("# Mapfile. Created by GNU ddrescue version 1.27\n# current_pos  current_status  current_pass\n"
                        "0x00100000     +               1\n#      pos        size  status\n"
                        "0x00000000  0x00100000  +\n0x00100000  0x00001000  -\n0x00101000  0x00EFF000  ?\n")
            self.assertEqual(M._read_ddrescue_map(p), [(0, 0x100000, "+"), (0x100000, 0x1000, "-"),
                                                       (0x101000, 0xEFF000, "?")])
            self.assertEqual(M._read_ddrescue_map(os.path.join(tmp, "absent.map")), [])
        finally:
            shutil.rmtree(tmp)

    @unittest.skipUnless(shutil.which("ddrescue") and os.name != "nt", "GNU ddrescue non installé")
    def test_clone_with_ddrescue(self):
        tmp = tempfile.mkdtemp()
        try:
            src, img = os.path.join(tmp, "src.img"), os.path.join(tmp, "copie.img")
            data = os.urandom(3 << 20)
            with open(src, "wb") as f:
                f.write(data)
            job = M.Job()
            self.assertEqual(M.clone_with_ddrescue(src, img, job), [])
            with open(img, "rb") as f:
                self.assertEqual(f.read(), data)
            self.assertEqual(job.pos, len(data))
            self.assertTrue(os.path.exists(img + ".map"))
        finally:
            shutil.rmtree(tmp)


class Inventory(unittest.TestCase):
    def test_inventory_keys(self):
        inv = M.tools_inventory()
        for k in ("ddrescue", "smartctl", "sleuthkit", "nvme", "hdparm"):
            self.assertIn(k, inv)
            self.assertIsInstance(inv[k], bool)


if __name__ == "__main__":
    unittest.main(verbosity=1)
