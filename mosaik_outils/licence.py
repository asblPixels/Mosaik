"""Stockage des réglages et registres des outils avancés (certificats, atelier, cartes de clonage).
Mosaïk 6 : plus de licence, tout est gratuit ; ce module ne garde que le stockage."""
import json
import os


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


def _write(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except Exception:
        pass


def config():
    return {}


def status():
    """Compatibilité : plus de licence, tout est disponible."""
    return {"tier": "pro", "state": "pro"}
