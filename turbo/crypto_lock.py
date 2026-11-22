"""Détection et déverrouillage en lecture seule des volumes chiffrés (LUKS, BitLocker, VeraCrypt).

Principes :
- jamais bloquant : sans clé, le volume est signalé « LOCKED » et le pipeline continue ;
- ouverture toujours en lecture seule (--readonly, dislocker -r) ;
- la phrase secrète passe par l'entrée standard, jamais par la ligne de commande
  (seule exception documentée : dislocker en dernier recours, voir _unlock_dislocker) ;
- toutes les commandes externes passent par _run(), remplaçable dans les tests.
"""
import os
import re
import secrets
import shutil
import subprocess
import tempfile

MODULE = "CRYPT"
LUKS_MAGIC = b"LUKS\xba\xbe"
BITLOCKER_MAGIC = b"-FVE-FS-"  # à l'octet 3 du secteur de démarrage

DEVERROUILLE = "DEVERROUILLE"
LOCKED = "LOCKED"
ENCRYPTED = "ENCRYPTED"
INDISPONIBLE = "INDISPONIBLE"
SYS_DIRS = ("/sbin", "/usr/sbin", "/usr/local/sbin")


def _is_windows():
    return os.name == "nt"


def _run(cmd, timeout=120, input_text=None):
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


def _is_drive_letter(source):
    return bool(re.match(r"^[A-Za-z]:\\?$", source or ""))


class UnlockResult:
    """Résultat d'un déverrouillage. lock() referme le volume (cryptsetup close / démontage dislocker)."""

    def __init__(self, ok, mapped_path=None, name=None, kind=None, status=LOCKED, reason="",
                 source=None, dislocker_dir=None, logger=None):
        self.ok = ok
        self.mapped_path = mapped_path
        self.name = name
        self.kind = kind
        self.status = status
        self.reason = reason
        self.source = source
        self._dislocker_dir = dislocker_dir
        self._logger = logger
        self._open = bool(ok and (name or dislocker_dir))

    def __repr__(self):
        return "UnlockResult(ok=%r, status=%r, kind=%r, mapped_path=%r, reason=%r)" % (
            self.ok, self.status, self.kind, self.mapped_path, self.reason)

    def lock(self):
        """Referme le volume déverrouillé (sans effet s'il n'a pas été ouvert ici)."""
        if not self._open:
            return True
        self._open = False
        if self._dislocker_dir:
            rc, _, err = _run(["umount", self._dislocker_dir], timeout=60)
            if rc != 0 and _which("fusermount"):
                rc, _, err = _run(["fusermount", "-u", self._dislocker_dir], timeout=60)
            if rc == 0:
                try:
                    os.rmdir(self._dislocker_dir)
                except OSError:
                    pass
        else:
            rc, _, err = _run(["cryptsetup", "close", self.name], timeout=60)
        if rc == 0:
            _log(self._logger, "OK", "volume chiffré refermé", source=self.source, nom=self.name)
            return True
        _log(self._logger, "WARN", "fermeture du volume impossible", source=self.source, nom=self.name,
             erreur=_first_line(err))
        return False


# ---------------------------------------------------------------- détection

def _read_head(source, n=16):
    try:
        with open(source, "rb") as f:
            return f.read(n)
    except (OSError, ValueError):
        return b""


def detect(source, logger=None, try_veracrypt=False):
    """Renvoie 'LUKS', 'BitLocker', 'VeraCrypt?' (seulement si try_veracrypt) ou None."""
    if _is_windows() and _is_drive_letter(source):
        status, _ = windows_bitlocker_status(source)
        return "BitLocker" if status in (LOCKED, DEVERROUILLE) else None
    fstype = None
    if not _is_windows() and _which("blkid"):
        rc, out, _ = _run(["blkid", "-o", "value", "-s", "TYPE", source], timeout=30)
        fstype = out.strip() if rc == 0 and out.strip() else None
    kind = None
    if fstype == "crypto_LUKS":
        kind = "LUKS"
    elif fstype and fstype.lower() == "bitlocker":
        kind = "BitLocker"
    else:
        head = _read_head(source)
        if head.startswith(LUKS_MAGIC):
            kind = "LUKS"
        elif head[3:11] == BITLOCKER_MAGIC:
            kind = "BitLocker"
        elif try_veracrypt and not fstype:
            # VeraCrypt n'a aucune signature : simple hypothèse sur une zone sans système reconnu.
            kind = "VeraCrypt?"
    if kind:
        _log(logger, "INFO", "volume chiffré détecté", source=source, type=kind)
    return kind


