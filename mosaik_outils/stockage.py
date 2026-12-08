"""Stockage des réglages et registres des outils avancés (certificats, atelier, cartes de clonage).
Mosaïk 6 : plus de licence, tout est gratuit ; ce module ne garde que le stockage."""
import json
import os
import tempfile
from contextlib import contextmanager


def _data_dir():
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "mosaik-pro")       # nom gardé : les certificats déjà émis restent trouvés


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


@contextmanager
def ecriture_atomique(path, mode="wb", **options):
    dossier = os.path.dirname(os.path.abspath(path))
    with tempfile.NamedTemporaryFile(mode=mode, dir=dossier, delete=False, **options) as fichier:
        tmp = fichier.name
        try:
            yield fichier
            fichier.close()
            os.replace(tmp, path)
        finally:
            fichier.close()
            if os.path.exists(tmp):
                os.unlink(tmp)


def _write(path, data):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with ecriture_atomique(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


def config():
    return {}

