"""Index SQLite (mode WAL) de tous les fichiers classés + localisation live.

Chaque recherche vérifie l'existence réelle du fichier (``os.path.exists``) :
pastille ``EXISTE`` ou ``MANQUANT``. ``locate_and_open`` ouvre l'explorateur du
système directement sur le bon dossier (fichier sélectionné quand c'est possible).
"""
import os
import sqlite3
import subprocess
import sys
import threading
import time

INDEX_NAME = "mosaik_index.sqlite"

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    filename TEXT NOT NULL,
    ext TEXT,
    category TEXT,
    size INTEGER,
    mtime REAL,
    orig_path TEXT,
    current_path TEXT UNIQUE,
    status TEXT,
    hash TEXT,
    duplicate_of TEXT,
    added_at REAL
);
CREATE INDEX IF NOT EXISTS idx_name ON files(filename COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_cat ON files(category);
CREATE INDEX IF NOT EXISTS idx_ext ON files(ext);
"""
COLUMNS = ("id", "filename", "ext", "category", "size", "mtime", "orig_path", "current_path",
           "status", "hash", "duplicate_of", "added_at")


class Index:
    def __init__(self, path):
        self.path = path
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        self._pending = 0

    def add(self, filename, ext, category, size, mtime, orig_path, current_path, status,
            hash=None, duplicate_of=None):
        with self._lock:
            self.db.execute(
                "INSERT OR REPLACE INTO files(filename, ext, category, size, mtime, orig_path, current_path,"
                " status, hash, duplicate_of, added_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (filename, ext, category, size, mtime, orig_path, current_path, status, hash,
                 duplicate_of, time.time()))
            self._pending += 1
            if self._pending >= 500:
                self.db.commit()
                self._pending = 0

    def commit(self):
        with self._lock:
            self.db.commit()
            self._pending = 0

    def count(self):
        with self._lock:
            return self.db.execute("SELECT COUNT(*) FROM files").fetchone()[0]

    def categories(self):
        with self._lock:
            return [{"category": c, "count": n, "bytes": b or 0} for c, n, b in self.db.execute(
                "SELECT category, COUNT(*), SUM(size) FROM files GROUP BY category ORDER BY COUNT(*) DESC")]

    def search(self, query="", category=None, ext=None, status=None, limit=200, offset=0, live=True):
        """Recherche par fragments (tous les mots doivent apparaître dans le nom ou le chemin d'origine)."""
        sql, args = "SELECT %s FROM files WHERE 1=1" % ",".join(COLUMNS), []
        for word in (query or "").split():
            sql += " AND (filename LIKE ? ESCAPE '\\' OR orig_path LIKE ? ESCAPE '\\')"
            w = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            args += [w, w]
        if category:
            sql += " AND category = ?"
            args.append(category)
        if ext:
            sql += " AND ext = ?"
            args.append(ext.lower().lstrip("."))
        if status:
            sql += " AND status = ?"
            args.append(status)
        sql += " ORDER BY filename COLLATE NOCASE LIMIT ? OFFSET ?"
        args += [int(limit), int(offset)]
        with self._lock:
            rows = [dict(zip(COLUMNS, r)) for r in self.db.execute(sql, args)]
        if live:
            for r in rows:
                r["exists"] = bool(r["current_path"]) and os.path.exists(r["current_path"])
                r["presence"] = "EXISTE" if r["exists"] else "MANQUANT"
        return rows

    def get(self, file_id):
        with self._lock:
            r = self.db.execute("SELECT %s FROM files WHERE id=?" % ",".join(COLUMNS), (int(file_id),)).fetchone()
        return dict(zip(COLUMNS, r)) if r else None

    def close(self):
        with self._lock:
            self.db.commit()
            self.db.close()


def open_command(path, platform=None):
    """Commande qui ouvre l'explorateur sur le dossier du fichier."""
    platform = platform or sys.platform
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    if platform.startswith("win"):
        return ["explorer", "/select," + os.path.normpath(path)] if os.path.isfile(path) else ["explorer", folder]
    if platform == "darwin":
        return ["open", "-R", path] if os.path.isfile(path) else ["open", folder]
    return ["xdg-open", folder]


def locate_and_open(path, dry_run=False, as_user=None):
    """Vérifie l'existence puis ouvre le dossier. Renvoie dict(exists, command, opened)."""
    exists = os.path.exists(path)
    target = path if exists else os.path.dirname(path)
    if not os.path.exists(target):
        return {"exists": False, "command": None, "opened": False}
    cmd = open_command(target)
    if dry_run:
        return {"exists": exists, "command": cmd, "opened": False}
    kw = {}
    if as_user and hasattr(os, "geteuid") and os.geteuid() == 0 and sys.version_info >= (3, 9):
        kw = {"user": as_user[0], "group": as_user[1]}   # jamais l'explorateur en root
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
        return {"exists": exists, "command": cmd, "opened": True}
    except OSError:
        return {"exists": exists, "command": cmd, "opened": False}
