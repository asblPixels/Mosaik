# -*- coding: utf-8 -*-
"""Carillon de fêtes joué par Windows lui-même (winsound) : WebView2 bloque souvent le son du navigateur."""
import importlib.util
import io
import math
import random
import struct
import threading
import wave

from .routes import route

TAUX = 44100


def carillon_wav():
    """Mêmes clochettes que l'intro (fondamentale + 2 partiels), rendues en WAV mono 16 bits."""
    n = int(TAUX * 4.2)
    buf = [0.0] * n
    notes = [(784, 0, 1.1), (988, .18, 1.1), (1175, .36, 1.1), (1568, .54, 1.1), (1319, .9, 1.1), (1568, 1.08, 1.1), (2093, 1.5, 2.4)]
    alea = random.Random(7)
    notes += [(2600 + alea.random() * 1800, 1.7 + i * .07, .35) for i in range(10)]
    for f, at, dur in notes:
        for i, (m, amp) in enumerate(((1, .6), (2.76, .22), (5.4, .08))):
            d = dur / (i + 1)
            w = 2 * math.pi * f * m / TAUX
            k = 6.9 / (d * TAUX)                       # amplitude divisée par ~1000 en fin de note
            s0 = int(at * TAUX)
            for j in range(min(int(d * TAUX), n - s0)):
                buf[s0 + j] += amp * math.exp(-k * j) * math.sin(w * j) * min(1.0, j / 441)
    crete = max(abs(x) for x in buf) or 1
    pcm = b"".join(struct.pack("<h", int(x / crete * 0.5 * 32767)) for x in buf)
    sortie = io.BytesIO()
    with wave.open(sortie, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(TAUX)
        w.writeframes(pcm)
    return sortie.getvalue()


def _jouer():
    try:
        import winsound
        winsound.PlaySound(carillon_wav(), winsound.SND_MEMORY)
    except Exception:
        pass


@route("POST", "/api/son/carillon")
def _carillon(cfg=None):
    if importlib.util.find_spec("winsound") is None:
        return 200, {"natif": False}
    threading.Thread(target=_jouer, daemon=True).start()
    return 200, {"natif": True}
