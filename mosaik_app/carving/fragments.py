# -*- coding: utf-8 -*-
"""Fichiers vus comme des fragments physiques et recherche de recollage (gap carving)."""

import time


class Layout:
    """Fichier vu comme une suite de fragments physiques (le dernier est ouvert)."""

    def __init__(self, src, start, limit):
        self.src = src
        self.frags = [[start, None]]
        self.limit = limit          # taille logique maximale

    def copy(self):
        lay = Layout(self.src, 0, self.limit)
        lay.frags = [f[:] for f in self.frags]
        return lay

    def _locate(self, lo):
        base = 0
        for i, (ps, ln) in enumerate(self.frags):
            if ln is None or lo < base + ln:
                return i, ps + (lo - base), base
            base += ln
        return None, None, None

    def phys(self, lo):
        return self._locate(lo)[1]

    def read(self, lo, n):
        out = []
        while n > 0:
            i, p, base = self._locate(lo)
            if i is None:
                break
            ln = self.frags[i][1]
            take = n if ln is None else min(n, base + ln - lo)
            b = self.src.read(p, take)
            if not b:
                break
            out.append(b)
            lo += len(b)
            n -= len(b)
            if len(b) < take:
                break
        return b"".join(out)

    def split(self, cut_phys, resume_phys):
        """Ferme le dernier fragment en cut_phys et reprend en resume_phys."""
        last = self.frags[-1]
        last[1] = cut_phys - last[0]
        self.frags.append([resume_phys, None])

    def finish(self, logical_size):
        base = sum(f[1] for f in self.frags[:-1])
        self.frags[-1][1] = max(0, logical_size - base)
        return [(a, b) for a, b in self.frags if b > 0]

    def open_start(self):
        return self.frags[-1][0]

    def logical_of_phys_in_last(self, p):
        base = sum(f[1] for f in self.frags[:-1])
        return base + (p - self.frags[-1][0])


class Carved:
    def __init__(self, ext, frags, status, note=""):
        self.ext = ext
        self.frags = frags          # [(offset, longueur), ...]
        self.status = status        # "complet" | "reconstruit" | "partiel"
        self.note = note
        self.tail = b""            # octets ajoutés en fin (ex. FFD9 pour un JPEG partiel)
        self.patches = []          # [(position dans le fichier, octets)] écrits par-dessus (pages SQLite vides…)

    @property
    def size(self):
        return sum(l for _, l in self.frags) + len(self.tail)


def fin_estimee(src, debut, limit=64 * 1024 * 1024):
    """Fin probable d'un fichier abîmé dont la taille est inconnue : premier secteur vide ou début
    d'un autre fichier connu après debut (au plus limit octets). Sert à garder un fichier « partiel »
    plutôt qu'à l'écarter."""
    from .octets import looks_like_header
    q = debut
    while q < debut + limit:
        blk = src.read(q, 512)
        if not blk.strip(b"\0") or (q > debut and looks_like_header(blk)):
            break
        q += len(blk)
        if len(blk) < 512:
            break
    return q


class GapSearch:
    """Quand un fichier « casse » (CRC faux, structure invalide), on suppose
    qu'il continue plus loin sur le disque, à une frontière de cluster.
    On essaie chaque point de coupure possible et chaque saut possible ;
    une vérification forte (CRC, décompression, structure) valide le recollage."""

    def __init__(self, cluster=4096, max_gap_clusters=1024, max_frags=8, budget=2.0):
        self.cs = cluster
        self.max_gap = max_gap_clusters
        self.max_frags = max_frags
        self.budget = budget        # secondes maximum par recherche

    def boundaries(self, lay, p_from, p_to):
        start = lay.open_start()
        c = ((max(p_from, start + 1) + self.cs - 1) // self.cs) * self.cs
        out = []
        while c <= p_to and len(out) < 64:
            if c > start:
                out.append(c)
            c += self.cs
        return out

    def search(self, lay, p_from, p_to, check, stop=None):
        """check(layout_essai) -> bool. Renvoie la layout recollée ou None."""
        if len(lay.frags) >= self.max_frags:
            return None
        deadline = time.monotonic() + self.budget
        for c in reversed(self.boundaries(lay, p_from, p_to)):
            for g in range(1, self.max_gap + 1):
                if (stop and stop()) or (g & 31 == 0 and time.monotonic() > deadline):
                    return None
                resume = c + g * self.cs
                if resume >= lay.src.size:
                    break
                trial = lay.copy()
                trial.split(c, resume)
                try:
                    if check(trial):
                        return trial
                except Exception:
                    pass
        return None


# ═════════════════════════════════════════════════════════════════════════════
#  Carveurs (un par format)
