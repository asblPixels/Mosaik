"""Index SQLite des fichiers rangés, recherche instantanée et ouverture dans l'explorateur.

Recherche : mots multiples (tous requis), filtres « ext:pdf », « cat:Images »,
taille « >10M », « <500K », « >=1,5Go ». À chaque recherche, la présence réelle
du fichier est vérifiée (clé exists / missing).
"""
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time

COLUMNS = ("id", "filename", "ext", "category", "size", "mtime", "orig_path", "current_path",
           "status", "sha", "added")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    filename TEXT NOT NULL,
    ext TEXT,
    category TEXT,
    size INTEGER,
    mtime REAL,
    orig_path TEXT,
    current_path TEXT NOT NULL UNIQUE,
    status TEXT,
    sha TEXT NULL,
    added REAL
);
CREATE INDEX IF NOT EXISTS idx_files_filename ON files(lower(filename));
CREATE INDEX IF NOT EXISTS idx_files_ext ON files(ext);
CREATE INDEX IF NOT EXISTS idx_files_category ON files(category);
"""

_UPSERT = """
INSERT INTO files (filename, ext, category, size, mtime, orig_path, current_path, status, sha, added)
VALUES (:filename, :ext, :category, :size, :mtime, :orig_path, :current_path, :status, :sha, :added)
ON CONFLICT(current_path) DO UPDATE SET
    filename=excluded.filename, ext=excluded.ext, category=excluded.category, size=excluded.size,
    mtime=excluded.mtime, orig_path=excluded.orig_path, status=excluded.status,
    sha=COALESCE(excluded.sha, files.sha)
"""

_UNITS = {"": 1, "k": 1024, "m": 1024 ** 2, "g": 1024 ** 3, "t": 1024 ** 4}
_SIZE_RE = re.compile(r"^([<>]=?)(\d+(?:[.,]\d+)?)\s*([kmgt]?)(?:o|b|io|ib)?$", re.IGNORECASE)
_TOKEN_RE = re.compile(r'"([^"]*)"|(\S+)')


def _lower(s):
    return s.lower() if isinstance(s, str) else s


def parse_size(text):
    """« 10M », « 500Ko », « 1,5 Go » → octets (base 1024). None si illisible."""
    m = re.match(r"^(\d+(?:[.,]\d+)?)\s*([kmgt]?)(?:o|b|io|ib)?$", text.strip(), re.IGNORECASE)
    if not m:
        return None
    return int(float(m.group(1).replace(",", ".")) * _UNITS[m.group(2).lower()])


def _normalize(rec):
    """Accepte un dict d'index ou un résultat de Classifier.process()."""
    current = rec.get("current_path") or rec.get("dest_path")
    if not current:
        raise ValueError("enregistrement sans chemin (current_path)")
    filename = rec.get("filename") or os.path.basename(current)
    ext = rec.get("ext")
    if ext is None:
        ext = os.path.splitext(filename)[1][1:].lower()
    size, mtime = rec.get("size"), rec.get("mtime")
    if size is None or mtime is None:
        try:
            st = os.stat(current)
            size = st.st_size if size is None else size
            mtime = st.st_mtime if mtime is None else mtime
        except OSError:
            pass
    return {
        "filename": filename, "ext": ext, "category": rec.get("category"), "size": size, "mtime": mtime,
        "orig_path": rec.get("orig_path") or rec.get("src"), "current_path": current,
        "status": rec.get("status"), "sha": rec.get("sha"), "added": rec.get("added") or time.time(),
    }


