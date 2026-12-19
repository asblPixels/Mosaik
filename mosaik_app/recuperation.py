# -*- coding: utf-8 -*-
"""Moteur de récupération : noms d'origine (TSK ou moteur intégré), recherche par signature
(recherche profonde, recollage des fragments), enregistrement et rapport."""

import datetime
import os
import shutil
import subprocess
import tempfile
import time

from .config import (APP, VERSION, SECTOR, WEB, WINDOWS, SCAN_CHUNK, MAP_CELLS, CATEGORY, FAMILIES,
                     C_BAD, C_DATA, C_EMPTY, C_FRAG, C_UNREAD, human)
from .plateforme import chown_tree
from .source import Source
from .carving import Carvers, GapSearch, SIGNATURES, detecter_chiffre
from .carving.generiques import ALIGNEES
from .sleuthkit import CONTAINER_EXT, tsk_available, tsk_install_hint, tsk_recover, file_hashes, load_hashdb
from .disques import smart_health
from .clonage import clone_image


def apple_native(source):
    """Vrai si la source relève du moteur intégré plutôt que de TSK : table Apple (APM), HFS classique,
    HFS+ en conteneur, MFS ou volume FAT d'iPod (titres rendus aux fichiers de iPod_Control/Music)."""
    try:
        from turbo import partitions
        src = Source(source)
        try:
            an = partitions.analyze(src)
        finally:
            src.close()
    except Exception:
        return False
    return an["scheme"] == "APM" or any(
        p.get("fs") in ("HFS", "MFS")
        or ((p.get("fs") or "").startswith("FAT") and "ipod" in (p.get("label") or "").lower())
        for p in an["partitions"])


def zone_analyse(cfg, size):
    """Zone du disque à analyser : (début, fin) en octets, début aligné sur un secteur. Toute la source par défaut."""
    try:
        debut = max(0, int(cfg.get("zone_debut") or 0)) // SECTOR * SECTOR
        taille = max(0, int(cfg.get("zone_taille") or 0))
    except (TypeError, ValueError):
        raise RuntimeError("Zone à analyser invalide : indiquez un début et une taille en nombres.")
    if debut >= size:
        raise RuntimeError("La zone à analyser commence après la fin du disque (%s)." % human(size))
    return debut, min(size, debut + taille) if taille else size


