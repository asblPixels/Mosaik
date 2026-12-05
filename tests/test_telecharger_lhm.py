import hashlib
import importlib.util
import os
import zipfile

import pytest

_spec = importlib.util.spec_from_file_location(
    "telecharger_lhm", os.path.join(os.path.dirname(__file__), "..", "scripts", "telecharger_lhm.py"))
tl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tl)

URL = "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v1/LibreHardwareMonitor.zip"


def test_choisir_asset():
    rel = {"assets": [{"name": "LibreHardwareMonitor.zip", "digest": "sha256:" + "AB" * 32, "browser_download_url": URL}]}
    assert tl.choisir_asset(rel) == (URL, "ab" * 32)


@pytest.mark.parametrize("asset", [
    {"name": "LibreHardwareMonitor.zip", "browser_download_url": URL},
    {"name": "LibreHardwareMonitor.zip", "digest": None, "browser_download_url": URL},
    {"name": "LibreHardwareMonitor.zip", "digest": "sha256:12", "browser_download_url": URL},
    {"name": "LibreHardwareMonitor.zip", "digest": "sha256:" + "a" * 64, "browser_download_url": "https://exemple.org/x.zip"},
    {"name": "autre.zip", "digest": "sha256:" + "a" * 64, "browser_download_url": URL},
])
def test_choisir_asset_refuse(asset):
    with pytest.raises(ValueError):
        tl.choisir_asset({"assets": [asset]})
    with pytest.raises(ValueError):
        tl.choisir_asset({})


def test_verifier(tmp_path):
    f = tmp_path / "a.bin"
    f.write_bytes(b"abc")
    tl.verifier(str(f), hashlib.sha256(b"abc").hexdigest())
    with pytest.raises(ValueError):
        tl.verifier(str(f), "0" * 64)


def _zip(tmp_path, noms):
    p = tmp_path / "x.zip"
    with zipfile.ZipFile(p, "w") as z:
        for n in noms:
            z.writestr(n, b"x")
    return str(p)


def test_extraire(tmp_path):
    z = _zip(tmp_path, ["LibreHardwareMonitorLib.dll", "HidSharp.dll", "OxyPlot.dll", "LibreHardwareMonitor.exe",
                        "LICENSE", "../evil.dll", "sous/System.Memory.dll"])
    pris = tl.extraire(z, str(tmp_path / "lhm"))
    assert pris == ["HidSharp.dll", "LICENSE", "LibreHardwareMonitorLib.dll", "System.Memory.dll", "evil.dll"]
    assert not (tmp_path / "evil.dll").exists()   # aucune écriture hors du dossier de sortie


def test_extraire_indispensable_manquant(tmp_path):
    with pytest.raises(ValueError):
        tl.extraire(_zip(tmp_path, ["LibreHardwareMonitorLib.dll"]), str(tmp_path / "o"))
