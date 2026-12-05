"""Aiguillage universel des systèmes de fichiers : choisit la meilleure façon d'accéder à une source.

Chaîne de stratégies (chaque étape écrit une ligne de journal) :
  0) volume chiffré → déverrouillage en lecture seule, sinon « verrouille » (le pipeline continue) ;
  1) dossier → utilisé tel quel ;
  2) montage en lecture seule (turbo.mounter) si Linux sait monter ce système ;
  3) extraction en espace utilisateur : tsk_recover puis 7z ;
  4) repli « secteurs » : lecture brute + recherche de signatures par l'appelant.
Inclut un petit lecteur pur Python des images de disquettes Commodore 1541 (.d64).
"""
import os
import shutil
import subprocess

from . import crypto_lock, mounter

MODULE = "FS"


def _fs(label, family, mount, extractors, fsck):
    return {"label": label, "family": family, "mount": mount, "extractors": extractors, "fsck": fsck}


FS_TABLE = {
    "ext2": _fs("Linux ext2", "standard", True, ["tsk", "7z"], "e2fsck"),
    "ext3": _fs("Linux ext3", "standard", True, ["tsk", "7z"], "e2fsck"),
    "ext4": _fs("Linux ext4", "standard", True, ["tsk", "7z"], "e2fsck"),
    "vfat": _fs("FAT (clé USB, carte mémoire)", "standard", True, ["tsk", "7z"], "fsck.vfat"),
    "fat16": _fs("FAT16", "standard", True, ["tsk", "7z"], "fsck.vfat"),
    "fat32": _fs("FAT32", "standard", True, ["tsk", "7z"], "fsck.vfat"),
    "exfat": _fs("exFAT", "standard", True, ["tsk"], "fsck.exfat"),
    "ntfs": _fs("Windows NTFS", "standard", True, ["tsk", "7z"], "ntfsfix"),
    "hfs": _fs("Mac HFS (ancien)", "exotique", True, ["tsk", "7z"], "fsck.hfs"),
    "mfs": _fs("Mac MFS (disquette de 1984)", "exotique", False, [], None),
    "hfsplus": _fs("Mac HFS+", "standard", True, ["tsk", "7z"], "fsck.hfsplus"),
    "apfs": _fs("Mac APFS", "standard", False, ["tsk", "7z"], None),
    "btrfs": _fs("Linux Btrfs", "standard", True, ["btrfs"], "btrfs"),
    "jfs": _fs("IBM JFS", "exotique", True, [], "fsck.jfs"),
    "xfs": _fs("Linux XFS", "standard", True, ["7z"], "xfs_repair"),
    "swap": _fs("Espace d'échange (aucun fichier)", "standard", False, [], None),
    "reiserfs": _fs("ReiserFS", "exotique", True, [], "reiserfsck"),
    "befs": _fs("BeOS / Haiku BFS", "exotique", True, [], None),
    "ufs": _fs("Unix UFS (BSD)", "exotique", True, ["tsk"], "fsck.ufs"),
    "iso9660": _fs("CD / DVD ISO 9660", "standard", True, ["tsk", "7z"], None),
    "udf": _fs("DVD / Blu-ray UDF", "standard", True, ["7z"], None),
    "squashfs": _fs("SquashFS (compressé)", "exotique", True, ["7z"], None),
    "f2fs": _fs("F2FS (mémoire flash)", "exotique", True, [], "fsck.f2fs"),
    "zfs_member": _fs("Membre de pool ZFS", "exotique", False, [], None),
    "minix": _fs("Minix", "exotique", True, [], "fsck.minix"),
    "affs": _fs("Amiga FFS / OFS", "exotique", True, [], None),
    "yaffs2": _fs("YAFFS2 (mémoire flash ancienne)", "exotique", False, ["tsk"], None),
    "c64": _fs("Disquette Commodore 64 (.d64)", "exotique", False, ["d64"], None),
}

NO_FILES = ("swap",)


def _run(cmd, timeout=4 * 3600, input_text=None):
    """Lance une commande sans shell. Renvoie (code_retour, sortie, erreurs)."""
    try:
        p = subprocess.run(cmd, input=input_text, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, errors="replace", timeout=timeout)
        return p.returncode, p.stdout or "", p.stderr or ""
    except FileNotFoundError:
        return 127, "", "commande introuvable : %s" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "", "délai dépassé (%ss) : %s" % (timeout, cmd[0])
    except OSError as e:
        return 126, "", str(e)


