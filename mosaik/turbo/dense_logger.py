"""Journal compact : 1 ligne = 1 événement complet et actionnable.

Format : ``[HH:MM:SS] [STATUT] [MODULE] message | clé=valeur …``
Statuts : OK, FIX, DUP, WARN, ERR (et INFO pour les jalons du pipeline).
"""
import collections
import datetime
import threading

STATUSES = ("OK", "FIX", "DUP", "WARN", "ERR", "INFO")
_SECRET_KEYS = ("key", "password", "passphrase", "secret", "token", "cle", "mdp")


def _clean(text):
    return " ".join(str(text).split())        # jamais de retour à la ligne


def _fmt_metric(k, v):
    if any(s in k.lower() for s in _SECRET_KEYS):
        v = "***"
    elif isinstance(v, float):
        v = "%.2f" % v
    return "%s=%s" % (k, _clean(v))


class DenseLogger:
    def __init__(self, path=None, stream=None, keep=1000, clock=None):
        self.path = path
        self.stream = stream
        self.clock = clock or datetime.datetime.now
        self.lines = collections.deque(maxlen=keep)
        self.counters = collections.Counter()
        self.modules = collections.Counter()
        self._lock = threading.Lock()
        self._fh = open(path, "a", encoding="utf-8") if path else None

    def log(self, status, module, message, **metrics):
        status = status.upper()
        if status not in STATUSES:
            raise ValueError("statut inconnu : %s" % status)
        line = "[%s] [%s] [%s] %s" % (self.clock().strftime("%H:%M:%S"), status,
                                      _clean(module), _clean(message))
        if metrics:
            line += " | " + " ".join(_fmt_metric(k, v) for k, v in metrics.items())
        with self._lock:
            self.lines.append(line)
            self.counters[status] += 1
            self.modules[module] += 1
            if self._fh:
                self._fh.write(line + "\n")
                self._fh.flush()
            if self.stream:
                self.stream.write(line + "\n")
                self.stream.flush()
        return line

    def ok(self, module, message, **m):
        return self.log("OK", module, message, **m)

    def fix(self, module, message, **m):
        return self.log("FIX", module, message, **m)

    def dup(self, module, message, **m):
        return self.log("DUP", module, message, **m)

    def warn(self, module, message, **m):
        return self.log("WARN", module, message, **m)

    def err(self, module, message, **m):
        return self.log("ERR", module, message, **m)

    def info(self, module, message, **m):
        return self.log("INFO", module, message, **m)

    def tail(self, n=50):
        with self._lock:
            return list(self.lines)[-n:]

    def summary(self):
        return {s: self.counters.get(s, 0) for s in STATUSES}

    def close(self):
        if self._fh:
            self._fh.close()
            self._fh = None
