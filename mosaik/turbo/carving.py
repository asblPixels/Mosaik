"""Pont vers le moteur historique de Mosaïk (recherche par signature et
recollage des fichiers fragmentés) pour les zones sans système de fichiers."""
import importlib.util
import os
import sys
import threading
import time

_LEGACY = None


def load_legacy():
    """Charge ``mosaik.py`` (racine du dépôt / dossier d'installation)."""
    global _LEGACY
    if _LEGACY is not None:
        return _LEGACY
    main = sys.modules.get("__main__")
    if main is not None and hasattr(main, "run_scan") and hasattr(main, "Job"):
        _LEGACY = main
        return main
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    base = getattr(sys, "_MEIPASS", None) or here
    path = os.path.join(base, "mosaik.py")
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location("mosaik_legacy", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _LEGACY = mod
    return mod


def make_carver(legacy=None):
    legacy = legacy or load_legacy()
    if legacy is None:
        return None

    def carver(image, out_dir, logger, stop):
        job = legacy.Job()
        job.running = True
        job.source = image
        cfg = {"source": image, "out": out_dir, "clone": False, "types": None, "aligned": True,
               "owner": None, "tsk": True, "carve": True, "hashdb": None}
        t = threading.Thread(target=legacy.run_scan, args=(cfg, job), daemon=True)
        t.start()
        while t.is_alive():
            if stop():
                job.stop_flag = True
            time.sleep(0.2)
        root = job.out_dir
        for extra in ("rapport.csv", "LISEZMOI.txt"):
            try:
                os.remove(os.path.join(root, extra))
            except OSError:
                pass
        status = logger.ok if job.phase == "termine" else logger.warn
        status("carving", "recherche par signature terminée", fichiers=len(job.files), phase=job.phase,
               hs=job.bad)
        return root if job.files else None

    return carver
