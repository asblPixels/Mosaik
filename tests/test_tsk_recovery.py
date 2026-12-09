"""Extraction facultative par The Sleuth Kit, sans dépendance système dans ces tests."""
import subprocess
import pytest

from mosaik_app import sleuthkit
from mosaik_app.job import Job


def test_tsk_existing_and_partial_files(tmp_path, monkeypatch):
    monkeypatch.setattr(sleuthkit, "tsk_partitions", lambda src: ([], 512, ""))
    monkeypatch.setattr(sleuthkit, "tsk_fstype", lambda src, offset: ("NTFS", ""))
    listing = "\n".join([
        "0|/existant.inconnu|41|r/rrwxrwxrwx|0|0|3|0|0|0|0",
        "0|/vide (deleted)|42|r/rrwxrwxrwx|0|0|0|0|0|0|0",
        "0|/incertain.inconnu (deleted)|43|r/rrwxrwxrwx|0|0|3|0|0|0|0",
    ])
    monkeypatch.setattr(sleuthkit, "_run", lambda *args: (0, listing, ""))

    def extract(cmd, stdout, **kwargs):
        inode = cmd[-1]
        assert ("-r" in cmd) == (inode != "41")
        if inode != "42":
            stdout.write(b"abc")
        return subprocess.CompletedProcess(cmd, int(inode == "43"))

    monkeypatch.setattr(sleuthkit.subprocess, "run", extract)
    for include_live, expected in [
        (False, {"vide": "complet", "incertain.inconnu": "partiel"}),
        (True, {"existant.inconnu": "intact", "vide": "complet", "incertain.inconnu": "partiel"}),
    ]:
        out = tmp_path / str(include_live)
        out.mkdir()
        job = Job()
        assert sleuthkit.tsk_recover("source.img", out, job, set(), include_live=include_live) == len(expected)
        assert {file["name"]: file["status"] for file in job.files} == expected


def test_tsk_ext_deleted_zero_size_does_not_confirm_recovery(tmp_path, monkeypatch):
    monkeypatch.setattr(sleuthkit, "tsk_partitions", lambda src: ([], 512, ""))
    monkeypatch.setattr(sleuthkit, "tsk_fstype", lambda src, offset: ("Ext4", ""))
    monkeypatch.setattr(sleuthkit, "_run", lambda *args: (
        0, "0|/ancien (deleted)|42|r/rrwxrwxrwx|0|0|0|0|0|0|0", ""
    ))
    monkeypatch.setattr(sleuthkit.subprocess, "run", lambda *a, **k: pytest.fail("taille supprimée"))
    assert sleuthkit.tsk_recover("source.img", tmp_path, Job(), set()) == 0