def windows_bitlocker_status(drive, logger=None):
    """Windows : état BitLocker via manage-bde. Renvoie (statut, raison) ; statut None si non chiffré."""
    drive = drive.rstrip("\\")
    rc, out, err = _run(["manage-bde", "-status", drive], timeout=60)
    if rc != 0 and not out:
        return INDISPONIBLE, "manage-bde indisponible ou droits administrateur requis : " + _first_line(err)
    text = out.lower()
    if re.search(r"(lock status|verrouillage)\s*:\s*(locked|verrouill)", text):
        return LOCKED, "volume BitLocker verrouillé"
    if re.search(r"(fully decrypted|enti[eè]rement d[ée]chiffr)", text):
        return None, "volume non chiffré"
    if re.search(r"(lock status|verrouillage)\s*:\s*(unlocked|d[ée]verrouill)", text):
        return DEVERROUILLE, "volume BitLocker déjà déverrouillé par Windows"
    return None, "état BitLocker non reconnu"


# ---------------------------------------------------------------- déverrouillage

def _new_name():
    return "mosaik_" + secrets.token_hex(4)


def _cryptsetup(source, kind, ctype, extra, secret, keyfile, logger, stdin_newline=False):
    """Ouvre avec cryptsetup en lecture seule ; secret transmis uniquement par l'entrée standard."""
    name = _new_name()
    cmd = ["cryptsetup", "open", "--readonly", "--type", ctype] + extra
    input_text = None
    if keyfile:
        cmd += ["--key-file", keyfile]
    if secret is not None:
        if ctype == "tcrypt":
            input_text = secret + "\n"  # tcrypt : mot de passe lu sur l'entrée standard
        elif not keyfile:
            cmd += ["--key-file=-"]  # LUKS / BitLocker : clé lue telle quelle sur l'entrée standard
            input_text = secret + ("\n" if stdin_newline else "")
    cmd += [source, name]
    rc, _, err = _run(cmd, timeout=180, input_text=input_text)
    if rc == 0:
        mapped = "/dev/mapper/" + name
        _log(logger, "OK", "volume %s déverrouillé en lecture seule" % kind, source=source, chemin=mapped)
        return UnlockResult(True, mapped, name, kind, DEVERROUILLE, "déverrouillé", source, logger=logger)
    reason = "clé refusée ou volume illisible : " + (_first_line(err) or "code %d" % rc)
    _log(logger, "WARN", "déverrouillage %s refusé, source ignorée" % kind, source=source,
         erreur=_first_line(err) or rc)
    return UnlockResult(False, None, None, kind, ENCRYPTED, reason, source)


