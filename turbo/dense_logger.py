"""Journal compact : 1 ligne = 1 événement complet et actionnable.

Format : [HH:MM:SS] [STATUT] [MODULE] message | clé=valeur clé=valeur
Statuts : OK, FIX, DUP, WARN, ERR (plus INFO pour les étapes).
"""
import collections
import sys
import threading
import time

STATUSES = ("OK", "FIX", "DUP", "WARN", "ERR", "INFO")


def _fmt_value(v):
    if isinstance(v, float):
        return "%.2f" % v
    s = str(v)
    return '"%s"' % s if (" " in s or "|" in s) else s


class DenseLogger:
    """Journal thread-safe avec compteurs globaux et mémoire des dernières lignes.

    sink : fonction appelée avec chaque ligne (ex. print) ; file : chemin d'un fichier journal.
    """

    def __init__(self, module="CORE", sink=None, file=None, keep=500):
        self.module = module
        self.sink = sink
        self._file = open(file, "a", encoding="utf-8") if file else None
        self.lines = collections.deque(maxlen=keep)
        self.counters = collections.Counter()
        self.started = time.time()
        self._lock = threading.Lock()

    def log(self, status, module, message, **metrics):
        status = status.upper()
        if status not in STATUSES:
            status = "INFO"
        line = "[%s] [%-4s] [%s] %s" % (time.strftime("%H:%M:%S"), status, (module or self.module).upper(), message)
        if metrics:
            line += " | " + " ".join("%s=%s" % (k, _fmt_value(v)) for k, v in metrics.items())
        with self._lock:
            self.counters[status] += 1
            self.lines.append(line)
            if self._file:
                self._file.write(line + "\n")
                self._file.flush()
        if self.sink:
            try:
                self.sink(line)
            except Exception:
                pass
        return line

    def ok(self, module, message, **m): return self.log("OK", module, message, **m)
    def fix(self, module, message, **m): return self.log("FIX", module, message, **m)
    def dup(self, module, message, **m): return self.log("DUP", module, message, **m)
    def warn(self, module, message, **m): return self.log("WARN", module, message, **m)
    def err(self, module, message, **m): return self.log("ERR", module, message, **m)
    def info(self, module, message, **m): return self.log("INFO", module, message, **m)

    def tail(self, n=50):
        with self._lock:
            return list(self.lines)[-n:]

    def summary(self):
        with self._lock:
            c = dict(self.counters)
        return {"counters": {s: c.get(s, 0) for s in STATUSES}, "elapsed": round(time.time() - self.started, 2)}

    def close(self):
        if self._file:
            self._file.close()
            self._file = None


def stderr_logger(module="CORE"):
    return DenseLogger(module, sink=lambda l: print(l, file=sys.stderr))
