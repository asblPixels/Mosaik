"""Orchestration du pipeline Mosaïk Turbo.

Source → accès lecture seule (déchiffrement, montage, extraction ou lecture secteur)
→ tri par type réel et dédoublonnage → index SQLite → rapport HTML / JSON / TXT.
"""
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import perf
from .dense_logger import DenseLogger

INDEX_NAME = "mosaik_index.sqlite"
WORK_NAME = "_travail"


def _is_image_file(path):
    return os.path.isfile(path) and not path.startswith("\\\\.\\")


class TurboRun:
    """Une exécution complète. cfg (dict) :
    source, dest, move=False, key=None, keyfile=None, recovery_key=None, include_deleted=True,
    check=False, repair=False, force_sectors=False, sector_size=512, offset_start=0,
    offset_end=None, retries=1, map_path=None, carve=True, workers=None.
    """

    def __init__(self, cfg, logger=None):
        self.cfg = dict(cfg)
        self.log = logger or DenseLogger("TURBO")
        self.phase = "attente"
        self.files_total = 0
        self.files_done = 0
        self.bytes_done = 0
        self.reports = {}
        self.db_path = ""
        self.error = ""
        self.running = False
        self._stop = False
        self._lock = threading.Lock()
        self.data = {}

    # ── contrôle ──
    def stop(self):
        self._stop = True
        self.log.warn("TURBO", "arrêt demandé par l'utilisateur")

    def status(self):
        return {"phase": self.phase, "running": self.running, "files_total": self.files_total,
                "files_done": self.files_done, "bytes_done": self.bytes_done, "reports": self.reports,
                "db": self.db_path, "error": self.error, "counters": self.log.summary()["counters"],
                "log": self.log.tail(60)}

    # ── étapes ──
    def _sector_path(self, source, work):
        """Lecture secteur (avec .map de reprise) puis recherche par signature."""
        from .sector_reader import SectorReader
        import mosaik
        c = self.cfg
        image = source
        expert = c.get("force_sectors") or c.get("map_path") or c.get("offset_start") or c.get("offset_end")
        if not _is_image_file(source) or expert:
            self.phase = "lecture secteurs"
            image = os.path.join(work, "image-secteurs.img")
            map_path = c.get("map_path") or os.path.join(work, "lecture.map")
            reader = SectorReader(source, out_image=image, sector_size=int(c.get("sector_size") or 512),
                                  offset_start=c.get("offset_start") or 0, offset_end=c.get("offset_end"),
                                  retries=int(c.get("retries") or 1), map_path=map_path,
                                  chunk=self.plan["chunk"], logger=self.log, stop=lambda: self._stop)
            if c.get("retry_bad_only"):
                reader.retry_bad()
            else:
                reader.run()
            self.data["secteurs"] = getattr(reader, "stats", {})
        if not c.get("carve", True) or self._stop:
            return None
        self.phase = "recherche par signature"
        job = mosaik.Job()
        job.running = True
        job.source = image
        raw = os.path.join(work, "brut")
        os.makedirs(raw, exist_ok=True)
        mosaik.run_scan({"source": image, "out": raw, "tsk": False, "clone": False}, job)
        self.log.ok("CARVE", "recherche par signature terminée", fichiers=len(job.files), recolles=sum(1 for f in job.files if f["frags"] > 1))
        for n in ("rapport.csv", "LISEZMOI.txt"):        # fichiers internes : pas à trier
            f = os.path.join(job.out_dir or "", n)
            if os.path.exists(f):
                os.replace(f, os.path.join(work, "signatures-" + n))
        self._carved = True
        return job.out_dir

    def _classify(self, folder, dest):
        from .classifier import Classifier
        self.phase = "tri et dédoublonnage"
        paths = []
        dest_real = os.path.realpath(dest) + os.sep
        src_real = os.path.realpath(folder) + os.sep

        def outside_output(d):
            # ne jamais retrier les fichiers déjà rangés dans la destination
            r = os.path.realpath(d) + os.sep
            return not r.startswith(dest_real) or r.startswith(src_real)

        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if outside_output(os.path.join(root, d))]
            for f in files:
                p = os.path.join(root, f)
                if not os.path.islink(p):
                    paths.append(p)
        self.files_total += len(paths)
        # fichiers issus de la recherche par signature : temporaires, on les déplace (pas de double copie)
        cls = Classifier(dest, move_files=bool(self.cfg.get("move")) or getattr(self, "_carved", False), logger=self.log,
                         write_slots=self.plan.get("writes"))
        results = []

        def one(p):
            if self._stop:
                return None
            r = cls.process(p)
            with self._lock:
                self.files_done += 1
                self.bytes_done += r.get("size") or 0
            return r

        with ThreadPoolExecutor(max_workers=self.plan["workers"]) as pool:
            for r in pool.map(one, paths):
                if r:
                    results.append(r)
        self.data["classifier"] = getattr(cls, "stats", {})
        return results

    def _index(self, results, dest):
        from .index_locator import Index
        self.phase = "indexation"
        self.db_path = os.path.join(dest, INDEX_NAME)
        idx = Index(self.db_path)
        recs = []
        for r in results:
            p = r.get("dest_path")
            if not p:
                continue
            try:
                mt = os.path.getmtime(p)
            except OSError:
                mt = 0
            recs.append({"filename": os.path.basename(p), "ext": r.get("ext") or "", "category": r.get("category") or "",
                         "size": r.get("size") or 0, "mtime": mt, "orig_path": r.get("src") or "",
                         "current_path": p, "status": r.get("status") or ""})
        idx.add_many(recs)
        self.data["per_category"] = idx.stats()
        self.log.ok("INDEX", "index mis à jour", fichiers=len(recs), base=INDEX_NAME)
        idx.close()

    def run(self):
        from . import fs_universal, reporter
        c = self.cfg
        source, dest = c["source"], os.path.abspath(c["dest"])
        os.makedirs(dest, exist_ok=True)
        work = os.path.join(dest, WORK_NAME)
        os.makedirs(work, exist_ok=True)
        self.running, started = True, time.time()
        self.plan = perf.plan(source, dest)
        if c.get("workers"):
            self.plan["workers"] = int(c["workers"])
        self.log.info("PERF", "cadence adaptée au support", support=self.plan["support"],
                      taches=self.plan["workers"], ecritures=self.plan.get("writes", 1),
                      bloc_mo=self.plan["chunk"] // 1048576, ram_go=self.plan["ram_go"])
        self.data = {"source": source, "dest": dest, "started": started, "repairs": [], "locked": [], "skipped": []}
        access = None
        try:
            if c.get("check") and not os.path.isdir(source):
                from . import repair_runner, mounter
                fst = mounter.probe_fstype(source)
                if fst:
                    self.phase = "vérification"
                    self.data["repairs"].append(repair_runner.check(source, fst, repair=bool(c.get("repair")), logger=self.log))
            folder = None
            if c.get("force_sectors"):
                mode = "secteurs"
            else:
                self.phase = "accès lecture seule"
                access = fs_universal.access(source, work, logger=self.log, key=c.get("key"), keyfile=c.get("keyfile"),
                                             recovery_key=c.get("recovery_key"),
                                             include_deleted=c.get("include_deleted", True))
                mode = access.mode
                folder = access.path
                if mode == "verrouille":
                    self.data["locked"].append({"source": source, "kind": access.fstype or "chiffré",
                                                "reason": getattr(access, "reason", "") or "clé manquante ou incorrecte"})
                    folder = None
                elif mode == "ignore":
                    self.data["skipped"].append({"path": source, "reason": getattr(access, "reason", "") or "aucun fichier"})
                    folder = None
            self.data["mode"] = mode
            if mode == "secteurs":
                folder = self._sector_path(source, work)
            results = self._classify(folder, dest) if folder and not self._stop else []
            if results:
                self._index(results, dest)
        except Exception as e:
            self.error = str(e)
            self.log.err("TURBO", "échec du pipeline", erreur=e)
        finally:
            if access is not None:
                try:
                    access.cleanup()
                except Exception as e:
                    self.log.warn("MONT", "libération incomplète", erreur=e)
        try:
            os.rmdir(work)          # dossier de travail vide : inutile de le laisser
        except OSError:
            pass
        self.phase = "rapport"
        fin = time.time()
        st = self.data.get("classifier") or {}
        self.data.update({
            "finished": fin, "files_total": self.files_done, "bytes_total": self.bytes_done,
            "speed_mo_s": round(self.bytes_done / 1048576 / max(fin - started, 0.001), 2),
            "per_category": self.data.get("per_category") or {},
            "statuses": self.log.summary()["counters"],
            "duplicates": {"count": (st.get("statuses") or {}).get("DUP", 0), "bytes": st.get("dup_bytes", 0)},
            "log_tail": self.log.tail(40),
        })
        try:
            self.reports = reporter.write_reports(dest, self.data, logger=self.log)
        except Exception as e:
            self.log.err("RAPPORT", "rapport non généré", erreur=e)
        self.phase = "arrêté" if self._stop else ("erreur" if self.error else "terminé")
        self.running = False
        return self.data
