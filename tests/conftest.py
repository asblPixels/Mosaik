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
