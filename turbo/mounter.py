"""Montage en lecture seule des sources : disques, partitions, images, LVM, partages réseau.

Règles :
- tout montage est en lecture seule (RO), sans rejeu de journal quand le système le permet ;
- aucune commande ne passe par un shell, chaque commande a un délai maximal ;
- aucun mot de passe sur la ligne de commande (fichier d'identifiants 0600 ou entrée standard) ;
- toutes les commandes externes passent par _run(), remplaçable dans les tests.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile

MODULE = "MONT"
IMAGE_EXTS = (".img", ".dd", ".raw", ".iso", ".bin")
SYS_DIRS = ("/sbin", "/usr/sbin", "/usr/local/sbin")

# Options de montage par système de fichiers : liste de tentatives (type, options), toujours RO.
MOUNT_OPTIONS = {
    "ext2": [("ext2", "ro,noload")],
    "ext3": [("ext3", "ro,noload")],
    "ext4": [("ext4", "ro,noload")],
    "xfs": [("xfs", "ro,norecovery")],
    "ntfs": [("ntfs3", "ro"), ("ntfs-3g", "ro")],
    "btrfs": [("btrfs", "ro")],
    "vfat": [("vfat", "ro")],
    "exfat": [("exfat", "ro")],
    "hfsplus": [("hfsplus", "ro")],
    "hfs": [("hfs", "ro")],
    "jfs": [("jfs", "ro")],
    "reiserfs": [("reiserfs", "ro")],
    "udf": [("udf", "ro")],
    "iso9660": [("iso9660", "ro")],
    "ufs": [("ufs", "ro,ufstype=ufs2"), ("ufs", "ro,ufstype=ufs1")],
    "f2fs": [("f2fs", "ro,norecovery")],
    "squashfs": [("squashfs", "ro")],
    "minix": [("minix", "ro")],
    "affs": [("affs", "ro")],
    "befs": [("befs", "ro")],
}


def _is_windows():
    return os.name == "nt"


def _run(cmd, timeout=60, input_text=None):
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
    """Cherche un outil dans le PATH puis dans les dossiers système (sbin)."""
    path = os.environ.get("PATH", "") + os.pathsep + os.pathsep.join(SYS_DIRS)
    return shutil.which(name, path=path)


def _log(logger, status, message, **m):
    if logger is not None:
        logger.log(status, MODULE, message, **m)


def _first_line(text):
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()[:200]
    return ""


def _flag(v):
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes")


class MountResult:
    """Résultat d'un montage. cleanup() démonte, détache la boucle et supprime le point de montage."""

    def __init__(self, ok, path=None, source=None, fstype=None, method=None, reason="",
                 loop=None, created_dir=False, fuse=False, partitions=None, logger=None):
        self.ok = ok
        self.path = path
        self.source = source
        self.fstype = fstype
        self.method = method
        self.reason = reason
        self.loop = loop
        self.partitions = partitions or []
        self._created_dir = created_dir
        self._fuse = fuse
        self._logger = logger
        self._mounted = bool(ok and method not in ("deja_monte",))
        self._done = False

    def __repr__(self):
        return "MountResult(ok=%r, path=%r, method=%r, fstype=%r, reason=%r)" % (
            self.ok, self.path, self.method, self.fstype, self.reason)

    def cleanup(self):
        """Libère les ressources dans l'ordre : démontage, détachement de la boucle, dossier."""
        if self._done or self.method == "deja_monte":
            self._done = True
            return True
        self._done = True
        ok = True
        if self._mounted and self.path:
            rc, _, err = (1, "", "")
            if self._fuse and _which("fusermount"):
                rc, _, err = _run(["fusermount", "-u", self.path], timeout=60)
            if rc != 0:
                rc, _, err = _run(["umount", self.path], timeout=60)
            if rc != 0:
                ok = False
                _log(self._logger, "WARN", "démontage impossible", point=self.path, erreur=_first_line(err))
        if self.loop:
            rc, _, err = _run(["losetup", "-d", self.loop], timeout=30)
            if rc != 0:
                ok = False
                _log(self._logger, "WARN", "détachement de la boucle impossible", boucle=self.loop,
                     erreur=_first_line(err))
        if self._created_dir and self.path and ok:
            try:
                os.rmdir(self.path)
            except OSError:
                pass
        _log(self._logger, "OK" if ok else "WARN", "source libérée" if ok else "libération partielle",
             source=self.source, point=self.path)
        return ok


