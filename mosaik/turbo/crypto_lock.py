"""Détection et déverrouillage en lecture seule des volumes chiffrés.

LUKS (1/2), BitLocker et VeraCrypt/TrueCrypt. Sans clé ou en cas d'échec, le
volume est signalé ``LOCKED`` / ``ENCRYPTED`` et le pipeline continue.
La clé n'est jamais journalisée ni écrite sur disque : elle passe par stdin.
"""
import math
import os
import re

from .syscmd import Runner

PLAIN, LOCKED, ENCRYPTED, UNLOCKED = "PLAIN", "LOCKED", "ENCRYPTED", "UNLOCKED"


def read_head(path, n=65536, offset=0):
    try:
        with open(path, "rb") as f:
            f.seek(offset)
            return f.read(n)
    except OSError:
        return b""


def entropy(buf):
    if not buf:
        return 0.0
    counts = [0] * 256
    for b in buf:
        counts[b] += 1
    n = len(buf)
    return -sum(c / n * math.log2(c / n) for c in counts if c)


def detect(path, head=None):
    """Renvoie 'luks' | 'bitlocker' | 'veracrypt?' | None."""
    head = head if head is not None else read_head(path)
    if head[:6] == b"LUKS\xba\xbe" or head[:6] == b"SKUL\xba\xbe":
        return "luks"
    if head[3:11] == b"-FVE-FS-":
        return "bitlocker"
    from .fs_universal import detect_signature   # import local (évite les cycles)
    if len(head) >= 4096 and detect_signature(head) is None and entropy(head[:4096]) > 7.9:
        return "veracrypt?"                       # aléatoire pur : conteneur probable
    return None


def _mapper_name(path):
    return "mosaik_" + re.sub(r"[^A-Za-z0-9]", "_", os.path.basename(path))[-40:]


def unlock_cmd(kind, path, name):
    """Commande cryptsetup de déverrouillage en lecture seule."""
    base = ["cryptsetup", "open", "--readonly", "--key-file", "-"]
    if kind == "luks":
        return base + ["--type", "luks", path, name]
    if kind == "bitlocker":
        return base + ["--type", "bitlk", path, name]
    if kind in ("veracrypt", "veracrypt?"):
        return base + ["--type", "tcrypt", "--veracrypt", path, name]
    raise ValueError(kind)


class LockResult:
    def __init__(self, status, kind=None, device=None, mapper=None, reason=""):
        self.status, self.kind, self.device, self.mapper, self.reason = status, kind, device, mapper, reason

    def as_dict(self):
        return {"status": self.status, "kind": self.kind, "device": self.device,
                "mapper": self.mapper, "reason": self.reason}


def unlock(path, key=None, logger=None, runner=None, timeout=120):
    """Détecte et, si une clé est fournie, ouvre le volume en RO via /dev/mapper."""
    runner = runner or Runner()
    kind = detect(path)
    if not kind:
        return LockResult(PLAIN, None, path)
    if not key:
        st = ENCRYPTED if kind == "veracrypt?" else LOCKED
        if logger:
            msg = ("chiffrement présumé (données aléatoires), aucune clé : signalé" if st == ENCRYPTED
                   else "volume chiffré, aucune clé fournie : laissé verrouillé")
            logger.warn("crypto", msg, source=path, type=kind, etat=st)
        return LockResult(st, kind, path, reason="clé absente")
    name = _mapper_name(path)
    data = key.encode() if isinstance(key, str) else key
    res = runner(unlock_cmd(kind, path, name), timeout=timeout, input_data=data)
    if res.ok:
        mapper = "/dev/mapper/" + name
        if logger:
            logger.ok("crypto", "volume déverrouillé en lecture seule", source=path, type=kind, ro="oui")
        return LockResult(UNLOCKED, kind, path, mapper)
    if logger:
        logger.warn("crypto", "déverrouillage impossible : volume laissé verrouillé", source=path,
                    type=kind, rc=res.rc)
    return LockResult(LOCKED, kind, path, reason=res.tail(120))


def close(result, runner=None):
    if result and result.status == UNLOCKED and result.mapper:
        (runner or Runner())(["cryptsetup", "close", os.path.basename(result.mapper)], timeout=60)
