# -*- coding: utf-8 -*-
"""Clonage tolérant aux erreurs : GNU ddrescue s'il est installé, sinon moteur intégré (turbo.imager)."""

import shutil
import signal
import subprocess
import time

from .config import SECTOR, WINDOWS, WEB, C_DATA, C_BAD, human
from .source import Source


def _read_ddrescue_map(path):
    """Segments (début, taille, statut) d'un mapfile ddrescue ; [] s'il n'existe pas encore."""
    segs, first = [], True
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for ln in f:
                ln = ln.strip()
                if not ln or ln.startswith("#"):
                    continue
                parts = ln.split()
                if first:                # ligne « position courante, état, passe »
                    first = False
                    continue
                if len(parts) >= 3:
                    segs.append((int(parts[0], 0), int(parts[1], 0), parts[2]))
    except (OSError, ValueError):
        return []
    return segs


def clone_with_ddrescue(src_path, img_path, job):
    """Clonage avec GNU ddrescue (outil de référence) : passe rapide sans grattage, puis
    3 nouvelles tentatives sur les zones abîmées. Le .map permet la reprise après coupure ;
    la mosaïque suit le .map en direct."""
    src = Source(src_path)
    job.size = src.size
    src.close()
    mapfile = img_path + ".map"
    direct = ["-d"] if src_path.startswith("/dev/") else []
    job.say("Clonage avec GNU ddrescue : %s (%s) → %s" % (src_path, human(job.size), img_path), "INFO", "CLONE")
    passes = [["-n"] + direct, ["-r3"] + direct]
    for extra in passes:
        cmd = ["ddrescue", "-f", "--mapfile-interval=1"] + extra + [src_path, img_path, mapfile]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        while proc.poll() is None:
            if job.stop_flag:
                proc.send_signal(signal.SIGINT)      # ddrescue enregistre le .map avant de quitter
            _ddrescue_progress(mapfile, job)
            time.sleep(1)
        _ddrescue_progress(mapfile, job)
        if proc.returncode not in (0,) and not job.stop_flag:
            err = proc.stderr.read().decode("utf-8", "replace").strip()[-300:]
            raise RuntimeError("ddrescue a échoué (code %s) : %s" % (proc.returncode, err))
        if job.stop_flag:
            break
    bad = [(a, n) for a, n, st in _read_ddrescue_map(mapfile) if st == "-"]
    job.bad = sum(n for _a, n in bad) // SECTOR
    if bad:
        job.say("%d zone(s) illisible(s) après 3 essais (%s) — .map conservé pour reprendre : %s"
                % (len(bad), human(sum(n for _a, n in bad)), mapfile), "WARN", "CLONE")
    return bad


def _ddrescue_progress(mapfile, job):
    done = 0
    for a, n, st in _read_ddrescue_map(mapfile):
        if st == "+":
            done += n
            job.mark(a, n, C_DATA)
        elif st == "-":
            job.mark(a, n, C_BAD)
    job.pos = done


def clone_image(src_path, img_path, job, compress=False, verify=False, builtin=False, retries=2, scrape_budget=600.0,
                chunk=1024 * 1024, reverse=False):
    """Copie le disque vers une image en sautant les zones abîmées (méthode ddrescue).

    GNU ddrescue est utilisé s'il est installé (Linux) ; sinon, moteur intégré équivalent
    (turbo.imager : zones saines d'abord, découpage, grattage, carte .map pour reprendre)."""
    custom = (retries, scrape_budget, chunk, reverse) != (2, 600.0, 1024 * 1024, False)       # réglages matériels choisis : moteur intégré
    if not WEB and not WINDOWS and shutil.which("ddrescue") and not compress and not builtin and not custom:
        return clone_with_ddrescue(src_path, img_path, job)
    from turbo.imager import Imager
    states = {"+": C_DATA, "-": C_BAD}

    def on_map(pos, ln, st):
        if st in states:
            job.mark(pos, ln, states[st])

    def on_phase(name, done, total):
        if name != job.step:
            job.step = name
            job.started = time.time()
        job.size, job.pos = total, done

    class _Log:
        def log(self, status, module, msg, **kw):
            extra = " ".join("%s=%s" % kv for kv in kw.items())
            job.say(msg + (" | " + extra if extra else ""), status, module)
    im = Imager(src_path, img_path, compress=compress, verify=verify, logger=_Log(),
                stop=job.should_stop, on_map=on_map, on_phase=on_phase,
                retries=retries, scrape_budget=scrape_budget, chunk=chunk, reverse=reverse)
    _s = Source(src_path)
    job.map_size = _s.size
    _s.close()
    job.say("Image de %s (%s) vers %s" % (src_path, human(job.map_size), im.dest), "INFO", "CLONE")
    res = im.run()
    job.result = res
    job.bad = res["bad_bytes"] // SECTOR
    return [tuple(z) for z in res["bad_zones"]]
