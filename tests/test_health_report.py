"""Santé du disque (interprétation SMART / Windows) et rapport client HTML."""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from turbo import client_report, health  # noqa: E402


def _ata(pending=0, realloc=0, passed=True, crc=0):
    tab = [{"id": 5, "raw": {"value": realloc}}, {"id": 197, "raw": {"value": pending}},
           {"id": 198, "raw": {"value": 0}}, {"id": 199, "raw": {"value": crc}}]
    return {"model_name": "WDC WD10EZEX", "serial_number": "WD-123", "smart_status": {"passed": passed},
            "ata_smart_attributes": {"table": tab}, "power_on_time": {"hours": 17532}, "temperature": {"current": 38}}


def test_disque_sain():
    h = health.from_smartctl(_ata())
    assert h["verdict"] == "bon" and h["model"] == "WDC WD10EZEX"
    assert any("2,0 ans" in str(i["value"]) for i in h["items"])


def test_secteurs_en_attente_critique():
    h = health.from_smartctl(_ata(pending=8))
    assert h["verdict"] == "critique" and "image disque" in h["advice"].lower()
    item = next(i for i in h["items"] if i["label"] == "Secteurs en attente")
    assert item["level"] == "bad" and item["explain"]


def test_cable_a_surveiller_et_echec():
    assert health.from_smartctl(_ata(crc=12))["verdict"] == "surveiller"
    assert health.from_smartctl(_ata(passed=False))["verdict"] == "critique"


def test_nvme_usure():
    h = health.from_smartctl({"smart_status": {"passed": True}, "nvme_smart_health_information_log": {
        "percentage_used": 85, "available_spare": 100, "available_spare_threshold": 10, "media_errors": 0}})
    assert h["verdict"] == "surveiller"


def test_windows_et_indisponible():
    h = health.from_windows({"FriendlyName": "Samsung SSD", "HealthStatus": "Healthy"},
                            {"ReadErrorsUncorrected": 0, "Wear": 3, "Temperature": 35, "PowerOnHours": 100})
    assert h["verdict"] == "bon" and h["source"] == "windows"
    assert health.from_windows({"HealthStatus": "Unhealthy"}, None)["verdict"] == "critique"
    assert health.from_smartctl({}) is None
    assert health.unavailable("x")["available"] is False


def test_rapport_client():
    files = [{"name": "<script>.jpg", "cat": "Images", "status": "complet", "size": 1234, "origin": ""},
             {"name": "b.pdf", "cat": "Documents", "status": "reconstruit", "size": 99999, "origin": "Docs/b.pdf"}]
    data = {"client": "Mme Dupont", "technicien": "Atelier", "notes": "Disque\nfatigué", "version": "4.0.0",
            "job": {"source": "/dev/sdb", "size": 10 ** 9, "files": files, "dups": 3},
            "health": health.from_smartctl(_ata(pending=2)), "partitions": {"scheme": "MBR", "problems": [],
            "partitions": [{"index": 1, "type": "NTFS", "fs": "NTFS", "label": "", "start": 1048576, "size": 5 * 10 ** 8}]},
            "image": {"image": "/x/image.img", "size": 10 ** 9, "read": 10 ** 9, "bad_bytes": 4096,
                      "hashes": {"sha256": "ab" * 32, "md5": "cd" * 16}, "verified": True}}
    p = client_report.write(data, tempfile.mkdtemp())
    html = open(p, encoding="utf-8").read()
    assert "&lt;script&gt;.jpg" in html and "<script>.jpg" not in html
    assert "Mme Dupont" in html and "Docs/b.pdf" in html and "Stéphane Quain" in html and "Mehdy Sghaiar" in html
    assert "Disque<br>fatigué" in html and "ab" * 32 in html and "@page" in html
    assert "Boussu" not in html