def _which(name):
    return shutil.which(name)


def _log(logger, status, message, **m):
    if logger is not None:
        logger.log(status, MODULE, message, **m)


def _first_line(text):
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()[:200]
    return ""


def _count_files(path):
    n = 0
    for _, _, files in os.walk(path):
        n += len(files)
    return n


class AccessResult:
    """Résultat de l'accès à une source. cleanup() libère montages et déverrouillages (ordre inverse)."""

    def __init__(self, mode, path, fstype=None, details=None, cleanups=None):
        self.mode = mode
        self.path = path
        self.fstype = fstype
        self.details = details or {}
        self._cleanups = list(cleanups or [])

    @property
    def reason(self):
        return self.details.get("raison", "")

    def __repr__(self):
        return "AccessResult(mode=%r, path=%r, fstype=%r, details=%r)" % (
            self.mode, self.path, self.fstype, self.details)

    def cleanup(self):
        ok = True
        while self._cleanups:
            fn = self._cleanups.pop()
            try:
                if fn() is False:
                    ok = False
            except Exception:
                ok = False
        return ok


# ---------------------------------------------------------------- Commodore 1541 (.d64)

D64_SIZES = {174848: 35, 175531: 35, 196608: 40, 197376: 40}
D64_TYPES = {1: "seq", 2: "prg", 3: "usr"}
_WIN_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % i for i in range(1, 10)} | {"LPT%d" % i for i in range(1, 10)}


def _d64_sectors(track):
    return 21 if track <= 17 else 19 if track <= 24 else 18 if track <= 30 else 17


def _d64_offset(track, sector, tracks):
    if not 1 <= track <= tracks or not 0 <= sector < _d64_sectors(track):
        raise ValueError("piste/secteur hors limites : %d/%d" % (track, sector))
    return (sum(_d64_sectors(t) for t in range(1, track)) + sector) * 256


def _petscii(raw):
    out = []
    for b in raw.rstrip(b"\xa0"):
        if 0xC1 <= b <= 0xDA:
            b -= 0x80
        c = chr(b) if 0x20 <= b <= 0x7E else "_"
        out.append("_" if c in '/\\:*?"<>|' else c)
    return "".join(out).strip() or "SANS_NOM"


def _d64_chain(data, track, sector, tracks, problems=None):
    """Suit une chaîne piste/secteur ; renvoie les octets utiles.

    Piste/secteur hors limites : ValueError (rien d'utilisable). Chaîne qui boucle ou qui sort de
    l'image (image tronquée) : la lecture s'arrête, les octets déjà lus sont gardés et la raison
    est ajoutée à `problems`."""
    out, seen = bytearray(), set()
    note = problems.append if problems is not None else (lambda _m: None)
    first = True
    while track:
        if (track, sector) in seen:
            note("chaîne en boucle (piste %d, secteur %d)" % (track, sector))
            break
        seen.add((track, sector))
        try:
            off = _d64_offset(track, sector, tracks)
        except ValueError:
            if first:
                raise
            note("chaîne vers une piste/un secteur hors limites (%d/%d)" % (track, sector))
            break
        first = False
        blk = data[off:off + 256]
        if len(blk) < 256:
            note("image tronquée (piste %d, secteur %d)" % (track, sector))
            out += blk[2:]
            break
        track, sector = blk[0], blk[1]
        out += blk[2:sector + 1] if track == 0 else blk[2:256]
    return bytes(out)


def is_d64(path):
    return path.lower().endswith(".d64") and os.path.isfile(path) and os.path.getsize(path) in D64_SIZES


def d64_list(path, problems=None):
    """Liste les fichiers d'une image .d64 : nom, type, piste, secteur, blocs.
    Un répertoire abîmé (chaîne en boucle, hors limites, image tronquée) n'arrête pas la liste :
    les entrées déjà lues sont gardées et la raison est ajoutée à `problems`."""
    with open(path, "rb") as f:
        data = f.read(1 << 20)                      # une disquette fait moins de 200 Kio
    tracks = D64_SIZES.get(len(data), 35)
    entries, seen = [], set()
    note = problems.append if problems is not None else (lambda _m: None)
    t, s = 18, 1
    while t:
        if (t, s) in seen:
            note("répertoire en boucle (piste %d, secteur %d)" % (t, s))
            break
        seen.add((t, s))
        try:
            off = _d64_offset(t, s, tracks)
        except ValueError as exc:
            note("répertoire : %s" % exc)
            break
        blk = data[off:off + 256]
        if len(blk) < 256:
            note("répertoire hors de l'image (image tronquée)")
            break
        for i in range(8):
            e = blk[i * 32:(i + 1) * 32]
            ftype = e[2] & 0x07
            if ftype in D64_TYPES and e[2] & 0x80:
                entries.append({"name": _petscii(e[5:21]), "type": D64_TYPES[ftype], "track": e[3],
                                "sector": e[4], "blocks": e[30] | (e[31] << 8)})
        t, s = blk[0], blk[1]
    return entries


