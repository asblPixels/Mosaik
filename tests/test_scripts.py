"""Exécute les scripts de test historiques (un sous-processus chacun)."""
import os
import subprocess
import sys

import pytest

from conftest import HERE, SCRIPTS


@pytest.mark.parametrize("script", SCRIPTS)
def test_script(script):
    r = subprocess.run([sys.executable, os.path.join(HERE, script)], capture_output=True, text=True,
                       timeout=900, cwd=os.path.dirname(HERE))
    assert r.returncode == 0, (r.stdout[-3000:], r.stderr[-3000:])
