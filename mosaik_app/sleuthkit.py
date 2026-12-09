# -*- coding: utf-8 -*-
"""Intégration The Sleuth Kit (facultative) — https://www.sleuthkit.org
Partitions, systèmes de fichiers, fichiers supprimés avec leur nom d'origine,
flux NTFS, chronologie, images E01 / VHD / VMDK / AFF. Empreintes et bases de hachages."""

import datetime
import os
import re
import shutil
import subprocess

from .config import WINDOWS

# The Sleuth Kit livré dans Mosaik.exe (Windows) : utilisé en priorité, sans installation.


CONTAINER_EXT = (".e01", ".ex01", ".s01", ".l01", ".vhd", ".vhdx", ".vmdk", ".aff", ".afd", ".afm")


def tsk_tools():
    return {t: shutil.which(t) for t in ("mmls", "fsstat", "fls", "icat", "img_cat")}


def tsk_available():
    # The Sleuth Kit n'est plus utilisé d'office (fls.exe bloquait la récupération sous Windows) :
    # seulement si l'utilisateur le demande avec MOSAIK_TSK=1. Le moteur intégré fait le travail.
    if os.environ.get("MOSAIK_TSK") != "1":
        return False
    t = tsk_tools()
    return all(t[x] for x in ("mmls", "fsstat", "fls", "icat"))


def tsk_install_hint():
    if WINDOWS:
        return "téléchargez The Sleuth Kit pour Windows (sleuthkit.org) et ajoutez son dossier bin au PATH"
    ids = ""
    try:
        for line in open("/etc/os-release", encoding="utf-8"):
            if line.startswith(("ID=", "ID_LIKE=")):
                ids += " " + line.split("=", 1)[1].strip().strip('"').lower()
    except OSError:
        pass
    for keys, cmd in ((("fedora", "rhel", "centos"), "sudo dnf install sleuthkit"),
                      (("debian", "ubuntu", "mint"), "sudo apt install sleuthkit"),
                      (("arch", "manjaro", "endeavouros"), "sudo pacman -S sleuthkit"),
                      (("suse", "opensuse"), "sudo zypper install sleuthkit"),
                      (("gentoo",), "sudo emerge app-forensics/sleuthkit"),
                      (("void",), "sudo xbps-install sleuthkit"),
                      (("nixos",), "nix-env -iA nixpkgs.sleuthkit")):
        if any(k in ids for k in keys):
            return cmd
    return "installez le paquet « sleuthkit » de votre distribution"


def _run(cmd, timeout=600):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def tsk_partitions(src):
    """Partitions trouvées par mmls (DOS, GPT, BSD, Mac, Sun). [(début_secteur, taille, description)]"""
    rc, out, _ = _run(["mmls", src], 120)
    parts, unit = [], 512
    if rc == 0:
        m = re.search(r"Units are in (\d+)-byte sectors", out)
        if m:
            unit = int(m.group(1))
        for line in out.splitlines():
            m = re.match(r"^\s*\d+:\s+(\S+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(.*)$", line)
            if not m or m.group(1) in ("Meta", "-------"):
                continue
            parts.append((int(m.group(2)), int(m.group(4)), m.group(5).strip()))
    return parts, unit, out if rc == 0 else ""


def tsk_fstype(src, sector_off):
    rc, out, _ = _run(["fsstat", "-o", str(sector_off), src], 120)
    if rc != 0:
        return None, ""
    m = re.search(r"File System Type:\s*(.+)", out)
    return (m.group(1).strip() if m else "inconnu"), out


def _safe_rel(path):
    parts = []
    for p in path.replace("\\", "/").split("/"):
        p = p.replace("\x00", "").strip()
        if p in ("", ".", ".."):
            continue
        p = re.sub(r'[<>:"|?*\x01-\x1f]', "_", p)[:200].rstrip(" .") or "_"
        if p.split(".")[0].upper() in ("CON", "PRN", "AUX", "NUL") or re.match(r"^(COM|LPT)\d$", p.split(".")[0].upper()):
            p = "_" + p
        parts.append(p)
    return os.path.join(*parts) if parts else "sans_nom"