class Index:
    """Index des fichiers (SQLite, mode WAL). Un écrivain + lectures simultanées."""

    def __init__(self, db_path):
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        os.makedirs(parent, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        self._conn.create_function("py_lower", 1, _lower)
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    @property
    def journal_mode(self):
        with self._lock:
            return self._conn.execute("PRAGMA journal_mode").fetchone()[0].lower()

    def add(self, record):
        """Ajoute ou met à jour (clé : current_path) un fichier."""
        self.add_many([record])

    def add_many(self, records):
        """Ajoute plusieurs fichiers en une seule transaction. Renvoie le nombre écrit."""
        rows = [_normalize(r) for r in records if (r.get("current_path") or r.get("dest_path"))]
        if not rows:
            return 0
        with self._lock:
            try:
                self._conn.executemany(_UPSERT, rows)
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return len(rows)

    def search(self, query="", category=None, ext=None, limit=200):
        """Recherche ; renvoie une liste de dicts avec exists (vérifié maintenant) et missing."""
        where, params = [], []
        for quoted, word in _TOKEN_RE.findall(query or ""):
            tok = quoted or word
            if not tok:
                continue
            low = tok.lower()
            m = _SIZE_RE.match(tok) if not quoted else None
            if m:
                op, num, unit = m.groups()
                where.append("size %s ?" % op)
                params.append(int(float(num.replace(",", ".")) * _UNITS[unit.lower()]))
            elif not quoted and low.startswith("ext:") and len(tok) > 4:
                exts = [e.strip(". ").lower() for e in tok[4:].split(",") if e.strip(". ")]
                where.append("py_lower(ext) IN (%s)" % ",".join("?" * len(exts)))
                params.extend(exts)
            elif not quoted and low.startswith("cat:") and len(tok) > 4:
                where.append("instr(py_lower(category), ?) = 1")
                params.append(tok[4:].lower())
            else:
                where.append("(instr(py_lower(filename), ?) > 0 OR instr(py_lower(COALESCE(orig_path, '')), ?) > 0)")
                params.extend([low, low])
        if category:
            where.append("py_lower(category) = ?")
            params.append(category.lower())
        if ext:
            where.append("py_lower(ext) = ?")
            params.append(ext.lower().lstrip("."))
        sql = "SELECT * FROM files"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY py_lower(filename), id LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = [dict(r) for r in self._conn.execute(sql, params)]
        for r in rows:
            r["exists"] = os.path.exists(r["current_path"])
            r["missing"] = not r["exists"]
        return rows

    def count(self):
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]

    def stats(self):
        """{catégorie: {"count": n, "bytes": octets}}."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT COALESCE(category, 'Autres'), COUNT(*), COALESCE(SUM(size), 0) FROM files "
                "GROUP BY 1 ORDER BY 3 DESC").fetchall()
        return {r[0]: {"count": r[1], "bytes": r[2]} for r in rows}

    def close(self):
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


# ---------------------------------------------------------------------------
# Ouverture dans l'explorateur de fichiers
# ---------------------------------------------------------------------------

def _platform():
    return sys.platform


_which = shutil.which


def _launch(cmd):
    kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
    return subprocess.Popen(cmd, **kwargs)


def locate_and_open(path, logger=None):
    """Ouvre l'explorateur sur le dossier du fichier, en le sélectionnant si possible.

    Si le fichier n'existe plus, ouvre le plus proche dossier parent existant.
    Renvoie True si l'explorateur a été lancé.
    """
    target = os.path.abspath(path)
    select = os.path.exists(target)
    folder = os.path.dirname(target) or target
    if not select:
        folder = os.path.dirname(target)
        while folder and not os.path.isdir(folder):
            parent = os.path.dirname(folder)
            if parent == folder:
                folder = ""
                break
            folder = parent
        if not folder:
            if logger:
                logger.err("LOCALISER", "Aucun dossier existant pour %s" % target)
            return False
        if logger:
            logger.warn("LOCALISER", "Fichier introuvable, ouverture du dossier le plus proche : %s" % folder,
                        fichier=target)
    plat = _platform()
    try:
        if plat.startswith("win"):
            if select:
                # Chaîne passée telle quelle à CreateProcess (pas de shell) : explorer exige /select,"chemin"
                _launch('explorer /select,"%s"' % os.path.normpath(target))
            else:
                _launch(["explorer", os.path.normpath(folder)])
        elif plat == "darwin":
            _launch(["open", "-R", target] if select else ["open", folder])
        else:
            if not _open_linux(target, folder, select):
                if logger:
                    logger.err("LOCALISER", "Aucun explorateur de fichiers disponible (xdg-open, gio)",
                               dossier=folder)
                return False
    except OSError as e:
        if logger:
            logger.err("LOCALISER", "Échec de l'ouverture de l'explorateur : %s" % e, chemin=target)
        return False
    if logger:
        logger.ok("LOCALISER", "Explorateur ouvert sur %s" % (target if select else folder),
                  selection="oui" if select else "non")
    return True


def _open_linux(target, folder, select):
    if select and _which("dbus-send"):
        uri = pathlib.Path(target).as_uri()
        try:
            proc = _launch(["dbus-send", "--session", "--print-reply", "--dest=org.freedesktop.FileManager1",
                            "--type=method_call", "/org/freedesktop/FileManager1",
                            "org.freedesktop.FileManager1.ShowItems", "array:string:" + uri, "string:"])
            try:
                code = proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                return True  # le gestionnaire de fichiers met du temps à répondre : il est lancé
            if code == 0:
                return True
        except OSError:
            pass
    for cmd in (["xdg-open", folder], ["gio", "open", folder]):
        if _which(cmd[0]):
            try:
                _launch(cmd)
                return True
            except OSError:
                continue
    return False
