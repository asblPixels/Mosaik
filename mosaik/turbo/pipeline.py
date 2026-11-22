"""Orchestrateur : Source → Tri & Indexation → Recherche & Rapport.

Utilisé à l'identique par la ligne de commande (``cli.py``) et par l'interface
locale (``server_api.py``). La source n'est jamais modifiée : montage RO,
déverrouillage RO, réparations uniquement sur une copie.
"""
import os
import shutil
import threading
import time

from . import adaptive, crypto_lock, fs_universal, repair_runner, reporter
from .classifier import Classifier
from .dense_logger import DenseLogger
from .index_locator import INDEX_NAME, Index
from .mounter import Mounter, source_kind
from .sector_reader import SectorReader, parse_offset
from .syscmd import Runner

WORK_DIR = "_Travail"
REPORT_DIR = "_Rapport"
DEFAULTS = {
    "move": False, "workers": None, "key": None, "net_user": None, "net_password": None,
    "dedup": True, "check": False, "repair": False, "fs": None, "exclude": (),
    # Mode Bit-à-Bit (expert)
    "sector_mode": False, "sector_size": 512, "offset_start": 0, "offset_end": None,
    "retries": 2, "map_path": None, "retry_bad": False, "carve": True, "block_sectors": 128,
}


class Pipeline:
    def __init__(self, cfg, carver=None, runner=None, on_finish=None, stream=None):
        self.cfg = dict(DEFAULTS, **{k: v for k, v in cfg.items() if v is not None})
        self.source = self.cfg["source"]
        self.dest = os.path.abspath(os.path.expanduser(self.cfg["dest"]))
        self.carver = carver
        self.runner = runner or Runner()
        self.on_finish = on_finish
        self.stop_flag = False
        self.phase, self.step, self.message = "attente", 0, ""
        self.done = self.total = 0
        self.started = self.finished = 0.0
        self.report_paths = {}
        self.result = {}
        self.locked, self.repairs, self.ignored = [], [], []
        self.sector_info = None
        self.method = []
        self.recommendation = None
        os.makedirs(os.path.join(self.dest, REPORT_DIR), exist_ok=True)
        self.log = DenseLogger(os.path.join(self.dest, REPORT_DIR, "mosaik.log"), stream=stream)
        self._thread = None

    # ── contrôle ──
    def stop(self):
        self.stop_flag = True

    def _stopped(self):
        return self.stop_flag

    def _progress(self, done, total):
        self.done, self.total = done, total

    def start_background(self):
        self._thread = threading.Thread(target=self.run, daemon=True)
        self._thread.start()
        return self._thread

    @property
    def running(self):
        return self.phase in ("source", "tri", "rapport")

    def status(self):
        el = (self.finished or time.time()) - self.started if self.started else 0
        return {"phase": self.phase, "step": self.step, "message": self.message, "running": self.running,
                "done": self.done, "total": self.total, "elapsed": el,
                "source": self.source, "dest": self.dest, "counters": self.log.summary(),
                "log": self.log.tail(40), "report": self.report_paths, "result": self.result,
                "locked": self.locked, "recommendation": self.recommendation,
                "index": os.path.join(self.dest, INDEX_NAME)}

    # ── étapes ──
    def _validate(self):
        src = self.source
        kind = source_kind(src)
        if kind == "missing":
            raise ValueError("Source introuvable : %s" % src)
        if kind == "directory":
            rs, rd = os.path.realpath(src), os.path.realpath(self.dest)
            if rs == rd or rs.startswith(rd + os.sep):
                raise ValueError("La source ne peut pas être dans le dossier de destination.")
        return kind

    def _sector_copy(self, src, workdir):
        c = self.cfg
        img = os.path.join(workdir, "image-secteurs.img")
        mp = c["map_path"] or img + ".map"
        self.log.info("sector", "lecture secteur", source=src, secteur=c["sector_size"],
                      debut=c["offset_start"] or 0, fin=c["offset_end"] or "fin", essais=c["retries"])
        rd = SectorReader(src, img, mp, sector_size=int(c["sector_size"]), offset_start=parse_offset(c["offset_start"]) or 0,
                          offset_end=parse_offset(c["offset_end"]), retries=int(c["retries"]),
                          retry_bad=bool(c["retry_bad"]), block_sectors=int(c["block_sectors"]),
                          logger=self.log, stop=self._stopped, progress=self._progress)
        need = (rd.end - rd.start) - (os.path.getsize(img) if os.path.exists(img) else 0)
        free = shutil.disk_usage(workdir).free
        if need > free - (64 << 20):
            raise RuntimeError("Pas assez de place pour la copie secteur : il faut %s, il reste %s "
                               "(réduisez la plage avec les offsets ou changez de destination)."
                               % (reporter.human(need), reporter.human(free)))
        tot = rd.run()
        self.sector_info = {"done": tot["+"], "bad": tot["-"], "todo": tot["/"], "map": mp, "image": img}
        self.method.append("secteur")
        return img

    def _carve(self, image, workdir):
        if not (self.cfg["carve"] and self.carver):
            self.ignored.append("%s : aucun système de fichiers lisible (recherche par signature désactivée)" % image)
            return None
        out = os.path.join(workdir, "extrait-signatures")
        os.makedirs(out, exist_ok=True)
        self.log.info("carving", "recherche par signature (fichiers fragmentés inclus)", image=os.path.basename(image))
        root = self.carver(image, out, self.log, self._stopped)
        self.method.append("signatures")
        return root

    def _volume(self, src, workdir, mounter, is_copy, depth=0):
        """Traite un volume brut (disque, partition, image). Renvoie [(racine, libellé)]."""
        if depth > 3:
            return []
        lock = crypto_lock.unlock(src, self.cfg["key"], self.log, self.runner)
        if lock.status == crypto_lock.LOCKED:          # chiffrement certain, pas de clé valide
            self.locked.append(lock.as_dict())
            return []
        if lock.status == crypto_lock.ENCRYPTED:       # simple présomption (données aléatoires) :
            self.locked.append(lock.as_dict())         # signalé, mais la recherche par signature continue
            image = src if os.path.isfile(src) else self._sector_copy(src, workdir)
            root = self._carve(image, workdir)
            return [(root, os.path.basename(src))] if root else []
        target = src
        if lock.status == crypto_lock.UNLOCKED:
            self._crypto.append(lock)
            target = lock.mapper
        fs, info = fs_universal.identify(target, self.runner)
        if self.cfg["fs"]:
            fs = self.cfg["fs"]
        if fs in ("gpt", "mbr") and os.path.isfile(target):
            loop, parts = mounter.attach_image(target)
            if parts:
                roots = []
                for p in parts:
                    roots += self._volume(p, workdir, mounter, is_copy, depth + 1)
                return roots
        if fs == "lvm2":
            roots = []
            for lv in mounter.activate_lvm(target):
                roots += self._volume(lv, workdir, mounter, is_copy, depth + 1)
            if roots:
                return roots
        if fs == "swap":
            self.log.info("fs", "zone d'échange : pas d'arborescence, recherche par signature", source=target)
        if self.cfg["check"] or self.cfg["repair"]:
            r = repair_runner.check(fs, target, self.log, repair=self.cfg["repair"], is_copy=is_copy,
                                    runner=self.runner)
            if r.status != "SKIP":
                self.repairs.append(r.as_dict())
        ex = fs_universal.process(target, workdir, self.log, mounter, self.runner, fs=fs)
        if ex.root:
            self.method.append(ex.method)
            return [(ex.root, os.path.basename(src))]
        image = target
        if not is_copy and not os.path.isfile(target):
            image = self._sector_copy(target, workdir)       # disque : on copie d'abord (lecture unique)
        root = self._carve(image, workdir)
        return [(root, os.path.basename(src))] if root else []

    def run(self):
        self.started = time.time()
        self._crypto = []
        mounter = None
        workdir = os.path.join(self.dest, WORK_DIR)
        index = None
        try:
            # 1. Source
            self.phase, self.step = "source", 1
            kind = self._validate()
            self.log.info("pipeline", "démarrage", source=self.source, type=kind, ro="oui")
            os.makedirs(workdir, exist_ok=True)
            mounter = Mounter(self.log, self.runner, base=os.path.join(workdir, "montages"))
            if kind == "directory":
                roots = [(self.source, os.path.basename(os.path.normpath(self.source)) or self.source)]
                self.method.append("dossier")
            elif kind == "network":
                mp = mounter.mount_network(self.source, self.cfg["net_user"], self.cfg["net_password"])
                roots = [(mp, self.source)] if mp else []
                self.method.append("réseau")
            else:
                src, is_copy = self.source, False
                if self.cfg["sector_mode"]:
                    src, is_copy = self._sector_copy(self.source, workdir), True
                roots = self._volume(src, workdir, mounter, is_copy)
            if self.stop_flag:
                raise KeyboardInterrupt
            # 2. Tri & indexation
            self.phase, self.step = "tri", 2
            probe = roots[0][0] if roots else self.dest
            self.recommendation = adaptive.recommend(probe)
            workers = int(self.cfg["workers"] or self.recommendation["workers"])
            self.log.info("adaptive", "cadence choisie", support=self.recommendation["kind"], workers=workers,
                          cpu=self.recommendation["cpu"])
            index = Index(os.path.join(self.dest, INDEX_NAME))
            cl = Classifier(self.dest, self.log, index, move_files=bool(self.cfg["move"]), workers=workers,
                            stop=self._stopped, progress=self._progress, dedup=bool(self.cfg["dedup"]),
                            exclude=self.cfg["exclude"])
            wd = os.path.realpath(workdir) + os.sep
            for root, label in roots:
                if self.stop_flag:
                    break
                temp = os.path.realpath(root).startswith(wd) and "montages" not in os.path.relpath(root, workdir).split(os.sep)
                # extraction temporaire : déplacée (plus rapide) ; montage / réseau : toujours copié
                cl.move_files = True if temp else (bool(self.cfg["move"]) and kind == "directory")
                cl.organize(root, label)
            index.commit()
            stats = cl.stats
            # 3. Rapport
            self.phase, self.step = "rapport", 3
            self._cleanup(mounter, workdir)
            mounter = None
            data = dict(stats, source=self.source, dest=self.dest, duration=time.time() - self.started,
                        method=" + ".join(dict.fromkeys(self.method)) or "aucune", repairs=self.repairs,
                        locked=self.locked, ignored=self.ignored, sector=self.sector_info,
                        log_counters=self.log.summary(), index=os.path.join(self.dest, INDEX_NAME))
            self.result = reporter.build(data)
            self.report_paths = reporter.write(os.path.join(self.dest, REPORT_DIR), data)
            self.log.ok("report", "rapport généré", fichiers=stats["files"], doublons=stats["duplicates"],
                        mo_s=self.result["throughput_mb_s"], dossier=REPORT_DIR)
            self.phase = "arrete" if self.stop_flag else "termine"
        except KeyboardInterrupt:
            self.phase = "arrete"
            self.log.warn("pipeline", "arrêt demandé par l'utilisateur")
        except Exception as e:      # noqa: BLE001 - une erreur ne doit jamais tuer l'interface
            self.phase, self.message = "erreur", str(e)
            self.log.err("pipeline", "arrêt sur erreur", erreur=e)
        finally:
            if mounter:
                self._cleanup(mounter, workdir)
            if index:
                index.close()
            self.finished = time.time()
            self.log.close()
            if self.on_finish:
                try:
                    self.on_finish(self)
                except Exception:
                    pass
        return self.status()

    def _cleanup(self, mounter, workdir):
        mounter.unmount_all()
        for lock in self._crypto:
            crypto_lock.close(lock, self.runner)
        self._crypto = []
        # Les extractions temporaires sont supprimées ; l'image secteur et son .map sont conservés.
        if os.path.isdir(workdir):
            for name in os.listdir(workdir):
                p = os.path.join(workdir, name)
                if name.startswith("extrait-"):
                    shutil.rmtree(p, ignore_errors=True)
                elif name == "montages":          # jamais de suppression récursive sur un point de montage
                    for m in os.listdir(p):
                        try:
                            os.rmdir(os.path.join(p, m))
                        except OSError:
                            pass
                    try:
                        os.rmdir(p)
                    except OSError:
                        pass
            try:
                os.rmdir(workdir)
            except OSError:
                pass