def d64_extract(path, dest, logger=None):
    """Extrait les fichiers PRG/SEQ/USR d'une image .d64 vers dest. Renvoie les chemins écrits."""
    with open(path, "rb") as f:
        data = f.read(1 << 20)
    tracks = D64_SIZES.get(len(data), 35)
    os.makedirs(dest, exist_ok=True)
    written, names = [], set()
    dir_problems = []
    entries = d64_list(path, dir_problems)
    for p in dir_problems:
        _log(logger, "WARN", "répertoire C64 abîmé : entrées suivantes ignorées", source=path, raison=p)
    bad, first_bad = 0, []
    for e in entries:
        problems = []
        try:
            content = _d64_chain(data, e["track"], e["sector"], tracks, problems)
        except ValueError as exc:
            bad += 1
            if len(first_bad) < 5:
                first_bad.append(e["name"])
            if bad == 1:
                _log(logger, "WARN", "fichier C64 illisible", nom=e["name"], erreur=exc)
            continue
        if problems:
            _log(logger, "WARN", "fichier C64 partiel", nom=e["name"], raison=problems[0])
        stem = e["name"]
        if stem.upper() in _WIN_RESERVED or stem.strip(". ") == "":
            stem = "_" + stem                       # CON, NUL, « .. » : noms refusés par Windows
        base = "%s.%s" % (stem, e["type"])
        name, n = base, 1
        while name.lower() in names:
            n += 1
            name = "%s_%d.%s" % (stem, n, e["type"])
        names.add(name.lower())
        out = os.path.join(dest, name)
        try:
            with open(out, "wb") as f:
                f.write(content)
        except OSError as exc:
            _log(logger, "WARN", "fichier C64 non écrit", nom=name, erreur=exc)
            continue
        written.append(out)
    if bad > 1:
        _log(logger, "WARN", "%d fichiers C64 illisibles (premiers : %s)" % (bad, ", ".join(first_bad)), source=path)
    _log(logger, "OK", "disquette C64 extraite", source=path, fichiers=len(written))
    return written


# ---------------------------------------------------------------- extraction espace utilisateur

def _extract_tsk(source, dest, sector_offset, include_deleted):
    exe = _which("tsk_recover")
    if not exe:
        return False, "tsk_recover absent"
    cmd = [exe, "-e" if include_deleted else "-a"]
    if sector_offset:
        cmd += ["-o", str(int(sector_offset))]
    cmd += [source, dest]
    rc, _, err = _run(cmd)
    if rc != 0:
        return False, "tsk_recover a échoué : " + (_first_line(err) or "code %d" % rc)
    return True, ""


def _extract_7z(source, dest):
    exe = _which("7z") or _which("7za") or _which("7zz")
    if not exe:
        return False, "7z absent"
    rc, _, err = _run([exe, "x", "-y", "-o" + dest, source])
    if rc != 0:
        return False, "7z a échoué : " + (_first_line(err) or "code %d" % rc)
    return True, ""


def _extract_btrfs(source, dest, sector_offset, include_deleted):
    """Lecteur Btrfs intégré (Python pur, lecture seule) : fichiers actuels, et supprimés si demandé."""
    from turbo import fs_undelete
    from turbo.partitions import FileReader
    try:
        rd = FileReader(source)
    except OSError as exc:
        return False, "lecture impossible : %s" % exc
    try:
        vol = fs_undelete.open_volume(rd, int(sector_offset or 0) * 512)
        if vol is None or vol.kind != "Btrfs":
            return False, "volume Btrfs illisible"
        fs_undelete.recover(rd, [(int(sector_offset or 0) * 512, "btrfs")], dest, include_live=True, kinds=("Btrfs",))
    except (OSError, ValueError) as exc:
        return False, "lecteur Btrfs : %s" % exc
    finally:
        rd.close()
    return True, ""


