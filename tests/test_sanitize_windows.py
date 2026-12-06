"""Effacement sécurisé sous Windows : structures Windows, garde-fous, plan, écrasement.

Tout passe par un faux système Windows (FakeWin) dont le « disque physique » est un fichier
image : les tests tournent donc sous Linux comme sous Windows, sans rien écrire sur un vrai
disque. Un test supplémentaire, sous Windows uniquement, vérifie en lecture seule que le vrai
disque système est refusé.
"""
import json
import os
import struct
import sys
import time

import pytest

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from turbo import sanitize as s  # noqa: E402
from turbo import sanitize_win as w  # noqa: E402


# ── structures Windows construites octet par octet ───────────────────────────

def device_descriptor(bus, serial="SN-VHD-1", product="Virtual Disk", removable=False):
    strings = b"\0" + b"Msft\0" + product.encode() + b"\0" + serial.encode() + b"\0"
    base = 40
    vendor_off = base + 1
    product_off = vendor_off + 5
    serial_off = product_off + len(product) + 1
    head = struct.pack("<II", 1, base + len(strings)) + struct.pack("<BB??", 0, 0, removable, False)
    head += struct.pack("<IIIII", vendor_off, product_off, 0, serial_off, bus) + struct.pack("<I", 0)
    head += b"\0" * (base - len(head))
    return head + strings


def nvme_identify(sanicap=3, serial="S4EWNX0R123456", model="Samsung SSD 980 PRO 1TB", fna=4, oacs=0x17):
    d = bytearray(4096)
    d[4:24] = serial.ljust(20).encode()
    d[24:64] = model.ljust(40).encode()
    struct.pack_into("<H", d, 256, oacs)
    struct.pack_into("<I", d, 328, sanicap)
    d[524] = fna
    return bytes(d)


