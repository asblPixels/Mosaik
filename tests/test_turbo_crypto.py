#!/usr/bin/env python3
"""Tests de turbo/crypto_lock.py : détection par signatures, commandes construites, secret jamais dans argv."""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from turbo import crypto_lock as cl  # noqa: E402
from turbo.dense_logger import DenseLogger  # noqa: E402


class Fake:
    def __init__(self, rc=0, out="", err="", by_prefix=None):
        self.resp = (rc, out, err)
        self.by_prefix = by_prefix or []
        self.calls = []

    def __call__(self, cmd, timeout=120, input_text=None):
        assert timeout and timeout > 0
        self.calls.append((list(cmd), input_text))
        for prefix, resp in self.by_prefix:
            if cmd[:len(prefix)] == prefix:
                return resp
        return self.resp


def setup(fake, tools=("cryptsetup", "blkid", "dislocker", "fusermount")):
    cl._run = fake
    cl._which = lambda n: ("/sbin/" + n) if n in tools else None
    cl._is_windows = lambda: False
    return fake


def no_secret(fake, secret):
    for cmd, _ in fake.calls:
        assert all(secret not in a for a in cmd), cmd


tmp = tempfile.mkdtemp()


def mk(name, data):
    p = os.path.join(tmp, name)
    with open(p, "wb") as f:
        f.write(data + b"\0" * 512)
    return p


luks = mk("luks.img", b"LUKS\xba\xbe\x00\x02")
bitlk = mk("bitlk.img", b"\xebX\x90-FVE-FS-")
plain = mk("plain.img", b"\x00" * 16)

# détection par signatures (blkid ne répond rien)
setup(Fake(rc=2))
log = DenseLogger("TEST")
assert cl.detect(luks, logger=log) == "LUKS"
assert cl.detect(bitlk) == "BitLocker"
assert cl.detect(plain) is None
assert cl.detect(plain, try_veracrypt=True) == "VeraCrypt?"
# détection par blkid
setup(Fake(0, "crypto_LUKS\n"))
assert cl.detect(plain) == "LUKS"
setup(Fake(0, "BitLocker\n"))
assert cl.detect(plain) == "BitLocker"
setup(Fake(0, "ext4\n"))
assert cl.detect(plain, try_veracrypt=True) is None  # système reconnu : pas d'hypothèse VeraCrypt

# sans clé : LOCKED, aucune commande lancée
f = setup(Fake())
r = cl.unlock_ro(luks, "LUKS")
assert not r.ok and r.status == cl.LOCKED and f.calls == []

# LUKS + phrase secrète sur stdin
SECRET = "mot de passe très secret"
f = setup(Fake(0))
r = cl.unlock_ro("/dev/sdb2", "LUKS", key=SECRET, logger=log)
assert r.ok and r.status == cl.DEVERROUILLE and r.name.startswith("mosaik_")
assert r.mapped_path == "/dev/mapper/" + r.name
cmd, stdin = f.calls[0]
assert cmd == ["cryptsetup", "open", "--readonly", "--type", "luks", "--key-file=-", "/dev/sdb2", r.name], cmd
assert stdin == SECRET
no_secret(f, SECRET)
f.calls.clear()
assert r.lock() and f.calls[0][0] == ["cryptsetup", "close", r.name]
assert r.lock() and len(f.calls) == 1  # idempotent

# LUKS + fichier clé
f = setup(Fake(0))
r = cl.unlock_ro("/dev/sdb2", "LUKS", keyfile="/media/cle.bin")
assert f.calls[0][0][5:7] == ["--key-file", "/media/cle.bin"] and f.calls[0][1] is None

# mauvaise clé : ENCRYPTED
f = setup(Fake(2, "", "No key available with this passphrase."))
r = cl.unlock_ro("/dev/sdb2", "LUKS", key=SECRET)
assert not r.ok and r.status == cl.ENCRYPTED and "No key" in r.reason and SECRET not in r.reason

# BitLocker via cryptsetup (mot de passe puis clé de récupération, tous deux sur stdin)
REC = "123456-123456-123456-123456-123456-123456-123456-123456"
f = setup(Fake(by_prefix=[(["cryptsetup"], (2, "", "refus"))]))
r = cl.unlock_ro("/dev/sdc1", "BitLocker", key=SECRET, recovery_key=REC)
assert not r.ok and r.status == cl.ENCRYPTED
assert [c[:5] for c, _ in f.calls] == [["cryptsetup", "open", "--readonly", "--type", "bitlk"]] * 2
assert [s for _, s in f.calls] == [SECRET, REC]
no_secret(f, SECRET)
no_secret(f, REC)
f = setup(Fake(0))
r = cl.unlock_ro("/dev/sdc1", "BitLocker", recovery_key=REC)
assert r.ok and f.calls[0][1] == REC and "--key-file=-" in f.calls[0][0]

# BitLocker via dislocker seul : stdin d'abord
f = setup(Fake(0), tools=("dislocker",))
r = cl.unlock_ro("/dev/sdc1", "BitLocker", key=SECRET, logger=log)
cmd, stdin = f.calls[0]
assert r.ok and cmd[:5] == ["dislocker", "-r", "-V", "/dev/sdc1", "-u"] and stdin == SECRET + "\n"
no_secret(f, SECRET)
assert r.mapped_path.endswith("dislocker-file")
f.calls.clear()
assert r.lock() and f.calls[0][0][0] == "umount"

# VeraCrypt : tcrypt --veracrypt, mot de passe sur stdin
f = setup(Fake(0))
r = cl.unlock_ro("/dev/sdd1", "VeraCrypt?", key=SECRET)
cmd, stdin = f.calls[0]
assert r.ok and r.kind == "VeraCrypt"
assert cmd == ["cryptsetup", "open", "--readonly", "--type", "tcrypt", "--veracrypt", "/dev/sdd1", r.name], cmd
assert stdin == SECRET + "\n"
no_secret(f, SECRET)

# outil absent : INDISPONIBLE
f = setup(Fake(0), tools=())
for kind in ("LUKS", "BitLocker", "VeraCrypt"):
    r = cl.unlock_ro("/dev/sde1", kind, key=SECRET)
    assert not r.ok and r.status == cl.INDISPONIBLE, (kind, r)
assert f.calls == []

# Windows : statut BitLocker via manage-bde, pas de déverrouillage
f = setup(Fake(0, "Volume D: [Data]\n    Lock Status:          Locked\n"))
cl._is_windows = lambda: True
assert cl.detect("D:") == "BitLocker"
r = cl.unlock_ro("D:", "BitLocker", key=SECRET)
assert not r.ok and r.status == cl.LOCKED and f.calls[-1][0] == ["manage-bde", "-status", "D:"]
no_secret(f, SECRET)
f = setup(Fake(0, "Volume E:\n    État du verrouillage :     Déverrouillé\n"))
cl._is_windows = lambda: True
r = cl.unlock_ro("E:", "BitLocker")
assert r.ok and r.status == cl.DEVERROUILLE and r.mapped_path == "E:"
r = cl.unlock_ro("\\\\.\\PhysicalDrive1", "LUKS", key="x")
assert r.status == cl.INDISPONIBLE

print("OK")