def _step_extract(source, work_dir, fstype, entry, sector_offset, include_deleted, logger):
    dest = os.path.join(work_dir, "extraction")
    os.makedirs(dest, exist_ok=True)
    extractors = entry["extractors"] if entry else ["tsk", "7z"]
    for name in extractors:
        if name == "tsk":
            ok, why = _extract_tsk(source, dest, sector_offset, include_deleted)
        elif name == "7z":
            ok, why = _extract_7z(source, dest)
        elif name == "btrfs":
            ok, why = _extract_btrfs(source, dest, sector_offset, include_deleted)
        else:
            continue
        n = _count_files(dest) if ok else 0
        if ok and n:
            _log(logger, "OK", "fichiers extraits sans montage", source=source, outil=name, fichiers=n,
                 dossier=dest)
            return AccessResult("extraction", dest, fstype, {"outil": name, "fichiers": n})
        _log(logger, "WARN", "extraction impossible", source=source, outil=name,
             raison=why or "aucun fichier extrait")
    return None


# ---------------------------------------------------------------- aiguillage

def access(source, work_dir, fstype=None, prefer="mount", logger=None, key=None, keyfile=None,
           include_deleted=False, sector_offset=None, recovery_key=None):
    """Donne accès en lecture seule au contenu d'une source. Renvoie un AccessResult.

    prefer : 'mount' (montage d'abord) ou 'extraction' (extraction en espace utilisateur d'abord).
    """
    cleanups = []

    def result(mode, path, fs, **details):
        return AccessResult(mode, path, fs, details, cleanups)

    # 1) dossier
    if os.path.isdir(source):
        _log(logger, "OK", "dossier lu directement", source=source)
        return result("dossier", source, fstype)

    # Disquette Commodore 64
    if fstype == "c64" or is_d64(source):
        dest = os.path.join(work_dir, "extraction")
        try:
            files = d64_extract(source, dest, logger)
            return result("extraction", dest, "c64", outil="d64", fichiers=len(files))
        except (OSError, ValueError, IndexError) as exc:
            _log(logger, "WARN", "lecture .d64 impossible, repli secteurs", source=source, erreur=exc)
            return result("secteurs", source, "c64", raison="image .d64 illisible")

    # 0) chiffrement
    target = source
    kind = crypto_lock.detect(source, logger=logger)
    if kind:
        un = crypto_lock.unlock_ro(source, kind, key=key, keyfile=keyfile, recovery_key=recovery_key,
                                   logger=logger)
        if not un.ok:
            _log(logger, "WARN", "source chiffrée non accessible, passage à la suivante", source=source,
                 type=kind, statut=un.status)
            return result("verrouille", None, None, chiffrement=kind, statut=un.status, raison=un.reason)
        cleanups.append(un.lock)
        target = un.mapped_path
        fstype = None
        _log(logger, "OK", "volume chiffré ouvert", source=source, type=kind, chemin=target)

    fstype = fstype or mounter.probe_fstype(target)
    entry = FS_TABLE.get(fstype or "")
    if fstype in NO_FILES:
        _log(logger, "INFO", "espace d'échange ignoré : aucun fichier à récupérer", source=source)
        return result("ignore", None, fstype, raison="espace d'échange (swap)")

    def step_mount():
        if entry is not None and not entry["mount"]:
            _log(logger, "INFO", "montage natif impossible pour ce système", source=source, fs=fstype)
            return None
        mr = mounter.mount_ro(target, fstype=fstype, logger=logger)
        if mr.ok:
            cleanups.append(mr.cleanup)
            _log(logger, "OK", "accès par montage lecture seule", source=source, point=mr.path,
                 methode=mr.method)
            return result("montage", mr.path, mr.fstype or fstype, methode=mr.method)
        if getattr(mr, "loop", None):
            cleanups.append(mr.cleanup)
        _log(logger, "WARN", "montage refusé, essai suivant", source=source, raison=mr.reason)
        return None

    def step_extract():
        r = _step_extract(target, work_dir, fstype, entry, sector_offset, include_deleted, logger)
        if r is not None:
            r._cleanups = list(cleanups)
        return r

    steps = [step_extract, step_mount] if prefer == "extraction" else [step_mount, step_extract]
    for step in steps:
        r = step()
        if r is not None:
            return r

    # 4) repli secteurs
    _log(logger, "WARN", "aucun accès structuré : lecture par secteurs", source=source,
         fs=fstype or "inconnu")
    return result("secteurs", target, fstype, raison="lecture brute + signatures")