def _fail(source, reason, logger=None, fstype=None, method=None):
    _log(logger, "ERR", "montage impossible : " + reason, source=source)
    return MountResult(False, None, source, fstype, method, reason)


# ---------------------------------------------------------------- détection

def _flatten(devs, out):
    for d in devs or []:
        out.append(d)
        _flatten(d.get("children"), out)
    return out


def detect_sources(logger=None):
    """Liste les périphériques blocs (disques, partitions, boucles, LVM, volumes chiffrés)."""
    if _is_windows():
        _log(logger, "INFO", "détection des disques non disponible sous Windows : choisir un dossier ou une image")
        return []
    rc, out, err = _run(["lsblk", "-J", "-b", "-o",
                         "NAME,PATH,SIZE,TYPE,FSTYPE,LABEL,UUID,MOUNTPOINT,RO,ROTA,TRAN,RM"], timeout=30)
    if rc != 0:
        _log(logger, "ERR", "lsblk a échoué", erreur=_first_line(err))
        return []
    try:
        devs = _flatten(json.loads(out).get("blockdevices"), [])
    except ValueError:
        _log(logger, "ERR", "sortie lsblk illisible")
        return []
    result = []
    for d in devs:
        path = d.get("path") or ("/dev/" + d.get("name", ""))
        try:
            size = int(d.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        fstype = d.get("fstype")
        if not fstype and d.get("type") in ("part", "loop", "lvm", "crypt", "disk"):
            fstype = _blkid_export(path).get("TYPE")
        result.append({
            "name": d.get("name"), "path": path, "size": size, "type": d.get("type"),
            "fstype": fstype, "label": d.get("label"), "uuid": d.get("uuid"),
            "mountpoint": d.get("mountpoint"), "ro": _flag(d.get("ro")),
            "rotational": _flag(d.get("rota")), "transport": d.get("tran"),
            "removable": _flag(d.get("rm")),
        })
    _log(logger, "OK", "%d sources détectées" % len(result),
         disques=sum(1 for r in result if r["type"] == "disk"))
    return result


def _blkid_export(path):
    rc, out, _ = _run(["blkid", "-o", "export", path], timeout=30)
    info = {}
    if rc == 0:
        for line in out.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                info[k.strip()] = v.strip()
    return info


def probe_fstype(path):
    """Type de système de fichiers d'un périphérique ou d'une image (None si inconnu)."""
    if _is_windows():
        return None
    rc, out, _ = _run(["blkid", "-o", "value", "-s", "TYPE", path], timeout=30)
    value = out.strip().splitlines()[0].strip() if rc == 0 and out.strip() else ""
    return value or None


def find_mountpoint(source):
    """Point de montage actuel d'une source, ou None."""
    rc, out, _ = _run(["findmnt", "-rn", "-o", "TARGET", "-S", source], timeout=15)
    if rc == 0 and out.strip():
        return out.strip().splitlines()[0].replace("\\x20", " ")
    return None


def list_partitions(loop_device):
    """Partitions d'un périphérique boucle (image disque partitionnée)."""
    rc, out, _ = _run(["lsblk", "-J", "-b", "-o", "NAME,PATH,SIZE,TYPE,FSTYPE,LABEL", loop_device], timeout=30)
    parts = []
    if rc != 0:
        return parts
    try:
        devs = _flatten(json.loads(out).get("blockdevices"), [])
    except ValueError:
        return parts
    for d in devs:
        if d.get("type") == "part":
            try:
                size = int(d.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            parts.append({"name": d.get("name"), "path": d.get("path") or "/dev/" + d.get("name", ""),
                          "size": size, "fstype": d.get("fstype"), "label": d.get("label")})
    return parts


def _existing_loop(image):
    rc, out, _ = _run(["losetup", "-j", image], timeout=15)
    if rc == 0:
        for line in out.splitlines():
            if ":" in line:
                return line.split(":", 1)[0].strip()
    return None


def _is_image(path):
    return os.path.isfile(path) or path.lower().endswith(IMAGE_EXTS)


# ---------------------------------------------------------------- montage local

def mount_ro(source, fstype=None, mountpoint=None, logger=None):
    """Monte une source en lecture seule. Images : boucle RO. Renvoie un MountResult."""
    if _is_windows():
        return _fail(source, "montage non disponible sous Windows", logger)
    if os.path.isdir(source):
        _log(logger, "OK", "dossier utilisé tel quel", source=source)
        return MountResult(True, source, source, fstype, "deja_monte", "dossier")

    loop = None
    device = source
    if _is_image(source) and not source.startswith("/dev/"):
        existing = _existing_loop(source)
        mp = find_mountpoint(existing) if existing else None
        if mp:
            _log(logger, "OK", "image déjà montée", source=source, point=mp)
            return MountResult(True, mp, source, fstype, "deja_monte", "déjà monté")
        if not _which("losetup"):
            return _fail(source, "outil losetup absent", logger)
        rc, out, err = _run(["losetup", "--find", "--show", "--read-only", "--partscan", source], timeout=60)
        if rc != 0 or not out.strip():
            return _fail(source, "boucle impossible : " + _first_line(err), logger, method="loop")
        loop = out.strip().splitlines()[0]
        device = loop
        _log(logger, "OK", "image attachée en boucle lecture seule", source=source, boucle=loop)
    else:
        mp = find_mountpoint(source)
        if mp:
            _log(logger, "OK", "source déjà montée", source=source, point=mp)
            return MountResult(True, mp, source, fstype, "deja_monte", "déjà monté")

    method = "loop" if loop else "mount"
    fstype = fstype or probe_fstype(device)
    if loop and not fstype:
        parts = list_partitions(loop)
        if parts:
            _log(logger, "INFO", "image partitionnée : monter chaque partition", boucle=loop,
                 partitions=len(parts))
            return MountResult(False, None, source, None, "loop", "image partitionnée",
                               loop=loop, partitions=parts, logger=logger)
    attempts = MOUNT_OPTIONS.get(fstype or "", [(None, "ro")])

    created = False
    if mountpoint is None:
        mountpoint = tempfile.mkdtemp(prefix="mosaik-ro-")
        created = True
    last_err = ""
    for fs, opts in attempts:
        cmd = ["mount"] + (["-t", fs] if fs else []) + ["-o", opts, device, mountpoint]
        rc, _, err = _run(cmd, timeout=120)
        if rc == 0:
            _log(logger, "OK", "%s monté en lecture seule" % source, fs=fs or fstype or "auto",
                 options=opts, point=mountpoint)
            return MountResult(True, mountpoint, source, fs or fstype, method, "monté",
                               loop=loop, created_dir=created, logger=logger)
        last_err = _first_line(err) or "code %d" % rc
        _log(logger, "WARN", "tentative de montage refusée", source=source, fs=fs or "auto", erreur=last_err)
    if created:
        try:
            os.rmdir(mountpoint)
        except OSError:
            pass
    if loop:
        _run(["losetup", "-d", loop], timeout=30)
    return _fail(source, "échec du montage : " + last_err, logger, fstype=fstype, method=method)


def activate_lvm(logger=None):
    """Active les volumes logiques LVM en lecture seule et renvoie leurs chemins."""
    if _is_windows():
        _log(logger, "INFO", "LVM non disponible sous Windows")
        return []
    if not _which("vgchange"):
        _log(logger, "INFO", "outils LVM absents : volumes logiques ignorés")
        return []
    _run(["vgscan", "--mknodes"], timeout=120)
    rc, _, err = _run(["vgchange", "-ay", "--readonly"], timeout=120)
    if rc != 0:
        _log(logger, "WARN", "activation LVM en lecture seule refusée, activation simple (aucune écriture faite)",
             erreur=_first_line(err))
        rc, _, err = _run(["vgchange", "-ay"], timeout=120)
        if rc != 0:
            _log(logger, "ERR", "activation LVM impossible", erreur=_first_line(err))
            return []
    rc, out, _ = _run(["lvs", "--noheadings", "-o", "lv_path"], timeout=60)
    paths = [l.strip() for l in out.splitlines() if l.strip()] if rc == 0 else []
    _log(logger, "OK", "%d volumes logiques actifs" % len(paths))
    return paths


# ---------------------------------------------------------------- partages réseau

def _parse_network(url):
    """Renvoie (protocole, cible, utilisateur_url, port) ou (None, raison, None, None)."""
    u = url.strip()
    m = re.match(r"^(?:smb|cifs)://([^/]+)/(.+)$", u, re.I) or re.match(r"^//([^/]+)/(.+)$", u)
    if m:
        host = m.group(1).split("@")[-1]
        user = m.group(1).split("@")[0] if "@" in m.group(1) else None
        return "cifs", "//%s/%s" % (host, m.group(2).rstrip("/")), user, None
    m = re.match(r"^nfs://([^/]+)(/.*)$", u, re.I)
    if m:
        return "nfs", "%s:%s" % (m.group(1), m.group(2)), None, None
    m = re.match(r"^sftp://(?:([^@/]+)@)?([^/:]+)(?::(\d+))?(/.*)?$", u, re.I)
    if m:
        user, host, port, path = m.group(1), m.group(2), m.group(3), m.group(4) or "/"
        return "sftp", "%s%s:%s" % (user + "@" if user else "", host, path), user, port
    if re.match(r"^[^/:@]+:/(?!/)", u):
        return "nfs", u, None, None
    return None, "adresse réseau non reconnue", None, None


def mount_network(url, user=None, password=None, logger=None):
    """Monte un partage réseau (SMB/CIFS, NFS, SFTP) en lecture seule."""
    if _is_windows():
        return _fail(url, "montage réseau non disponible sous Windows : ouvrir le partage dans l'Explorateur",
                     logger)
    proto, target, url_user, port = _parse_network(url)
    if proto is None:
        return _fail(url, target, logger)
    user = user or url_user
    tool = {"cifs": "mount.cifs", "nfs": "mount.nfs", "sftp": "sshfs"}[proto]
    if not _which(tool):
        paquet = {"cifs": "cifs-utils", "nfs": "nfs-common / nfs-utils", "sftp": "sshfs"}[proto]
        return _fail(url, "client %s absent (installer %s)" % (tool, paquet), logger, fstype=proto)

    mp = tempfile.mkdtemp(prefix="mosaik-ro-")
    rc, err, opts = 1, "", ""
    fuse = False
    if proto == "cifs":
        cred = None
        try:
            if user or password:
                fd, cred = tempfile.mkstemp(prefix="mosaik-cred-")
                os.chmod(cred, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    name, domain = user or "", None
                    for sep in ("\\", "/"):
                        if sep in name:
                            domain, name = name.split(sep, 1)
                            break
                    f.write("username=%s\npassword=%s\n" % (name, password or ""))
                    if domain:
                        f.write("domain=%s\n" % domain)
                auth = "credentials=" + cred
            else:
                auth = "guest"
            for vers in ("3.0", "2.1", "1.0"):
                opts = "ro,vers=%s,%s" % (vers, auth)
                rc, _, err = _run(["mount", "-t", "cifs", "-o", opts, target, mp], timeout=90)
                if rc == 0:
                    break
                _log(logger, "WARN", "partage SMB refusé", cible=target, version=vers, erreur=_first_line(err))
        finally:
            if cred and os.path.exists(cred):
                os.remove(cred)
    elif proto == "nfs":
        opts = "ro,soft,timeo=100"
        rc, _, err = _run(["mount", "-t", "nfs", "-o", opts, target, mp], timeout=90)
    else:
        fuse = True
        opts = "ro,reconnect"
        cmd = ["sshfs", target, mp, "-o", opts]
        if port:
            cmd += ["-p", port]
        if password:
            cmd += ["-o", "password_stdin"]
        rc, _, err = _run(cmd, timeout=90, input_text=(password + "\n") if password else None)

    if rc != 0:
        try:
            os.rmdir(mp)
        except OSError:
            pass
        return _fail(url, "partage inaccessible : " + (_first_line(err) or "code %d" % rc), logger, fstype=proto)
    _log(logger, "OK", "partage réseau monté en lecture seule", cible=target, protocole=proto, point=mp)
    return MountResult(True, mp, url, proto, "reseau", "monté", created_dir=True, fuse=fuse, logger=logger)
