"""Banc NTFS : lectures demandées par le moteur intégré, détection et export séparés.

    python3 tests_bench/banc_ntfs_lectures.py IMAGE.img MANIFESTE.json [--chaud] [--avec-signatures]

IMAGE.img     image NTFS ouverte en lecture seule (son empreinte SHA-256 est vérifiée avant et après) ;
MANIFESTE     {chemin relatif: sha256} des fichiers supprimés attendus.
--chaud       ne vide pas le cache du système avant la passe (par défaut : cache froid) ;
--avec-signatures  ajoute la recherche par signature (run_scan complet) après les noms d'origine.

Compte chaque os.pread / os.read sur l'image : nombre d'appels, octets demandés, octets relus
(déjà demandés plus tôt dans la passe), par phase (détection / export) et par fonction appelante.
Les résultats vont dans un dossier temporaire, jamais à côté de l'image."""
import argparse
import collections
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def sha256(chemin):
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def vider_cache(chemin):
    fd = os.open(chemin, os.O_RDONLY)
    try:
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    finally:
        os.close(fd)


class Compteur:
    """Remplace os.pread / os.read le temps d'une passe ; ne compte que les lectures sur l'image."""

    def __init__(self, image):
        st = os.stat(image)
        self.cle = (st.st_dev, st.st_ino)
        self.phase = "détection"
        self.appels = collections.Counter()
        self.octets = collections.Counter()
        self.relus = collections.Counter()
        self.par_fonction = collections.defaultdict(lambda: [0, 0])
        self.vus = bytearray((st.st_size + 511) // 512)   # secteurs déjà demandés pendant la passe
        self._fds = {}

    def _est_image(self, fd):
        if fd not in self._fds:
            try:
                st = os.fstat(fd)
                self._fds[fd] = (st.st_dev, st.st_ino) == self.cle
            except OSError:
                return False
        return self._fds[fd]

    def _appelant(self):
        f = sys._getframe(3)
        while f is not None:
            mod = f.f_globals.get("__name__", "")
            if (mod.startswith("turbo.") or mod.startswith("mosaik_app.")) and mod not in (
                    "mosaik_app.source", "mosaik_app.plateforme"):
                return "%s.%s" % (mod.split(".", 1)[1], f.f_code.co_name)
            f = f.f_back
        return "?"

    def _deja_lu(self, debut, fin):
        """Octets de [debut, fin) déjà demandés aux mêmes adresses (au secteur de 512 octets près),
        puis marque la plage comme lue. Une relecture est comptée une fois par secteur relu."""
        a, b = debut // 512, min(len(self.vus), (fin + 511) // 512)
        if b <= a:
            return 0
        relus = (b - a - self.vus.count(0, a, b)) * 512
        self.vus[a:b] = b"\x01" * (b - a)
        return min(relus, fin - debut)

    def noter(self, fd, off, n):
        if not self._est_image(fd):
            return
        self.appels[self.phase] += 1
        self.octets[self.phase] += n
        self.relus[self.phase] += self._deja_lu(off, off + n)
        k = self._appelant()
        self.par_fonction[k][0] += 1
        self.par_fonction[k][1] += n

    def __enter__(self):
        self._pread, self._read, self._lseek = os.pread, os.read, os.lseek
        pos = {}
        moi = self

        def pread(fd, n, off):
            moi.noter(fd, off, n)
            return moi._pread(fd, n, off)

        def lseek(fd, off, how):
            r = moi._lseek(fd, off, how)
            pos[fd] = r
            return r

        def read(fd, n):
            moi.noter(fd, pos.get(fd, 0), n)
            b = moi._read(fd, n)
            pos[fd] = pos.get(fd, 0) + len(b)
            return b

        os.pread, os.read, os.lseek = pread, read, lseek
        return self

    def __exit__(self, *exc):
        os.pread, os.read, os.lseek = self._pread, self._read, self._lseek


def passe_complete(image, chaud):
    """Récupération complète telle que l'interface la lance : noms d'origine puis signatures."""
    from mosaik_app import recuperation
    from mosaik_app.job import Job
    if not chaud:
        vider_cache(image)
    sortie = tempfile.mkdtemp(prefix="banc-ntfs-")
    job = Job()
    with Compteur(image) as c:
        c.phase = "complet"
        t0 = time.perf_counter()
        recuperation.run_scan({"source": image, "out": sortie, "carve": True}, job)
        t = time.perf_counter() - t0
    # tous les fichiers récupérés (noms d'origine et signatures) -> sha256 ; rapports exclus (horodatés)
    resultats = {}
    for r, _d, fs in os.walk(sortie):
        for f in fs:
            p = os.path.join(r, f)
            rel = os.path.relpath(p, sortie).replace(os.sep, "/").split("/", 1)[-1]   # sans le dossier daté
            if "/" not in rel and not rel.lower().endswith((".img", ".bin")):
                continue                                   # rapport, partitions.txt, CSV… à la racine
            resultats[rel] = sha256(p)
    shutil.rmtree(sortie)
    return {"temps": {"complet": t}, "resultats": resultats, "appels": dict(c.appels), "octets": dict(c.octets), "relus": dict(c.relus),
            "alertes": [l for l in job.log if "[WARN]" in l or "[ERR" in l],
            "par_fonction": sorted(((k, v[0], v[1]) for k, v in c.par_fonction.items()), key=lambda x: -x[2])}


def passe(image, manifeste, chaud, signatures):
    from mosaik_app import recuperation
    from mosaik_app.job import Job
    from turbo import fs_undelete

    if not chaud:
        vider_cache(image)
    sortie = tempfile.mkdtemp(prefix="banc-ntfs-")
    job = Job()
    t = {"détection": 0.0, "export": 0.0}
    extract_orig = fs_undelete.extract
    with Compteur(image) as c:
        marque = [time.perf_counter()]

        def extract(*a, **k):
            # bascule de phase : tout ce qui précède le premier export est de la détection
            now = time.perf_counter()
            t[c.phase] += now - marque[0]
            c.phase = "export"
            marque[0] = now
            try:
                return extract_orig(*a, **k)
            finally:
                now = time.perf_counter()
                t["export"] += now - marque[0]
                marque[0] = now
                c.phase = "détection"
        fs_undelete.extract = extract
        try:
            racine = tempfile.mkdtemp(dir=sortie)
            n = recuperation.native_recover(image, racine, job, set())
            t[c.phase] += time.perf_counter() - marque[0]
            if signatures:
                c.phase = "signatures"
                t0 = time.perf_counter()
                recuperation.run_scan({"source": image, "out": os.path.join(sortie, "complet"), "tsk": False,
                                       "native": True, "carve": True}, Job())
                t["signatures"] = time.perf_counter() - t0
        finally:
            fs_undelete.extract = extract_orig
    # fichiers exportés : chemin relatif dans le dossier du volume -> sha256
    obtenus = {}
    for r, _d, fs in os.walk(racine):
        for f in fs:
            p = os.path.join(r, f)
            rel = os.path.relpath(p, racine).replace(os.sep, "/")
            if rel.count("/") >= 2:                     # Noms d'origine/volume_NTFS/…
                obtenus[rel.split("/", 2)[2]] = sha256(p)
    donnees = 0
    for r, _d, fs in os.walk(racine):
        for f in fs:
            if os.path.relpath(os.path.join(r, f), racine).count(os.sep) >= 2:
                donnees += os.path.getsize(os.path.join(r, f))
    shutil.rmtree(sortie)
    identiques = sum(1 for k, v in manifeste.items() if obtenus.get(k) == v)
    return {"fichiers": n, "identiques": identiques, "attendus": len(manifeste),
            "manquants": sorted(set(manifeste) - set(obtenus)),
            "differents": sorted(k for k in manifeste if k in obtenus and obtenus[k] != manifeste[k]),
            "empreintes": obtenus, "temps": t,
            "alertes": [l for l in job.log if "[WARN]" in l or "[ERR " in l or "[ERR]" in l],
            "donnees": donnees, "appels": dict(c.appels), "octets": dict(c.octets),
            "relus": dict(c.relus),
            "par_fonction": sorted(((k, v[0], v[1]) for k, v in c.par_fonction.items()), key=lambda x: -x[2])}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("manifeste")
    ap.add_argument("--chaud", action="store_true")
    ap.add_argument("--avec-signatures", action="store_true")
    ap.add_argument("--complet-seul", action="store_true",
                    help="une seule passe run_scan complète (noms d'origine + signatures), comme l'interface")
    ap.add_argument("--json")
    a = ap.parse_args()
    avant = sha256(a.image)
    mo = 1024 * 1024
    if a.complet_seul:
        r = passe_complete(a.image, a.chaud)
        r["image_intacte"] = sha256(a.image) == avant
        print("cache %s · récupération complète · %d fichiers récupérés · alertes : %d · image intacte : %s"
              % ("chaud" if a.chaud else "froid", len(r["resultats"]), len(r["alertes"]), r["image_intacte"]))
        print("  complet     %6.3f s  %6d lectures  %8.2f Mo demandés  dont %8.2f Mo relus"
              % (r["temps"]["complet"], r["appels"].get("complet", 0), r["octets"].get("complet", 0) / mo,
                 r["relus"].get("complet", 0) / mo))
        for k, n, o in r["par_fonction"][:8]:
            print("    %-45s %6d  %8.2f" % (k, n, o / mo))
        if a.json:
            json.dump(r, open(a.json, "w"), ensure_ascii=False, indent=1)
        return
    r = passe(a.image, json.load(open(a.manifeste)), a.chaud, a.avec_signatures)
    r["image_intacte"] = sha256(a.image) == avant
    print("cache %s · %d/%d fichiers identiques (%d exportés, %.2f Mo de données) · alertes : %d · image intacte : %s"
          % ("chaud" if a.chaud else "froid", r["identiques"], r["attendus"], r["fichiers"], r["donnees"] / 1048576,
             len(r["alertes"]), r["image_intacte"]))
    for ph in r["temps"]:
        print("  %-11s %6.3f s  %6d lectures  %8.2f Mo demandés  dont %8.2f Mo relus"
              % (ph, r["temps"][ph], r["appels"].get(ph, 0), r["octets"].get(ph, 0) / mo, r["relus"].get(ph, 0) / mo))
    print("  par fonction (lectures, Mo) :")
    for k, n, o in r["par_fonction"][:12]:
        print("    %-45s %6d  %8.2f" % (k, n, o / mo))
    if a.json:
        json.dump(r, open(a.json, "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
