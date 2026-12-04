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


def _milliers(n):
    return "{:,}".format(n).replace(",", " ")


class Issues:
    """Anomalies non bloquantes (structure abîmée, secteur illisible…), agrégées par type.

    Un module qui rencontre une structure abîmée et continue appelle add() ; à la fin, emit()
    écrit UNE ligne WARN par type, sans inonder le journal :
      « 1 532 entrées MFT illisibles (premières : #12, #57, #90…) | raison="fixup invalide" ».
    """

    def __init__(self, module, keep=5, reasons=3):
        self.module = module
        self.keep, self.max_reasons = keep, reasons
        self._kinds = collections.OrderedDict()   # clé -> [singulier, pluriel, nombre, positions, raisons]
        self._lock = threading.Lock()

    def add(self, key, singular, plural=None, where=None, reason=""):
        with self._lock:
            k = self._kinds.get(key)
            if k is None:
                k = self._kinds[key] = [singular, plural or singular, 0, [], []]
            k[2] += 1
            if where is not None and len(k[3]) < self.keep:
                k[3].append(str(where))
            if reason and reason not in k[4] and len(k[4]) < self.max_reasons:
                k[4].append(str(reason))

    def count(self, key=None):
        with self._lock:
            if key is not None:
                return self._kinds[key][2] if key in self._kinds else 0
            return sum(k[2] for k in self._kinds.values())

    def __len__(self):
        return self.count()

    def __contains__(self, key):
        return key in self._kinds

    def lines(self):
        """[(message, {métriques})] : une entrée par type d'anomalie."""
        out = []
        with self._lock:
            for singular, plural, n, where, reasons in self._kinds.values():
                msg = "%s %s" % (_milliers(n), singular if n == 1 else plural)
                if where:
                    lbl = "position" if n == 1 else "premières"
                    msg += " (%s : %s%s)" % (lbl, ", ".join(where), "…" if n > len(where) else "")
                m = {"raison": " ; ".join(reasons)} if reasons else {}
                out.append((msg, m))
        return out

    def emit(self, logger=None, log=None, prefix=""):
        """Journalise les anomalies. logger : objet .log(statut, module, message, **m) (DenseLogger…) ;
        log : simple fonction log(texte) (repli, la ligne porte alors le mot « Avertissement »)."""
        n = 0
        for msg, m in self.lines():
            msg = prefix + msg
            if logger is not None:
                logger.log("WARN", self.module, msg, **m)
            elif log is not None:
                log("Avertissement : " + msg + (" — raison : %s" % m["raison"] if m else ""))
            n += 1
        return n


def stderr_logger(module="CORE"):
    return DenseLogger(module, sink=lambda l: print(l, file=sys.stderr))
