"""Configuration pytest.

Les anciens tests (test_recuperation.py, test_turbo_*.py) sont des scripts autonomes, lancés tels
quels par la CI : pytest ne les importe pas, test_scripts.py les exécute dans un sous-processus.
"""
import glob
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

SCRIPTS = sorted([os.path.basename(p) for p in glob.glob(os.path.join(HERE, "test_turbo_*.py"))]
                 + ["test_recuperation.py"])
collect_ignore = list(SCRIPTS)

# Un seul dossier temporaire pour toute la session (scripts lancés en sous-processus compris),
# supprimé à la fin : les tests ne laissent plus des centaines de dossiers dans /tmp.
import shutil  # noqa: E402
import tempfile  # noqa: E402

_TMP = tempfile.mkdtemp(prefix="mosaik-tests-")
for _v in ("TMPDIR", "TEMP", "TMP"):
    os.environ[_v] = _TMP
tempfile.tempdir = _TMP


def pytest_unconfigure(config):
    shutil.rmtree(_TMP, ignore_errors=True)