def _unlock_dislocker(source, key, keyfile, recovery_key, logger):
    """BitLocker via dislocker (si cryptsetup est absent).

    dislocker n'accepte le mot de passe qu'en argument (-u<mot de passe>) ou en saisie interactive.
    Ordre : fichier .BEK (-f), puis saisie sur l'entrée standard (-u seul) ; en DERNIER RECOURS
    seulement, le mot de passe ou la clé de récupération passe en argument (-u / -p), avec un
    avertissement : il peut alors être visible brièvement dans la liste des processus.
    """
    mdir = tempfile.mkdtemp(prefix="mosaik-bitlk-")
    base = ["dislocker", "-r", "-V", source]
    attempts = []
    if keyfile:
        attempts.append((base + ["-f", keyfile, "--", mdir], None, False))
    if key is not None:
        attempts.append((base + ["-u", "--", mdir], key + "\n", False))
        attempts.append((base + ["-u" + key, "--", mdir], None, True))
    if recovery_key is not None:
        attempts.append((base + ["-p" + recovery_key, "--", mdir], None, True))
    err = ""
    for cmd, stdin, in_argv in attempts:
        if in_argv:
            _log(logger, "WARN", "dislocker : secret passé en argument (dernier recours)", source=source)
        rc, _, err = _run(cmd, timeout=180, input_text=stdin)
        if rc == 0:
            mapped = os.path.join(mdir, "dislocker-file")
            _log(logger, "OK", "volume BitLocker déverrouillé en lecture seule", source=source, chemin=mapped,
                 outil="dislocker")
            return UnlockResult(True, mapped, None, "BitLocker", DEVERROUILLE, "déverrouillé", source,
                                dislocker_dir=mdir, logger=logger)
    try:
        os.rmdir(mdir)
    except OSError:
        pass
    _log(logger, "WARN", "déverrouillage BitLocker refusé, source ignorée", source=source, erreur=_first_line(err))
    return UnlockResult(False, None, None, "BitLocker", ENCRYPTED,
                        "clé refusée : " + (_first_line(err) or "dislocker"), source)


def unlock_ro(source, kind, key=None, keyfile=None, recovery_key=None, logger=None):
    """Déverrouille un volume chiffré en lecture seule. Ne bloque jamais : renvoie un UnlockResult."""
    kind_n = (kind or "").rstrip("?")
    if _is_windows():
        if kind_n == "BitLocker" and _is_drive_letter(source):
            status, reason = windows_bitlocker_status(source, logger)
            _log(logger, "INFO", "BitLocker sous Windows : déverrouiller le lecteur dans l'Explorateur "
                 "puis relancer l'analyse", source=source, etat=status or "non chiffré")
            if status == DEVERROUILLE or status is None:
                return UnlockResult(True, source, None, kind_n, DEVERROUILLE, reason, source)
            return UnlockResult(False, None, None, kind_n, status, reason, source)
        _log(logger, "INFO", "déverrouillage %s non disponible sous Windows" % kind_n, source=source)
        return UnlockResult(False, None, None, kind_n, INDISPONIBLE, "non disponible sous Windows", source)

    if key is None and keyfile is None and recovery_key is None:
        _log(logger, "WARN", "volume %s verrouillé : aucune clé fournie, source ignorée" % kind_n, source=source)
        return UnlockResult(False, None, None, kind_n, LOCKED, "aucune clé fournie", source)

    has_cs = bool(_which("cryptsetup"))
    if kind_n == "LUKS":
        if not has_cs:
            return _missing(source, kind_n, "cryptsetup", logger)
        secret = key if key is not None else recovery_key
        return _cryptsetup(source, kind_n, "luks", [], secret, keyfile, logger)
    if kind_n == "BitLocker":
        if has_cs:
            res = None
            if key is not None or keyfile:
                res = _cryptsetup(source, kind_n, "bitlk", [], key, keyfile if key is None else None, logger)
                if res.ok:
                    return res
            if recovery_key is not None:
                res = _cryptsetup(source, kind_n, "bitlk", [], recovery_key, None, logger)
            return res
        if _which("dislocker"):
            return _unlock_dislocker(source, key, keyfile, recovery_key, logger)
        return _missing(source, kind_n, "cryptsetup ou dislocker", logger)
    if kind_n == "VeraCrypt":
        if not has_cs:
            return _missing(source, kind_n, "cryptsetup", logger)
        return _cryptsetup(source, kind_n, "tcrypt", ["--veracrypt"], key, keyfile, logger)
    return UnlockResult(False, None, None, kind_n, INDISPONIBLE, "type de chiffrement inconnu : %s" % kind, source)


def _missing(source, kind, tool, logger):
    _log(logger, "WARN", "outil %s absent : volume %s non déverrouillable" % (tool, kind), source=source)
    return UnlockResult(False, None, None, kind, INDISPONIBLE, "outil absent : %s" % tool, source)