class FakeDisk:
    def __init__(self, path, fake, write):
        self.f = open(path, "r+b" if write else "rb")
        self.fake = fake

    def read_at(self, off, n):
        self.f.seek(off)
        return self.f.read(n)

    def write_at(self, off, data):
        assert off % self.fake.sector == 0 and len(data) % self.fake.sector == 0, "écriture non alignée"
        assert self.fake.locked or self.fake.offline, "écriture sans verrou ni mise hors ligne"
        self.f.seek(off)
        self.f.write(data)
        self.fake.writes += 1
        if self.fake.stop_after and self.fake.writes >= self.fake.stop_after:
            s.request_stop()

    def flush(self):
        self.f.flush()

    def close(self):
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class FakeWin:
    """Système Windows simulé : disque 0 = système (C:), disque 2 = disque à effacer (image)."""

    def __init__(self, image, bus=15, sanicap=0, build=22631, penalty=True, lockable=True, admin=True):
        self.image, self.bus, self.sanicap, self.build, self.penalty = image, bus, sanicap, build, penalty
        self.lockable, self.admin = lockable, admin
        self.sector = 512
        self.locked, self.offline, self.offline_calls, self.writes, self.stop_after = [], False, [], 0, 0
        self.reinit = []
        self.paths = {"C:\\": {0}, "E:\\": {2}}
        self.pagefile = ["C:\\pagefile.sys"]
        self.disks = [
            {"Number": 0, "FriendlyName": "NVMe Système", "SerialNumber": "SYS0", "Size": 512 << 30, "BusType": 17,
             "IsSystem": True, "IsBoot": True, "IsOffline": False, "IsReadOnly": False, "LogicalSectorSize": 512},
            {"Number": 2, "FriendlyName": "Msft Virtual Disk", "SerialNumber": "", "Size": os.path.getsize(image),
             "BusType": bus, "IsSystem": False, "IsBoot": False, "IsOffline": False, "IsReadOnly": False,
             "LogicalSectorSize": 512}]
        self.bitlocker = []
        self.vols = [{"guid": "\\\\?\\Volume{sys}\\", "disks": [0], "mounts": ["C:\\"]},
                     {"guid": "\\\\?\\Volume{e}\\", "disks": [2], "mounts": ["E:\\"]}]

    def is_admin(self):
        return self.admin

    def windows_build(self):
        return self.build

    def storage(self):
        return {"disks": self.disks, "bitlocker": self.bitlocker}

    def device_descriptor(self, n):
        return w.parse_device_descriptor(device_descriptor(self.bus if n == 2 else 17,
                                                          serial="SN-VHD-1" if n == 2 else "SYS0"))

    def seek_penalty(self, n):
        return self.penalty if n == 2 else False

    def geometry(self, n):
        return (os.path.getsize(self.image), self.sector) if n == 2 else (512 << 30, 512)

    def nvme_identify(self, n):
        return nvme_identify(self.sanicap) if self.bus == 17 else b""

    def nvme_sanitize_log(self, n):
        return struct.pack("<HH", 0xFFFF, 1) + bytes(508) if self.reinit else b""

    def volumes(self):
        return [] if self.offline else list(self.vols)

    def disks_of_path(self, path):
        p = os.path.abspath(path) if not path[1:3] == ":\\" else path
        for root, disks in sorted(self.paths.items(), key=lambda x: -len(x[0])):
            if p.upper().startswith(root.upper()):
                return set(disks)
        return set()

    def pagefiles(self):
        return list(self.pagefile)

    def lock_volume(self, guid, dismount=True, tries=20):
        if not self.lockable:
            raise OSError(5, "Accès refusé")
        self.locked.append(guid)
        return guid

    def unlock_volume(self, h, unlock=True):
        self.locked.remove(h)

    def set_offline(self, n, offline):
        assert n == 2
        self.offline_calls.append(offline)
        self.offline = offline
        return True, ""

    def open_disk(self, n, write=False):
        assert n == 2, "accès au disque système !"
        return FakeDisk(self.image, self, write)

    def reinit_media(self, n, method, timeout):
        assert self.locked or self.offline
        self.reinit.append(method)
        size = os.path.getsize(self.image)
        with open(self.image, "r+b") as f:          # effacement cryptographique : contenu illisible
            f.write(os.urandom(size))

    def update_properties(self, n):
        pass


@pytest.fixture
def image(tmp_path):
    p = tmp_path / "disque.img"
    p.write_bytes(os.urandom(6 << 20))
    return str(p)


@pytest.fixture
def fake(image, monkeypatch):
    f = FakeWin(image)
    monkeypatch.setattr(w, "BACKEND", f)
    monkeypatch.setattr(s, "_on_windows", lambda: True)
    monkeypatch.setattr(w, "_program_paths", lambda: ["C:\\Program Files\\Mosaik\\Mosaik.exe"])
    monkeypatch.setenv("SystemDrive", "C:")
    monkeypatch.setenv("SystemRoot", "C:\\Windows")
    with s.JOB.lock:
        s.JOB.state = "attente"
    return f


