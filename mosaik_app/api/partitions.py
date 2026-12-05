# -*- coding: utf-8 -*-
"""Contrôleur « Partitions » : analyse, recherche de partitions perdues, réparation
(uniquement sur une copie, une image ou en export de fichiers — jamais sur un disque)."""

import datetime
import os
import shutil
import threading
import time

from .. import etat
from ..config import C_DOC, C_EMPTY, human
from ..job import JOB
from ..plateforme import chown_tree
from ..source import Source
from .commun import _busy, _check_readable
from .routes import route


def _part_reader(src):
    """Lecteur pour les partitions : lectures directes et alignées (pas de cache de 1 Mio,
    sinon la recherche « rapide » relirait tout le disque) ; Source pour les .img.gz."""
    from turbo import partitions
    if src.lower().endswith(".gz") and os.path.exists(src + ".idx"):
        return Source(src)
    return partitions.FileReader(src)



@route("POST", "/api/partitions/", prefix=True, outil="partitions")
def partitions_api(path, body):
    from turbo import partitions
    src = (body.get("source") or "").strip()
    err = _check_readable(src)
    if err:
        return 400, {"erreur": err}
    if path == "/api/partitions/analyze":
        s = _part_reader(src)
        try:
            res = partitions.analyze(s)
        finally:
            s.close()
        etat.LAST["partitions"] = res
        etat.noter_avant("partitions", res, src)
        return 200, res
    if path == "/api/partitions/scan":
        b = _busy()
        if b:
            return b
        JOB.reset()
        JOB.running, JOB.kind, JOB.source, JOB.phase, JOB.started = True, "partitions", src, "analyse", time.time()

        def go():
            s = _part_reader(src)
            try:
                JOB.size = s.size
                an = partitions.analyze(s)
                JOB.say("Table actuelle : %s, %d partition(s), %d anomalie(s)" % (
                    an["scheme"], len(an["partitions"]), len(an["problems"])), "INFO", "PART")

                def prog(done, total):
                    JOB.pos = done
                    JOB.mark(0, done, C_EMPTY)
                cands = partitions.scan(s, deep=bool(body.get("deep")), stop=JOB.should_stop, progress=prog)
                for c in cands:
                    JOB.mark(c["start"], c["size"], C_DOC)
                    JOB.say("Trouvé : %s %s à %s (%s) — %s" % (c["fs"], c["label"], human(c["start"]),
                                                                human(c["size"]), c["found_by"]), "OK", "PART")
                JOB.result = {"analysis": an, "candidates": cands}
                etat.LAST["partitions"] = an
                etat.noter_avant("partitions", an, src)
                JOB.phase = "arrete" if JOB.stop_flag else "termine"
                JOB.pos = JOB.size
            except Exception as e:
                JOB.phase, JOB.message = "erreur", str(e)
                JOB.say("Erreur : %s" % e, "ERR", "PART")
            finally:
                s.close()
                JOB.running = False
        threading.Thread(target=go, daemon=True).start()
        return 200, {"ok": True}
    if path == "/api/partitions/repair":
        mode = body.get("mode") or ""
        target = body.get("target") or "export"
        s = _part_reader(src)
        try:
            an = partitions.analyze(s)
            chosen = [c for c in (body.get("chosen") or []) if isinstance(c, dict)]
            for c in chosen:
                c["start"], c["size"] = int(c["start"]), int(c["size"])
            plan = partitions.plan_repair(s, an, mode, chosen)
        except (ValueError, KeyError, TypeError) as e:
            return 400, {"erreur": str(e)}
        finally:
            s.close()
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            if target == "copy":
                if partitions.is_device(src):
                    return 400, {"erreur": "La source est un disque : créez d'abord une image (outil « Image disque ») "
                                           "ou exportez la table en fichiers."}
                root, ext = os.path.splitext(src)
                copy = "%s-reparee-%s%s" % (root, stamp, ext or ".img")
                shutil.copyfile(src, copy)
                done = partitions.write_tables(plan["writes"], image_path=copy)
                msg = "Copie réparée : %s (l'image d'origine n'a pas été modifiée)." % copy
            elif target == "image":
                img = os.path.expanduser((body.get("image") or "").strip())
                if not img or not os.path.isfile(img):
                    return 400, {"erreur": "Indiquez le fichier image (clone) à réparer."}
                if os.path.realpath(img) == os.path.realpath(src):
                    return 400, {"erreur": "Mosaïk ne modifie pas la source analysée : choisissez « Réparer une copie »."}
                done = partitions.write_tables(plan["writes"], image_path=img)
                msg = "Table écrite dans l'image %s." % img
            else:
                d = os.path.join(etat.DEFAULT_OUT, "Partitions-%s" % stamp)
                done = partitions.write_tables(plan["writes"], export_dir=d, source_label=src)
                chown_tree(d, etat.OWNER)
                msg = "Table exportée dans %s (avec mode d'emploi). Rien n'a été écrit sur le disque." % d
        except (OSError, ValueError, PermissionError) as e:
            return 400, {"erreur": str(e)}
        return 200, {"ok": True, "summary": plan["summary"], "message": msg, "files": done}
    return 404, {"erreur": "inconnu"}
