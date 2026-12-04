"""Outils communs aux tests de robustesse (supports abîmés) : lecteurs simulés, délai.

Ce module n'est pas un fichier de test (pas de préfixe test_) : il est importé par les
fichiers tests/test_robustesse_*.py.
"""
import os
import random
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from turbo.dense_logger import DenseLogger  # noqa: E402

MB = 1024 * 1024


class HugeRead(AssertionError):
    """Lecture démesurée demandée au support (consommation mémoire explosive)."""


class MemReader:
    """Support en mémoire, lecture seule, avec :
      - bad : zones [(début, longueur)] qui lèvent OSError (secteurs illisibles simulés) ;
      - size : taille annoncée (peut dépasser les données : le reste se lit comme des zéros) ;
      - max_read : plafond d'une lecture (au-delà : HugeRead, le test échoue).
    Compte les octets demandés (self.asked) pour vérifier qu'aucun module ne lit tout un disque."""

    def __init__(self, data, bad=(), size=None, max_read=64 * MB):
        self.data = bytes(data)
        self.size = len(self.data) if size is None else size
        self.bad = list(bad)
        self.max_read = max_read
        self.asked = 0
        self.errors = 0

    def read(self, off, n):
        if n > self.max_read:
            raise HugeRead("lecture de %d octets à l'octet %d" % (n, off))
        if off < 0 or n <= 0 or off >= self.size:
            return b""
        n = min(n, self.size - off)
        self.asked += n
        for a, ln in self.bad:
            if off < a + ln and a < off + n:
                self.errors += 1
                raise OSError(5, "Erreur d'entrée/sortie simulée à l'octet %d" % a)
        b = self.data[off:off + n]
        return b + bytes(n - len(b)) if len(b) < n else b


def within(seconds, fn, *args, **kw):
    """Exécute fn dans un fil séparé et échoue si elle ne rend pas la main à temps (boucle infinie).
    Fonctionne sous Linux comme sous Windows (pas de signal)."""
    box = {}

    def run():
        try:
            box["ok"] = fn(*args, **kw)
        except BaseException as e:          # noqa: BLE001 — remonté tel quel au test
            box["err"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise AssertionError("délai dépassé (%ss) : boucle infinie ou traitement démesuré dans %s"
                             % (seconds, getattr(fn, "__name__", fn)))
    if "err" in box:
        raise box["err"]
    return box.get("ok")


def logger():
    """Journal Mosaïk en mémoire (DenseLogger sans fichier)."""
    return DenseLogger("TEST", keep=5000)


def warns(log, module=None):
    return [l for l in log.lines if "[WARN]" in l and (module is None or "[%s]" % module in l)]


def rand_bytes(n, seed):
    r = random.Random(seed)
    return bytes(r.randrange(256) for _ in range(n))


def files_under(root):
    out = {}
    for d, _s, fs in os.walk(root):
        for f in fs:
            p = os.path.join(d, f)
            out[os.path.relpath(p, root).replace(os.sep, "/")] = os.path.getsize(p)
    return out
