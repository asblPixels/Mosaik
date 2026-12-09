"""Ne jamais créer un dossier de destination sur le support source."""
import os
import stat
from types import SimpleNamespace

import pytest

from mosaik_app import disques
from mosaik_app.api import image, recuperation


@pytest.mark.parametrize(("api", "start", "key"), [
    (image, image.start_image, "dest"),
    (recuperation, recuperation.start_job, "out"),
])
def test_same_disk_rejected_before_mkdir(tmp_path, monkeypatch, api, start, key):
    source = tmp_path / "source.img"
    source.write_bytes(b"source")
    destination = tmp_path / "ne-pas-creer" / "imbrique"
    monkeypatch.setattr(api, "same_physical_device", lambda src, out: True)
    code, _ = start({"source": str(source), key: str(destination)})
    assert code == 400
    assert not destination.parent.exists()


def test_same_disk_uses_existing_ancestor(tmp_path, monkeypatch):
    destination = tmp_path / "absent" / "imbrique"
    source = str(tmp_path / "faux-peripherique")
    real_stat = os.stat

    def fake_stat(path, *args, **kwargs):
        if path == source:
            return SimpleNamespace(st_mode=stat.S_IFBLK, st_rdev=real_stat(tmp_path).st_dev)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(disques.os, "major", lambda value: value, raising=False)
    monkeypatch.setattr(disques.os, "minor", lambda value: 0, raising=False)
    monkeypatch.setattr(disques, "WINDOWS", False)
    monkeypatch.setattr(disques.os, "stat", fake_stat)
    monkeypatch.setattr(disques, "_sys_disks", lambda device: {device})
    assert disques.same_physical_device(source, str(destination))
    assert not destination.parent.exists()


def test_unusable_output_releases_recovery_job(tmp_path):
    from mosaik_app.job import Job
    from mosaik_app.recuperation import run_scan

    destination = tmp_path / "not-a-directory"
    destination.write_bytes(b"keep")
    job = Job()
    job.running = True
    run_scan({"source": "unused.img", "out": str(destination)}, job)
    assert job.phase == "erreur"
    assert not job.running
    assert destination.read_bytes() == b"keep"
