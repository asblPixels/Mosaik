"""API JSON de l'interface v2, branchée sur le serveur local de ``mosaik.py``.

GET  /api/turbo/status                 état du pipeline (étape, compteurs, journal)
GET  /api/turbo/probe?source=…         type de source, FS, chiffrement, cadence conseillée
GET  /api/turbo/search?q=&cat=&ext=    recherche live dans mosaik_index.sqlite
GET  /api/turbo/categories             répartition de l'index
GET  /api/turbo/report                 rapport HTML du dernier tri
POST /api/turbo/run   {source, dest, …options}
POST /api/turbo/stop
POST /api/turbo/open  {id}             ouvre l'explorateur sur le fichier (s'il existe)
"""
import os
import threading

from . import adaptive, crypto_lock, fs_universal
from .index_locator import INDEX_NAME, Index, locate_and_open
from .mounter import source_kind
from .pipeline import REPORT_DIR, Pipeline

STATE = {"pipe": None, "dest": None, "carver": None, "owner": None, "validate": None, "chown": None,
         "default_dest": os.path.expanduser("~/Mosaik-tri")}
_LOCK = threading.Lock()
BOOL_OPTS = ("move", "dedup", "check", "repair", "sector_mode", "retry_bad", "carve")
VALUE_OPTS = ("workers", "fs", "sector_size", "offset_start", "offset_end", "retries", "map_path",
              "net_user", "net_password", "key")


def configure(carver=None, owner=None, validate=None, chown=None, default_dest=None):
    STATE.update(carver=carver, owner=owner, validate=validate, chown=chown)
    if default_dest:
        STATE["default_dest"] = default_dest


def _dest(q=None):
    d = (q or {}).get("dest")
    return os.path.expanduser(d) if d else (STATE["dest"] or STATE["default_dest"])


def _index(dest):
    p = os.path.join(dest, INDEX_NAME)
    return Index(p) if os.path.exists(p) else None


def status():
    p = STATE["pipe"]
    if not p:
        return {"phase": "attente", "step": 0, "running": False, "dest": _dest(), "log": [], "counters": {}}
    return p.status()


def probe(source):
    kind = source_kind(source)
    out = {"source": source, "kind": kind}
    if kind in ("device", "image") and os.access(source, os.R_OK):
        enc = crypto_lock.detect(source)
        fs, info = fs_universal.identify(source)
        out.update(encryption=enc, fs=info, plan=fs_universal.plan(fs))
    if kind != "network" and kind != "missing":
        out["perf"] = adaptive.recommend(source)
    return out


def start(body):
    with _LOCK:
        if STATE["pipe"] and STATE["pipe"].running:
            return 409, {"erreur": "Un tri est déjà en cours."}
        src = (body.get("source") or "").strip()
        dest = os.path.expanduser((body.get("dest") or STATE["default_dest"]).strip())
        if not src:
            return 400, {"erreur": "Choisissez une source."}
        kind = source_kind(src)
        if kind == "missing":
            return 400, {"erreur": "Source introuvable : %s" % src}
        if kind != "network" and not os.access(src, os.R_OK):
            return 400, {"erreur": "Lecture impossible de %s (droits administrateur nécessaires)." % src}
        if STATE["validate"]:
            err = STATE["validate"](src, dest)
            if err:
                return 400, {"erreur": err}
        cfg = {"source": src, "dest": dest}
        for k in BOOL_OPTS:
            if k in body:
                cfg[k] = bool(body[k])
        for k in VALUE_OPTS:
            if body.get(k) not in (None, ""):
                cfg[k] = body[k]
        if isinstance(body.get("exclude"), list):
            cfg["exclude"] = [str(x) for x in body["exclude"]][:50]
        try:
            os.makedirs(dest, exist_ok=True)
            pipe = Pipeline(cfg, carver=STATE["carver"] if cfg.get("carve", True) else None,
                            on_finish=_finished)
        except (OSError, ValueError) as e:
            return 400, {"erreur": str(e)}
        STATE["pipe"], STATE["dest"] = pipe, dest
        pipe.start_background()
        return 200, {"ok": True, "dest": dest}


def _finished(pipe):
    if STATE["chown"] and STATE["owner"]:
        STATE["chown"](pipe.dest, STATE["owner"])


def stop():
    if STATE["pipe"]:
        STATE["pipe"].stop()
    return 200, {"ok": True}


def search(q):
    idx = _index(_dest(q))
    if not idx:
        return {"results": [], "total": 0, "categories": [], "index": False}
    try:
        rows = idx.search(q.get("q", ""), q.get("cat") or None, q.get("ext") or None,
                          limit=min(int(q.get("limit") or 100), 500))
        return {"results": rows, "total": idx.count(), "categories": idx.categories(), "index": True}
    finally:
        idx.close()


def open_file(body):
    idx = _index(_dest(body))
    if not idx:
        return 404, {"erreur": "Aucun index."}
    try:
        row = idx.get(int(body.get("id", -1)))
    finally:
        idx.close()
    if not row:                     # seul un fichier de l'index peut être ouvert
        return 404, {"erreur": "Fichier inconnu."}
    res = locate_and_open(row["current_path"], as_user=STATE["owner"])
    return 200, dict(res, path=row["current_path"])


def report_html(q):
    p = os.path.join(_dest(q), REPORT_DIR, "mosaik_rapport.html")
    try:
        with open(p, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def handle_get(path, q):
    """Renvoie (code, corps, type) ou None si la route n'est pas gérée ici."""
    q = {k: v[0] if isinstance(v, list) else v for k, v in q.items()}
    if path == "/api/turbo/status":
        return 200, status(), None
    if path == "/api/turbo/probe":
        return 200, probe(q.get("source", "")), None
    if path == "/api/turbo/search":
        return 200, search(q), None
    if path == "/api/turbo/categories":
        r = search(dict(q, limit=1))
        return 200, {"categories": r["categories"], "total": r["total"]}, None
    if path == "/api/turbo/report":
        h = report_html(q)
        return (200, h, "text/html; charset=utf-8") if h else (404, {"erreur": "Aucun rapport."}, None)
    return None


def handle_post(path, body):
    if path == "/api/turbo/run":
        c, b = start(body)
        return c, b, None
    if path == "/api/turbo/stop":
        c, b = stop()
        return c, b, None
    if path == "/api/turbo/open":
        c, b = open_file(body)
        return c, b, None
    return None