def tsk_recover(src, out_root, job, hashdb, include_live=False):
    """Retrouve les fichiers supprimés AVEC leur nom et dossier d'origine."""
    parts, unit, mmls_txt = tsk_partitions(src)
    candidates = [(p[0], p[2]) for p in parts] or [(0, "volume entier")]
    report = ["Mosaïk — analyse des partitions et systèmes de fichiers (The Sleuth Kit)", "", mmls_txt or "(pas de table de partitions : analyse du volume entier)", ""]
    timeline = []
    base = os.path.join(out_root, "Noms d'origine")
    n_ok = 0
    for idx, (start, desc) in enumerate(candidates):
        if job.stop_flag:
            break
        fstype, fsinfo = tsk_fstype(src, start)
        if not fstype:
            continue
        label = "partition%d_%s" % (idx + 1, re.sub(r"\W+", "_", fstype).strip("_"))
        job.say("Partition %d : %s (début secteur %d) — lecture des noms de fichiers…" % (idx + 1, fstype, start))
        report += ["── %s : %s ──" % (label, desc), fsinfo[:4000], ""]
        rc, body, err = _run(["fls", "-r", "-m", "/", "-o", str(start), src], 3600)
        if rc != 0 and not body:
            job.say("  fls a échoué : %s" % err.strip()[:200])
            continue
        selection = []
        for line in body.splitlines():
            f = line.split("|")
            if len(f) < 11:
                continue
            name = "|".join(f[1:-9])
            inode, mode, size = f[-9], f[-8], f[-5]
            times = f[-4:]   # atime, mtime, ctime, crtime
            is_del = name.endswith(" (deleted)")
            if name.endswith(" (deleted-realloc)"):
                continue
            clean = name[:-10] if is_del else name
            try:
                sz = int(size)
                at, mt, ct, bt = (int(x) for x in times)
            except ValueError:
                continue
            timeline.append((mt, at, ct, bt, sz, is_del, label, clean))
            # ext réinitialise la taille à la suppression, même pour un ancien fichier non vide.
            taille_fiable = sz > 0 or (sz == 0 and (not is_del or fstype.upper().startswith(("FAT", "EXFAT", "NTFS"))))
            if ((is_del or include_live) and mode.startswith("r/") and taille_fiable
                    and re.fullmatch(r"[1-9][0-9]*(?:-[0-9]+)*", inode)):
                selection.append((inode, clean, sz, at, mt, is_del))
        job.say("  %d fichier(s) avec nom sélectionné(s)" % len(selection))
        for i, (inode, path, sz, at, mt, is_del) in enumerate(selection):
            if job.stop_flag:
                break
            dest = os.path.join(base, label, _safe_rel(path))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.exists(dest):
                root, ext = os.path.splitext(dest)
                dest = "%s_%s%s" % (root, inode.replace("-", "_"), ext)
            cree = False
            try:
                with open(dest, "xb") as fh:
                    cree = True
                    cmd = ["icat"] + (["-r"] if is_del else []) + ["-o", str(start), src, inode]
                    resultat = subprocess.run(cmd, stdout=fh, stderr=subprocess.DEVNULL, timeout=3600)
            except subprocess.TimeoutExpired:
                resultat = None
            except OSError:
                if cree:
                    os.remove(dest)
                raise
            got = os.path.getsize(dest)
            extraction_ok = resultat is not None and resultat.returncode == 0
            if got == 0 and (sz != 0 or not extraction_ok):
                os.remove(dest)
                continue
            try:
                os.utime(dest, (at or mt, mt or at))
            except OSError:
                pass
            status = ("complet" if is_del else "intact") if got == sz and extraction_ok else "partiel"
            ext = os.path.splitext(dest)[1].lower().lstrip(".")
            md5, sha = file_hashes(dest)
            job.hashes.setdefault(sha, os.path.basename(dest))
            known = bool(hashdb) and (md5 in hashdb or sha in hashdb)
            with job.lock:
                job.counts["Noms d'origine"] = job.counts.get("Noms d'origine", 0) + 1
                job.files.append({"id": len(job.files), "name": os.path.basename(dest), "cat": "Noms d'origine",
                                  "ext": ext, "size": got, "status": status, "frags": 0, "offset": -1,
                                  "note": "%s:%s" % (label, path), "path": dest, "cell": -1,
                                  "md5": md5, "sha256": sha, "known": known, "origin": path})
            n_ok += 1
            job.message = "Extraction %d / %d (%s)" % (i + 1, len(selection), label)
    job.message = ""
    with open(os.path.join(out_root, "partitions.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(report))
    if timeline:
        timeline.sort()
        iso = lambda t: datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S") if t > 0 else ""
        with open(os.path.join(out_root, "chronologie.csv"), "w", encoding="utf-8") as fh:
            fh.write("modifie;acces;change;cree;taille;supprime;partition;chemin\n")
            for mt, at, ct, bt, sz, d, lab, pth in timeline:
                fh.write('%s;%s;%s;%s;%d;%s;%s;"%s"\n' % (iso(mt), iso(at), iso(ct), iso(bt), sz,
                                                          "oui" if d else "non", lab, pth.replace('"', "'")))
        job.say("Chronologie de %d fichiers enregistrée (chronologie.csv)" % len(timeline))
    return n_ok


def file_hashes(path):
    import hashlib
    m, s = hashlib.md5(), hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1024 * 1024), b""):
            m.update(b)
            s.update(b)
    return m.hexdigest(), s.hexdigest()


def load_hashdb(path):
    """Base de hachages : NSRL, HashKeeper, sortie de md5sum/sha256sum… (une empreinte par ligne)."""
    db = set()
    if not path:
        return db
    rx = re.compile(r"\b([0-9a-fA-F]{64}|[0-9a-fA-F]{40}|[0-9a-fA-F]{32})\b")
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            for h in rx.findall(line):
                db.add(h.lower())
    return db