def native_recover(source, out_root, job, hashdb, include_live=False, kinds=None, zone=None):
    """Fichiers supprimés avec leur nom, sans outil externe (FAT, exFAT, NTFS, ext2/3/4, XFS, Btrfs, F2FS, JFS, HFS, HFS+, MFS, APFS).
    kinds : si fourni (ex. ("XFS", "Btrfs")), seuls les volumes de ces systèmes de fichiers sont traités
    (complément à The Sleuth Kit pour ce qu'il ne lit pas).
    zone : (début, fin) en octets ; seuls les volumes qui commencent dans cette zone sont lus."""
    from turbo import fs_undelete, partitions
    src = Source(source)
    try:
        an = partitions.analyze(src)
        vols = [(p["start"], ("partition%d" % p["index"]) if p["index"] else "volume") for p in an["partitions"]
                if not p.get("system")]
        lines = ["Mosaïk — analyse des partitions (moteur intégré)", "", "Table : %s" % an["scheme"]]
        for p in an["partitions"]:
            lines.append("  #%s  %-28s %-10s début %s  taille %s" % (p["index"], p["type"], p.get("fs", ""),
                                                                    human(p["start"]), human(p["size"])))
        lines += [""] + ["Anomalie : " + x for x in an["problems"]] + ["Note : " + x for x in an["notes"]]
        if not kinds:
            with open(os.path.join(out_root, "partitions.txt"), "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            for pb in an["problems"]:
                job.say("Partitions : %s" % pb, "WARN", "PART")
        if not vols:
            vols = [(0, "volume")]
        if zone:
            vols = [v for v in vols if zone[0] <= v[0] < zone[1]]
            if not vols and fs_undelete.open_volume(src, zone[0]):
                vols = [(zone[0], "zone")]
            if not vols:
                job.say("Aucun système de fichiers ne commence dans la zone choisie : seule la recherche par "
                        "signature s'y applique.", "INFO", "UNDEL")
                return 0
        if kinds:
            vols = [v for v in vols if getattr(fs_undelete.open_volume(src, v[0]), "kind", None) in kinds]
            if not vols:
                return 0
        base = os.path.join(out_root, "Noms d'origine")

        def on_file(rec):
            md5, sha = file_hashes(rec["dest"])
            job.hashes.setdefault(sha, os.path.basename(rec["dest"]))   # le carving n'enregistrera pas de doublon
            ext = os.path.splitext(rec["dest"])[1].lower().lstrip(".")
            with job.lock:
                job.counts["Noms d'origine"] = job.counts.get("Noms d'origine", 0) + 1
                job.files.append({"id": len(job.files), "name": os.path.basename(rec["dest"]),
                                  "cat": "Noms d'origine", "ext": ext, "size": rec["size"], "status": rec["status"],
                                  "frags": 0, "offset": -1, "note": rec["note"], "path": rec["dest"], "cell": -1,
                                  "md5": md5, "sha256": sha, "known": bool(hashdb) and (md5 in hashdb or sha in hashdb),
                                  "origin": rec["path"], "mtime": rec.get("mtime"), "crtime": rec.get("crtime"),
                                  "atime": rec.get("atime")})
            job.message = "Extraction : %s" % rec["path"]
            if job.on_file:
                job.on_file(job.files[-1])
        if not kinds and not zone and not any(fs_undelete.open_volume(src, off) for off, _ in vols):
            # Aucun système de fichiers lisible (reformaté, partition supprimée) : on cherche les MFT NTFS restées sur le disque.
            # Bornée aux 64 premiers Go (où se trouve la MFT d'un volume NTFS), avec progression visible :
            # sans cela, un gros disque était relu en entier sans rien afficher avant la recherche par signature.
            fin = min(src.size, 64 << 30)
            job.say("Aucun système de fichiers lisible : recherche des MFT NTFS perdues (%s)…" % human(fin), "INFO", "MFT")
            job.size, job.pos = fin, 0

            def avance(p, t):
                job.pos = p
                job.message = "Recherche des MFT NTFS perdues : %d %%" % (100 * p // max(1, t))
            lost = fs_undelete.find_lost_ntfs(src, stop=job.should_stop, progress=avance, fin=fin)
            for k, (start, cs, mft, rs) in enumerate(lost, 1):
                job.say("MFT NTFS retrouvée : volume à l'octet %d, clusters de %d octets" % (start, cs), "OK", "MFT")
                vols.append((start, "ntfs_retrouve%d" % k, (cs, mft, rs)))
        out = fs_undelete.recover(src, vols, base, include_live=include_live, stop=job.should_stop,
                                  on_file=on_file, log=lambda msg: job.say(msg, "INFO", "UNDEL"), kinds=kinds)
        job.message = ""
        return len(out)
    finally:
        src.close()


def run_scan(cfg, job):
    owner = cfg.get("owner")
    job.cfg = dict(cfg)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_root = None
    source = cfg["source"]
    hashdb = set()
    try:
        os.makedirs(cfg["out"], exist_ok=True)
        out_root = tempfile.mkdtemp(prefix="mosaik-" + stamp + "-", dir=os.path.abspath(cfg["out"]))
        job.out_dir = out_root
        if cfg.get("hashdb"):
            hashdb = load_hashdb(os.path.expanduser(cfg["hashdb"]))
            job.say("Base de hachages chargée : %d empreintes" % len(hashdb))
        job.hashdb = hashdb
        container = source.lower().endswith(CONTAINER_EXT)
        if container:
            if not shutil.which("img_cat"):
                raise RuntimeError("Les images E01 / VHD / VMDK / AFF nécessitent The Sleuth Kit (%s)." % tsk_install_hint())
            cfg["clone"] = False
        if not WEB and not WINDOWS and source.startswith("/dev/"):
            health = smart_health(source)
            if health and health["warnings"]:
                job.say("SMART : %s — %s" % (" ; ".join(health["warnings"]),
                        "clonage en cours, bonne décision" if cfg.get("clone")
                        else "cochez « Le disque est abîmé » pour ne le lire qu'une fois"), "WARN", "SMART")
            elif health:
                job.say("SMART : disque en bonne santé%s" % (
                    " (%s h de fonctionnement)" % health["hours"] if health.get("hours") else ""), "OK", "SMART")
        if cfg.get("clone"):
            job.phase = "clonage"
            img = os.path.join(out_root, "image-disque.img")
            st = shutil.disk_usage(out_root)
            _s = Source(source)
            src_size = _s.size
            _s.close()
            if st.free < src_size + 64 * 1024 * 1024:
                raise RuntimeError("Pas assez de place pour l'image : il faut %s, il reste %s"
                                   % (human(src_size), human(st.free)))
            job.started = time.time()
            # Réglages matériels (bloc 3 du tableau de bord), bornés.
            clone_image(source, img, job, retries=max(1, min(10, int(cfg.get("retries", 2)))),
                        scrape_budget=float(max(0, min(86400, int(cfg.get("scrape", 600))))),
                        chunk=max(4096, min(64 << 20, int(cfg.get("chunk", 1 << 20)))), reverse=bool(cfg.get("reverse")))
            if job.stop_flag:
                raise KeyboardInterrupt
            job.say("Image créée. Les fichiers seront extraits de l'image (le disque n'est plus sollicité).")
            job.step = ""
            source = img
            job.cells = [c if c == C_BAD else C_UNREAD for c in job.cells]

        zone = None
        if cfg.get("zone_debut") or cfg.get("zone_taille"):
            _s = Source(source)
            try:
                zone = zone_analyse(cfg, _s.size)
            finally:
                _s.close()
            job.say("Zone analysée : de l'octet %d à l'octet %d (%s)" % (zone[0], zone[1], human(zone[1] - zone[0])),
                    "INFO", "ZONE")
        if cfg.get("tsk", True) and not job.stop_flag and not WEB:
            job.phase = "noms"
            job.started = time.time()
            if tsk_available() and not cfg.get("native") and not source.lower().endswith(".gz") \
                    and not apple_native(source) and not zone:
                job.say("The Sleuth Kit : recherche des fichiers avec leur nom d'origine")
                inclure_existants = bool(cfg.get("include_live"))
                n = tsk_recover(source, out_root, job, hashdb, include_live=inclure_existants)
                if not container:      # The Sleuth Kit ne lit ni XFS ni Btrfs : le moteur intégré prend le relais
                    try:
                        n += native_recover(source, out_root, job, hashdb, inclure_existants,
                                            kinds=("XFS", "Btrfs"))
                    except (OSError, ValueError) as exc:
                        job.say("Moteur intégré : %s" % exc, "WARN", "UNDEL")
            else:
                job.say("Moteur intégré : recherche des fichiers supprimés avec leur nom (FAT, exFAT, NTFS, ext2/3/4, XFS, Btrfs, F2FS, JFS, HFS, HFS+, MFS, APFS)", "INFO", "UNDEL")
                n = native_recover(source, out_root, job, hashdb, bool(cfg.get("include_live")), zone=zone)
            job.say("%d fichier(s) récupéré(s) avec leur nom d'origine" % n)
        if container and cfg.get("carve", True) and not job.stop_flag:
            raw = os.path.join(out_root, "image-brute.img")
            job.say("Conversion de l'image %s en image brute pour la recherche par signature…" % os.path.basename(source))
            with open(raw, "wb") as fh:
                subprocess.run(["img_cat", source], stdout=fh, stderr=subprocess.DEVNULL)
            source = raw
        if not cfg.get("carve", True) or job.stop_flag:
            write_report(out_root, job)
            chown_tree(out_root, owner)
            job.phase = "arrete" if job.stop_flag else "termine"
            job.pos = job.size
            return
        job.phase = "analyse"
        src = Source(source, on_bad=lambda o, n: job.mark(o, n, C_BAD))
        debut, fin = zone or (0, src.size)
        job.size, job.pos, job.started = src.size, debut, time.time()
        for avis in detecter_chiffre(src):
            job.say(avis, "WARN", "CRYPT")
        families = set(cfg.get("types") or FAMILIES.keys())
        gaps = GapSearch(cluster=int(cfg.get("cluster", 4096)),
                         max_gap_clusters=int(cfg.get("max_gap", 1024)))
        carv = Carvers(src, gaps, stop=job.should_stop)
        min_size = int(cfg.get("min_size", 2048))
        aligned = cfg.get("aligned", True)
        sigs = [s for s in SIGNATURES if s[2] in families]
        # recherche alignée : signatures rangées par (décalage, 2 premiers octets) ; l'ordre de SIGNATURES
        # donne la priorité (carveurs dédiés d'abord) quand plusieurs familles reconnaissent la même position.
        # En recherche non alignée, les familles de la table generiques restent cherchées en début de secteur
        # (un fichier commence au début d'un cluster) : des centaines de signatures ralentiraient trop.
        groupes = {}
        for rang, (prefix, rel, fam) in enumerate(sigs):
            if not aligned and fam not in ALIGNEES:
                continue
            table, d = groupes.setdefault(rel, (bytearray(256), {}))
            table[prefix[0]] = 1
            d.setdefault(prefix[:2], []).append((prefix, rang, fam))
        groupes = [(rel, bytes(t), d) for rel, (t, d) in sorted(groupes.items())]
        libres = [(prefix, rel, rang, fam) for rang, (prefix, rel, fam) in enumerate(sigs) if fam not in ALIGNEES]
        job.say("Analyse de %s (%s) — %d formats recherchés" % (source, human(src.size), len(families)))
        skip_until = 0
        pos = debut
        seen, essais = set(), set()      # positions déjà récupérées, essais (position, famille) déjà faits
        # Lecture anticipée : le bloc suivant est lu pendant l'analyse du bloc courant
        def fetch(p):
            return src._raw(p, min(SCAN_CHUNK, fin - p)) if p < fin else b""

        class _Now:                          # navigateur : pas de fil d'exécution
            def __init__(self, v): self.v = v
            def result(self): return self.v

        if WEB:
            pool = None
            submit = lambda p: _Now(fetch(p))
        else:
            from concurrent.futures import ThreadPoolExecutor
            pool = ThreadPoolExecutor(max_workers=1)
            submit = lambda p: pool.submit(fetch, p)
        fut = submit(pos)
        while pos < fin and not job.should_stop():
            if job.on_tick:
                job.on_tick()
            cur = fut.result()
            if not cur:
                break
            main = len(cur)
            src.prime(pos, cur)               # les carveurs relisent ces zones : depuis la mémoire
            fut = submit(pos + main)
            if not cur.strip(b"\0"):          # zone vide : rien à chercher
                job.mark(pos, main, C_EMPTY)
                pos += main
                job.pos = pos
                continue
            job.mark(pos, main, C_DATA)
            cands = []
            blk = cur
            start = (-pos) % SECTOR
            for rel, table, d in groupes:
                # un octet par secteur (au décalage rel), marqué s'il peut commencer une signature
                marks = blk[start + rel:main + rel:SECTOR].translate(table)
                k = marks.find(1)
                while k != -1:
                    i = start + k * SECTOR
                    for prefix, rang, fam in d.get(blk[i + rel:i + rel + 2], ()):
                        if blk.startswith(prefix, i + rel):
                            cands.append((pos + i, rang, fam))
                    k = marks.find(1, k + 1)
            if not aligned:
                blk = cur + src._raw(pos + main, 64) if pos + main < src.size else cur
                for prefix, rel, rang, fam in libres:
                    i = blk.find(prefix)
                    while i != -1 and i < main + rel:
                        if i - rel >= 0:
                            cands.append((pos + i - rel, rang, fam))
                        i = blk.find(prefix, i + 1)
            cands.sort()
            for off, _rang, fam in cands:
                if job.stop_flag:
                    break
                if off < skip_until or off in seen or (off, fam) in essais:
                    continue
                essais.add((off, fam))
                try:
                    res = getattr(carv, fam)(off)
                except Exception:
                    res = None
                if not res or res.size < min_size:
                    continue
                seen.add(off)
                save_file(res, off, src, out_root, job, cfg.get("dedup", True))
                f0 = res.frags[0]
                if res.status == "complet" and len(res.frags) == 1:
                    skip_until = max(skip_until, f0[0] + f0[1])
                elif res.status == "reconstruit":
                    skip_until = max(skip_until, f0[0] + f0[1])
            if len(seen) > 100000:
                seen = set(x for x in seen if x >= pos)
            if len(essais) > 100000:
                essais = set(x for x in essais if x[0] >= pos)
            pos += main
            job.pos = pos
        if pool:
            pool.shutdown(wait=True)
        job.bad = max(job.bad, src.bad_sectors)
        src.close()
        write_report(out_root, job)
        chown_tree(out_root, owner)
        if job.stop_flag:
            job.phase = "arrete"
            job.say("Analyse arrêtée. %d fichier(s) déjà récupéré(s)." % len(job.files))
        else:
            job.phase = "termine"
            job.pos = job.size
            job.say("Terminé : %d fichier(s) récupéré(s)%s" % (len(job.files), "" if WEB else " dans " + out_root))
    except KeyboardInterrupt:
        job.phase = "arrete"
        if out_root:
            chown_tree(out_root, owner)
    except Exception as e:
        job.phase = "erreur"
        job.message = str(e)
        job.say("Erreur : %s" % e)
        if out_root:
            chown_tree(out_root, owner)
    finally:
        job.running = False


def save_file(res, off, src, out_root, job, dedup=True):
    cat, state = CATEGORY.get(res.ext, ("Autres", C_DATA))
    folder = os.path.join(out_root, cat, res.ext.upper())
    os.makedirs(folder, exist_ok=True)
    suffix = {"complet": "", "reconstruit": "_reconstruit", "partiel": "_partiel"}[res.status]
    name = "%s_%012x%s.%s" % (res.ext, off, suffix, res.ext)
    path = os.path.join(folder, name)
    with open(path, "wb") as f:
        for a, ln in res.frags:
            p = a
            while p < a + ln:
                n = min(4 * 1024 * 1024, a + ln - p)
                f.write(src.read(p, n))
                p += n
        if res.tail:
            f.write(res.tail)
        for at, data in res.patches:
            f.seek(at)
            f.write(data)
    for a, ln in res.frags:
        job.mark(a, ln, C_FRAG if len(res.frags) > 1 else state)
    md5, sha = file_hashes(path)
    if dedup and sha in job.hashes:
        os.remove(path)
        for d in (folder, os.path.dirname(folder)):     # dossier resté vide
            try:
                os.rmdir(d)
            except OSError:
                break
        with job.lock:
            job.dups += 1
        job.say("Doublon écarté : %s identique à %s" % (name, job.hashes[sha]), "DUP")
        return
    job.hashes[sha] = name
    known = md5 in job.hashdb or sha in job.hashdb
    with job.lock:
        job.counts[cat] = job.counts.get(cat, 0) + 1
        job.files.append({
            "id": len(job.files), "name": name, "cat": cat, "ext": res.ext,
            "size": res.size, "status": res.status, "frags": len(res.frags),
            "offset": off, "note": res.note, "path": path,
            "cell": int(off * MAP_CELLS // max(1, job.size)),
            "md5": md5, "sha256": sha, "known": known, "origin": "",
        })
    if len(res.frags) > 1:
        job.say("Recollé : %s (%d fragments)" % (name, len(res.frags)))
    if job.on_file:
        job.on_file(job.files[-1])


def write_report(out_root, job):
    with open(os.path.join(out_root, "rapport.csv"), "w", encoding="utf-8") as f:
        f.write("fichier;chemin_origine;type;taille;etat;fragments;position_sur_disque;md5;sha256;connu_base_hachage;dossier\n")
        for x in job.files:
            f.write('"%s";"%s";%s;%d;%s;%d;%d;%s;%s;%s;"%s"\n' % (
                x["name"].replace('"', "'"), x.get("origin", "").replace('"', "'"), x["ext"], x["size"],
                x["status"], x["frags"], x["offset"], x.get("md5", ""), x.get("sha256", ""),
                "oui" if x.get("known") else "non", os.path.dirname(x["path"])))
    with open(os.path.join(out_root, "LISEZMOI.txt"), "w", encoding="utf-8") as f:
        f.write("Récupération réalisée avec %s %s (Pixel's ASBL)\n" % (APP, VERSION))
        f.write("Source : %s\nDate : %s\nFichiers : %d\n\n" % (job.source, datetime.datetime.now(), len(job.files)))
        f.write("États :\n  complet      = fichier retrouvé en un seul morceau, vérifié\n"
                "  reconstruit  = fichier fragmenté, morceaux recollés (à vérifier en l'ouvrant)\n"
                "  partiel      = une partie manque ; le début du fichier est souvent utilisable\n\n"
                "Dossier « Noms d'origine » : fichiers supprimés retrouvés avec leur nom et leur dossier\n"
                "  (via The Sleuth Kit). chronologie.csv : activité des fichiers, à ouvrir dans un tableur.\n"
                "Autres dossiers : fichiers retrouvés par signature ; le nom indique le type et la position.\n"
                "rapport.csv contient les empreintes MD5/SHA-256 de chaque fichier.\n")