def wait_job(timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = s.status()
        if st["state"] in ("termine", "erreur"):
            return st
        time.sleep(0.05)
    raise AssertionError("effacement trop long : %s" % s.status())


# ── analyse des structures ───────────────────────────────────────────────────

def test_numero_de_disque_physique():
    assert w.disk_number("\\\\.\\PhysicalDrive3") == 3
    assert w.disk_number("\\\\?\\physicaldrive12") == 12
    for bad in ("\\\\.\\C:", "C:\\", "\\\\.\\PhysicalDrive3\\x", "/dev/sda", "", None, "\\\\.\\Harddisk0Partition1"):
        assert w.disk_number(bad) is None


def test_descripteur_de_peripherique():
    d = w.parse_device_descriptor(device_descriptor(17, serial="ABC123", product="WD SN770"))
    assert d["bus"] == "nvme" and d["serial"] == "ABC123" and d["product"] == "WD SN770" and d["vendor"] == "Msft"
    assert w.parse_device_descriptor(device_descriptor(15))["bus"] == "vhd"
    assert w.parse_device_descriptor(b"court") == {}
    assert w.bus_name("File Backed Virtual") == "vhd" and w.bus_name(11) == "sata" and w.bus_name("NVMe") == "nvme"


def test_identification_nvme_et_requete_protocole():
    q = w.build_protocol_query(w.StorageAdapterProtocolSpecificProperty, w.NVMeDataTypeIdentify,
                               w.NVME_IDENTIFY_CNS_CONTROLLER)
    assert len(q) == 8 + 40 + 4096
    assert struct.unpack_from("<II", q, 0) == (49, 0)
    assert struct.unpack_from("<6I", q, 8) == (3, 1, 1, 0, 40, 4096)
    # réponse : STORAGE_PROTOCOL_DATA_DESCRIPTOR (Version, Size) + données spécifiques + données
    reply = struct.pack("<II", 48, 48) + q[8:] [:40] + nvme_identify(sanicap=0x3)
    cap = w.parse_nvme_identify(w.parse_protocol_reply(reply))
    assert cap["serial"] == "S4EWNX0R123456" and cap["model"].startswith("Samsung SSD 980")
    assert cap["sanitize_crypto"] and cap["sanitize_block"] and not cap["sanitize_overwrite"]
    assert cap["format_crypto"] and cap["format"]
    assert not w.parse_nvme_identify(nvme_identify(sanicap=0))["sanitize_crypto"]
    assert w.parse_nvme_identify(b"") == {}


def test_journal_sanitize_et_structure_reinit():
    assert w.parse_sanitize_log(struct.pack("<HH", 0x8000, 2)) == {"progress": 50, "status": 2}
    assert w.parse_sanitize_log(b"") is None
    b = w.build_reinit_media(w.SANITIZE_METHOD["win-nvme-sanitize-crypto"], 7200)
    assert b == struct.pack("<IIII", 16, 16, 7200, 2)
    assert struct.unpack("<IIII", w.build_reinit_media(1, 10 ** 12))[2] == 0xFFFFFFFF


def test_etendues_geometrie_fichiers_echange():
    buf = struct.pack("<II", 2, 0) + struct.pack("<IIqq", 1, 0, 1048576, 1 << 30) + struct.pack("<IIqq", 3, 0, 0, 5)
    assert w.parse_disk_extents(buf) == [(1, 1048576, 1 << 30), (3, 0, 5)]
    geo = struct.pack("<qIIII", 1000, 12, 255, 63, 4096) + struct.pack("<q", 64 << 20)
    assert w.parse_geometry_ex(geo) == (64 << 20, 4096)
    assert w.parse_pagefiles(["\\??\\D:\\pagefile.sys", "?:\\pagefile.sys", "E:\\swap\\pagefile.sys 16 2048", ""],
                             "C:") == ["C:\\pagefile.sys", "D:\\pagefile.sys", "E:\\swap\\pagefile.sys"]


# ── garde-fous ───────────────────────────────────────────────────────────────

def test_disque_virtuel_autorise(fake):
    assert w.safety_problems("\\\\.\\PhysicalDrive2", deep=True) == []
    assert fake.locked == []                                  # verrou d'essai relâché


def test_disque_systeme_et_demarrage_refuses(fake):
    p = w.safety_problems("\\\\.\\PhysicalDrive0")
    txt = " ; ".join(p)
    assert "disque système" in txt and "démarrage" in txt and "Windows" in txt and "fichier d'échange" in txt


def test_partition_lettre_image_refusees(fake):
    for dev in ("\\\\.\\E:", "E:\\", "C:\\disque.img", "/dev/sdb"):
        p = s.safety_problems(dev)
        assert p and "disque physique entier" in p[0]
    with pytest.raises(s.SanitizeError):
        s.make_plan("\\\\.\\E:")


@pytest.mark.parametrize("change, attendu", [
    (lambda f: f.paths.update({"E:\\": {2}, "C:\\Program Files\\Mosaik": {2}}), "contient Mosaïk"),
    (lambda f: f.pagefile.append("E:\\pagefile.sys"), "fichier d'échange"),
    (lambda f: f.disks[1].update(IsBoot=True), "démarrage"),
    (lambda f: f.disks[1].update(IsSystem=True), "disque système"),
    (lambda f: f.disks[1].update(IsReadOnly=True), "lecture seule"),
    (lambda f: setattr(f, "admin", False), "administrateur"),
    (lambda f: f.vols[1].update(disks=[1, 2]), "plusieurs disques"),
    (lambda f: f.bitlocker.append({"DeviceID": "\\\\?\\Volume{e}\\", "DriveLetter": "E:",
                                   "ProtectionStatus": 1, "ConversionStatus": 2}), "BitLocker"),
    (lambda f: f.disks.pop(1), "introuvable"),
    (lambda f: f.disks.clear(), "Get-Disk indisponible"),
])
def test_refus(fake, change, attendu):
    change(fake)
    p = w.safety_problems("\\\\.\\PhysicalDrive2")
    assert any(attendu in x for x in p), p


def test_bitlocker_seulement_si_chiffre(fake):
    fake.bitlocker.append({"DeviceID": "\\\\?\\Volume{e}\\", "DriveLetter": "E:", "ProtectionStatus": 0,
                           "ConversionStatus": 0})
    assert not any("BitLocker" in n for n in w.inspect("\\\\.\\PhysicalDrive2")["notes"])
    fake.bitlocker[0].update(ProtectionStatus=1, ConversionStatus=1)
    assert any("BitLocker" in n for n in w.inspect("\\\\.\\PhysicalDrive2")["notes"])
    assert w.safety_problems("\\\\.\\PhysicalDrive2") == []      # chiffré mais pas en conversion


def test_type_inconnu(fake):
    fake.penalty = None
    i = w.inspect("\\\\.\\PhysicalDrive2")
    assert i["guarantees"]["win-overwrite-zero"] == "élevée sur disque dur, limitée sur SSD"
    assert any("type de disque inconnu" in n for n in i["notes"])


def test_dossier_protege_et_volume_non_verrouillable(fake):
    assert any("E:\\Recup" in x for x in w.safety_problems("\\\\.\\PhysicalDrive2", ["E:\\Recup"]))
    fake.lockable = False
    p = w.safety_problems("\\\\.\\PhysicalDrive2", deep=True)
    assert any("ne peut pas être verrouillé" in x and "E:" in x for x in p), p
    assert w.safety_problems("\\\\.\\PhysicalDrive2") == []    # verrou testé seulement pour le plan


# ── détection et plan ────────────────────────────────────────────────────────

def test_disque_virtuel_ecrasement_seulement(fake):
    i = w.inspect("\\\\.\\PhysicalDrive2")
    assert i["transport"] == "vhd" and not i["nvme_sanitize"]
    assert i["methods"] == ["win-overwrite-zero-verify", "win-overwrite-zero", "win-overwrite-random-zero"]
    assert i["guarantees"]["win-overwrite-zero"] == "élevée"           # disque « mécanique » simulé
    assert i["serial"] == "SN-VHD-1" and i["size"] == 6 << 20


def test_nvme_sanitize_detecte(fake):
    fake.bus, fake.sanicap, fake.penalty = 17, 0x3, False
    i = w.inspect("\\\\.\\PhysicalDrive2")
    assert i["methods"][:2] == ["win-nvme-sanitize-crypto", "win-nvme-sanitize-block"] and i["nvme_sanitize"]
    assert i["guarantees"]["win-overwrite-zero"] == "limitée sur SSD"
    assert any("zones de réserve" in n and "préférez l'effacement du contrôleur" in n for n in i["notes"])
    plan = s.make_plan("\\\\.\\PhysicalDrive2")
    assert plan["method"] == "win-nvme-sanitize-crypto" and plan["guarantee"] == "totale"
    ops = [" ".join(c) for c in plan["commands"]]
    assert any("IOCTL_STORAGE_REINITIALIZE_MEDIA" in o and "CryptoErase" in o for o in ops)
    assert [c["id"] for c in plan["choices"]] == i["methods"]


@pytest.mark.parametrize("sanicap, build, note", [(0, 22631, "n'annonce pas"), (3, 18363, "21H1")])
def test_nvme_sanitize_non_propose(fake, sanicap, build, note):
    fake.bus, fake.sanicap, fake.build, fake.penalty = 17, sanicap, build, False
    i = w.inspect("\\\\.\\PhysicalDrive2")
    assert not any(m.startswith("win-nvme") for m in i["methods"]) and not i["nvme_sanitize"]
    assert any(note in n for n in i["notes"])


def test_ssd_sata_commandes_ata_bloquees(fake):
    fake.bus, fake.penalty = 11, False                 # pas de disk_ioctl : le pilote bloque les commandes ATA
    i = w.inspect("\\\\.\\PhysicalDrive2")
    assert i["methods"] == list(w.OVERWRITE_ORDER)
    assert any("ATA Secure Erase" in n and "clé de secours" in n for n in i["notes"])


def test_plan_affiche_les_operations(fake):
    plan = s.make_plan("\\\\.\\PhysicalDrive2", "win-overwrite-random-zero")
    assert plan["problems"] == [] and plan["confirm_phrase"] == "EFFACER SN-VHD-1"
    ops = [" ".join(c) for c in plan["commands"]]
    assert ops[0] == "FSCTL_LOCK_VOLUME + FSCTL_DISMOUNT_VOLUME E:\\"
    assert ops[1].endswith("-IsOffline $true") and ops[-1].endswith("-IsOffline $false")
    assert "passage 1/2 : aléatoire" in ops[2] and "passage 2/2 : zéros" in ops[3]
    with pytest.raises(s.SanitizeError):
        s.make_plan("\\\\.\\PhysicalDrive2", "win-nvme-sanitize-crypto")   # non proposé sur ce disque


def test_plan_disque_systeme_refuse_et_lancement_impossible(fake):
    plan = s.make_plan("\\\\.\\PhysicalDrive0", "win-overwrite-zero")
    assert plan["problems"]
    with pytest.raises(s.SanitizeError, match="refusé"):
        s.execute(plan["token"], plan["confirm_phrase"])
    assert fake.writes == 0


# ── écrasement ───────────────────────────────────────────────────────────────

def test_ecrasement_aligne_et_progression(tmp_path):
    p = tmp_path / "x.img"
    size = 3 * 4096 + 512 + 100                       # fin non alignée : ignorée
    p.write_bytes(b"\xAA" * size)
    seen = []
    with open(p, "r+b") as f:
        def write_at(off, data):
            assert off % 512 == 0 and len(data) % 512 == 0
            f.seek(off)
            f.write(data)
        n = w.overwrite(write_at, size, 512, ("random", "zero"), seen.append, block=4096)
    data = p.read_bytes()
    assert n == 2 * (size - 100) and not data[:size - 100].strip(b"\0") and data[-100:] == b"\xAA" * 100
    assert seen[-1]["pct"] == 100.0 and seen[-1]["pass"] == 2 and seen[0]["pass_label"] == "aléatoire"
    with pytest.raises(w.Stopped):
        w.overwrite(lambda o, d: None, size, 512, ("zero",), should_stop=lambda: True)


@pytest.mark.parametrize("method", ["win-overwrite-zero", "win-overwrite-random-zero"])
def test_effacement_complet_sur_image(fake, image, tmp_path, method):
    plan = s.make_plan("\\\\.\\PhysicalDrive2", method)
    with pytest.raises(s.SanitizeError, match="confirmation"):
        s.execute(plan["token"], "EFFACER AUTRE")
    plan = s.make_plan("\\\\.\\PhysicalDrive2", method)
    s.execute(plan["token"], plan["confirm_phrase"], report_dir=str(tmp_path / "certs")).join(60)
    st = wait_job()
    assert st["state"] == "termine", st
    with open(image, "rb") as f:
        assert not f.read().strip(b"\0")
    v = st["result"]["verification"]
    assert v["ok"] and v["changed"] == v["comparable"] > 0 and v["zeros_after"] == v["samples"]
    assert fake.offline_calls == [True, False] and fake.locked == []
    cert = st["result"]["certificate"]
    assert os.path.exists(cert) and os.path.exists(cert[:-4] + ".json")
    with open(cert, encoding="utf-8") as fh:
        txt = fh.read()
    assert "CONFORME" in txt and "Opération     : FSCTL_LOCK_VOLUME" in txt and "Windows" in txt
    with open(cert[:-4] + ".json", encoding="utf-8") as fh:
        assert json.load(fh)["method"] == method


def test_arret_en_cours(fake, image, tmp_path):
    fake.stop_after = 1
    plan = s.make_plan("\\\\.\\PhysicalDrive2", "win-overwrite-zero")
    s.execute(plan["token"], plan["confirm_phrase"], report_dir=str(tmp_path)).join(60)
    st = wait_job()
    assert st["state"] == "erreur" and "en partie" in st["message"]
    assert fake.offline_calls == [True, False] and fake.locked == []      # disque remis en ligne


def test_volume_occupe_au_lancement(fake, tmp_path):
    plan = s.make_plan("\\\\.\\PhysicalDrive2", "win-overwrite-zero")
    fake.lockable = False                       # un programme ouvre le volume entre le plan et le lancement
    s.execute(plan["token"], plan["confirm_phrase"], report_dir=str(tmp_path)).join(60)
    st = wait_job()
    assert st["state"] == "erreur" and "verrouillé" in st["message"] and fake.writes == 0
    assert fake.offline_calls == []


def test_sanitize_nvme_simule(fake, image, tmp_path):
    fake.bus, fake.sanicap, fake.penalty = 17, 0x1, False
    plan = s.make_plan("\\\\.\\PhysicalDrive2")
    assert plan["method"] == "win-nvme-sanitize-crypto"
    s.execute(plan["token"], plan["confirm_phrase"], report_dir=str(tmp_path)).join(60)
    st = wait_job()
    assert st["state"] == "termine", st
    assert fake.reinit == [2] and st["result"]["guarantee"] == "totale"
    assert fake.writes == 2                             # seulement le premier et le dernier Mio (tables)
    assert s.request_stop() is False                   # un sanitize ne s'interrompt pas


def test_linux_inchange():
    assert s.METHODS["zero-fill"][0] == "Remplissage de zéros (blkdiscard -z)"
    assert s.commands({"device": "/dev/sdb"}, "zero-fill") == [["blkdiscard", "-z", "-f", "/dev/sdb"]]


# ── vrai Windows, en lecture seule ───────────────────────────────────────────

@pytest.mark.skipif(os.name != "nt", reason="Windows uniquement")
def test_vrai_disque_systeme_refuse():
    be = w.WinBackend()
    sysdisks = be.disks_of_path(os.environ.get("SystemRoot", "C:\\Windows"))
    assert sysdisks, "disque de Windows introuvable"
    n = min(sysdisks)
    p = w.safety_problems(w.device_path(n), be=be)
    assert any("système" in x or "démarrage" in x or "Windows" in x for x in p), p
    assert be.volumes() and any(n in v["disks"] for v in be.volumes())
    info = w.inspect(w.device_path(n), be=be)
    assert info["size"] > 0 and info["sector_size"] in (512, 4096) and info["methods"]
