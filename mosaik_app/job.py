# -*- coding: utf-8 -*-
"""Tâche en cours (Job) : état, journal compact, mosaïque du disque. JOB est la tâche unique de l'application."""

import datetime
import threading
import time

from .config import MAP_CELLS, C_UNREAD, PRIORITY


class Job:
    @property
    def phase(self):
        return self._phase

    @phase.setter
    def phase(self, v):
        self._phase = v
        if v in ("termine", "erreur", "arrete"):
            self.ended = time.time()      # fin de la tâche : sert à la durée du rapport client
        elif v in ("attente", "clonage", "analyse"):
            self.ended = 0.0

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.running = False
        self.stop_flag = False
        self.speed, self._t = 1.0, 0.0  # vitesse de lecture (1 = pleine, bridée en cas de chauffe)
        self.paused = False       # pause (surchauffe, Mosaïk Pro) : la lecture attend
        self.phase = "attente"       # attente | clonage | analyse | termine | erreur | arrete
        self.message = ""
        self.source = ""
        self.size = 0
        self.pos = 0
        self.started = 0.0
        self.ended = 0.0          # fin de la tâche (0 tant qu'elle n'est pas terminée)
        self.cells = [C_UNREAD] * MAP_CELLS
        self.files = []
        self.counts = {}
        self.bad = 0
        self.out_dir = ""
        self.log = []
        self.hashdb = set()
        self.kind = "recup"       # recup | image | partitions
        self.map_size = 0         # taille de référence de la mosaïque (0 = taille de la source)
        self.step = ""            # sous-étape (lecture, empreinte, compression, vérification…)
        self.result = None        # résultat d'un outil (image, partitions…)
        self.dups = 0             # doublons écartés
        self.hashes = {}          # empreinte SHA-256 -> nom (déduplication)
        self.on_tick = None       # rappel de progression (version en ligne)
        self.on_file = None       # rappel à chaque fichier récupéré (version en ligne)
        self.cfg = {}             # réglages de l'analyse (enregistrés dans une session .mosaik)

    # ── mosaïque ──
    def mark(self, off, length, state):
        size = self.map_size or self.size
        if size <= 0 or length <= 0:
            return
        a = int(off * MAP_CELLS // size)
        b = int(max(off, off + length - 1) * MAP_CELLS // size)
        for i in range(max(0, a), min(MAP_CELLS - 1, b) + 1):
            if PRIORITY[state] >= PRIORITY[self.cells[i]]:
                self.cells[i] = state

    def say(self, msg, status=None, module="CARVE"):
        """Journal compact : [HH:MM:SS] [STATUT] [MODULE] message."""
        if status is None:
            low = msg.lower()
            status = ("ERR" if low.startswith("erreur") else "FIX" if low.startswith("recollé")
                      else "WARN" if ("arrêt" in low or "abîmée" in low) else "OK")
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        with self.lock:
            self.log.append("[%s] [%-4s] [%s] %s" % (stamp, status, module, msg))
            self.log = self.log[-200:]

    def should_stop(self):
        """Arrêt demandé ? Attend d'abord tant que la tâche est en pause (un arrêt l'emporte)."""
        while self.paused and not self.stop_flag:
            time.sleep(0.25)
        now = time.monotonic()
        if self.speed < 1 and self._t:     # bridage : repos proportionnel au travail fait depuis le dernier appel
            time.sleep(min(2.0, (now - self._t) * (1 / max(self.speed, 0.1) - 1)))
        self._t = time.monotonic()
        return self.stop_flag

    def status(self, since=0):
        with self.lock:
            el = time.time() - self.started if self.started else 0
            speed = self.pos / el if el > 1 else 0
            eta = (self.size - self.pos) / speed if speed > 0 else 0
            return {
                "phase": self.phase, "message": self.message, "running": self.running,
                "source": self.source, "size": self.size, "pos": self.pos,
                "speed": speed, "eta": eta, "elapsed": el, "map": "".join(self.cells),
                "files": self.files[since:], "total_files": len(self.files),
                "counts": self.counts, "bad": self.bad, "out": self.out_dir,
                "log": self.log[-12:], "kind": self.kind, "step": self.step, "result": self.result,
                "dups": self.dups, "paused": self.paused, "vitesse": self.speed,
            }


JOB = Job()
