"""Effacement « comme neuf » sous Windows : commandes natives simulées.

Un faux DeviceIoControl décode les vraies structures (ATA_PASS_THROUGH_EX, STORAGE_PROTOCOL_COMMAND,
DEVICE_MANAGE_DATA_SET_ATTRIBUTES, CREATE_DISK) et agit sur un fichier image ; PowerShell est remplacé
par de fausses sorties. Aucune commande n'atteint un vrai disque.
"""
import json
import os
import struct

import pytest

from test_sanitize_windows import FakeWin, nvme_identify, wait_job

from turbo import sanitize as s
from turbo import sanitize_win as w
from turbo import sanitize_win_natif as nat

PTR = struct.calcsize("P")
DEV = "\\\\.\\PhysicalDrive2"


def ata_identify(sectors, sec=0x21, hpa=True, dco=True, sanitize=0, rotation=1, minutes=(2, 3)):
    wd = [0] * 256
    for (a, b), txt in (((10, 20), "SATA-SN-42"), ((27, 47), "Crucial MX500 500GB")):
        raw = txt.ljust((b - a) * 2).encode()
        for i in range(a, b):
            wd[i] = raw[(i - a) * 2] << 8 | raw[(i - a) * 2 + 1]
    wd[82] = (0x0400 if hpa else 0) | 0x2
    wd[83] = 0x0400 | (0x0800 if dco else 0)
    wd[59] = sanitize
    wd[89], wd[90] = minutes
    for i in range(4):
        wd[100 + i] = (sectors >> (16 * i)) & 0xFFFF
    wd[128], wd[169], wd[217] = sec, 1, rotation
    return struct.pack("<256H", *wd)


class FakeNative(FakeWin):
    """FakeWin + faux DeviceIoControl (ATA, NVMe, TRIM, disposition) + fausses sorties PowerShell."""

    def __init__(self, image, **kw):
        super().__init__(image, **kw)
        size = os.path.getsize(image)
        self.cur, self.native, self.dco_max = size // 512 - 64, size // 512, size // 512 + 32
        self.sec = 0x21                   # sécurité prise en charge + effacement amélioré
        self.ata_ok, self.pw, self.sanitize_bits, self.fail, self.erase_fails = True, None, 0, set(), False
        self.ioctls, self.ps, self.ps_rc, self.ns_ok, self.protocol_status = [], [], {}, True, 1
        self.disks[1]["PartitionStyle"] = "GPT"

    # -- faux DeviceIoControl ------------------------------------------------
    def disk_ioctl(self, n, code, inbuf=None, outsize=0, what=""):
        assert n == 2, "commande envoyée au disque système !"
        self.ioctls.append((code, what))
        if code in self.fail:
            raise OSError(1, "%s : fonction incorrecte" % what)
        if code == nat.IOCTL_ATA_PASS_THROUGH:
            return self._ata(bytearray(inbuf))
        if code == nat.IOCTL_STORAGE_PROTOCOL_COMMAND:
            return self._nvme(bytearray(inbuf))
        if code == nat.IOCTL_DISK_CREATE_DISK:
            assert struct.unpack_from("<I", inbuf)[0] == 1 and len(inbuf) == 24
            with open(self.image, "r+b") as f:
                f.seek(512)
                f.write(b"EFI PART")
            self.disks[1]["PartitionStyle"] = "GPT"
        if code == nat.IOCTL_DISK_DELETE_DRIVE_LAYOUT:
            self.disks[1]["PartitionStyle"] = "RAW"
        return b""

    def _ata(self, buf):
        if not self.ata_ok:
            raise OSError(1, "commande ATA filtrée par l'adaptateur")
        hdr = nat.ata_header_size(PTR)
        length, flags = struct.unpack_from("<HH", buf, 0)
        assert length == hdr
        prev, cur = buf[hdr - 16:hdr - 8], buf[hdr - 8:hdr]
        cmd, feat = cur[6], cur[0] | prev[0] << 8
        lba = cur[2] | cur[3] << 8 | cur[4] << 16 | prev[2] << 24 | prev[3] << 32 | prev[4] << 40
        data, ok, out_lba, count = bytes(buf[hdr:]), True, 0, 0
        if cmd in (nat.ATA_SEC_ERASE_UNIT, nat.ATA_SANITIZE, nat.ATA_SET_MAX_EXT, nat.ATA_DCO,
                   nat.ATA_SEC_SET_PASSWORD) and feat != nat.DCO_IDENTIFY and feat != nat.SANITIZE_STATUS:
            assert self.locked or self.offline, "commande destructive sans verrou"
        if cmd == nat.ATA_IDENTIFY:
            assert flags & nat.ATA_FLAGS_DATA_IN
            sec = self.sec | (0x2 if self.pw else 0)
            buf[hdr:hdr + 512] = ata_identify(self.cur, sec, sanitize=self.sanitize_bits)
        elif cmd == nat.ATA_READ_NATIVE_MAX_EXT:
            out_lba = self.native - 1
        elif cmd == nat.ATA_SET_MAX_EXT:
            self.cur = lba + 1
        elif cmd == nat.ATA_DCO and feat == nat.DCO_IDENTIFY:
            d = bytearray(512)
            struct.pack_into("<Q", d, 6, self.dco_max - 1)
            buf[hdr:hdr + 512] = d
        elif cmd == nat.ATA_DCO and feat == nat.DCO_RESTORE:
            ok = self.cur == self.native                  # refusé tant qu'une HPA existe
            if ok:
                self.native = self.cur = self.dco_max
        elif cmd == nat.ATA_SEC_SET_PASSWORD:
            ok = not self.sec & 0x8
            if ok:
                self.pw = data[2:34].rstrip(b"\0").decode()
        elif cmd == nat.ATA_SEC_ERASE_PREPARE:
            pass
        elif cmd == nat.ATA_SEC_ERASE_UNIT:
            ok = not self.erase_fails and self.pw == data[2:34].rstrip(b"\0").decode()
            if ok:
                self.enhanced = bool(struct.unpack_from("<H", data)[0] & 2)
                self._fill(b"\0")
                self.pw = None
        elif cmd == nat.ATA_SEC_DISABLE:
            self.pw = None
        elif cmd == nat.ATA_SANITIZE:
            if feat == nat.SANITIZE_STATUS:
                count = 0x8000
            else:
                assert lba == nat.SANITIZE_KEYS[feat]
                self._fill(os.urandom(1))
        status = 0x50 if ok else 0x51
        buf[hdr - 8:hdr] = bytes([0 if ok else 4, count & 0xFF, out_lba & 0xFF, (out_lba >> 8) & 0xFF,
                                  (out_lba >> 16) & 0xFF, 0x40, status, 0])
        buf[hdr - 16:hdr - 8] = bytes([0, count >> 8, (out_lba >> 24) & 0xFF, (out_lba >> 32) & 0xFF,
                                       (out_lba >> 40) & 0xFF, 0, 0, 0])
        return bytes(buf)

    def _nvme(self, buf):
        assert struct.unpack_from("<3I", buf, 0) == (1, nat.PROTOCOL_COMMAND_SIZE, 3)
        opcode, nsid = struct.unpack_from("<II", buf, 80)
        cdw10, = struct.unpack_from("<I", buf, 80 + 40)
        self.nvme_cmd = (opcode, nsid, cdw10)
        if self.protocol_status == 1:
            assert self.locked or self.offline
            self._fill(b"\0")
        struct.pack_into("<I", buf, 16, self.protocol_status)
        return bytes(buf)

    def _fill(self, byte):
        size = os.path.getsize(self.image)
        with open(self.image, "r+b") as f:
            f.write(os.urandom(size) if len(byte) == 1 and byte != b"\0" else bytes(size))

    def nvme_identify_ns(self, n, nsid=1):
        if not self.ns_ok:
            return b""
        d = bytearray(4096)
        struct.pack_into("<Q", d, 0, os.path.getsize(self.image) // 512)
        d[26] = 0x01                                    # format LBA n° 1 en service : à conserver
        return bytes(d)

    def run_ps(self, script, timeout=120):
        self.ps.append(script)
        for key, rc in self.ps_rc.items():
            if key in script:
                return rc, "" if rc == 0 else "échec simulé", ""
        if "Initialize-Disk" in script:
            self.disks[1]["PartitionStyle"] = "GPT"
        if "Clear-Disk" in script:
            with open(self.image, "r+b") as f:
                f.write(bytes(1 << 20))
                f.seek(os.path.getsize(self.image) - (1 << 20))
                f.write(bytes(1 << 20))
            self.disks[1]["PartitionStyle"] = "RAW"
        return 0, "", ""


def write_tables(path):
    """MBR protecteur + GPT principale + GPT de secours, comme un disque Windows formaté."""
    size = os.path.getsize(path)
    with open(path, "r+b") as f:
        f.seek(510)
        f.write(b"\x55\xAA")
        f.write(b"EFI PART")
        f.seek(size - 512)
        f.write(b"EFI PART")


@pytest.fixture
def image(tmp_path):
    p = tmp_path / "disque.img"
    p.write_bytes(os.urandom(6 << 20))
    return str(p)


@pytest.fixture
def nfake(image, monkeypatch):
    write_tables(image)
    f = FakeNative(image, bus=11, penalty=False)
    monkeypatch.setattr(w, "BACKEND", f)
    monkeypatch.setattr(s, "_on_windows", lambda: True)
    monkeypatch.setattr(w, "_program_paths", lambda: ["C:\\Program Files\\Mosaik\\Mosaik.exe"])
    monkeypatch.setenv("SystemDrive", "C:")
    monkeypatch.setenv("SystemRoot", "C:\\Windows")
    with s.JOB.lock:
        s.JOB.state = "attente"
    return f


def run(method=None, tmp=None, init_gpt=False):
    plan = s.make_plan(DEV, method, init_gpt=init_gpt)
    assert plan["problems"] == [], plan["problems"]
    s.execute(plan["token"], plan["confirm_phrase"], report_dir=str(tmp) if tmp else None).join(60)
    return plan, wait_job()


# ── structures (fonctions pures) ─────────────────────────────────────────────

@pytest.mark.parametrize("ptr, hdr", [(8, 48), (4, 40)])
def test_ata_pass_through_ex(ptr, hdr):
    q = nat.build_ata(nat.ATA_SET_MAX_EXT, lba=0x0102030405, count=0, lba48=True, timeout=7, ptr=ptr)
    assert len(q) == hdr
    length, flags, *_ = struct.unpack_from("<HHBBBBIII", q, 0)
    assert length == hdr and flags == nat.ATA_FLAGS_DRDY_REQUIRED | nat.ATA_FLAGS_48BIT
    assert struct.unpack_from("<I", q, 12)[0] == 7
    assert q[hdr - 8:hdr] == bytes([0, 0, 0x05, 0x04, 0x03, 0x40, 0x37, 0])       # registres courants
    assert q[hdr - 16:hdr - 8] == bytes([0, 0, 0x02, 0x01, 0x00, 0, 0, 0])         # registres « HOB »
    d = nat.build_ata(nat.ATA_IDENTIFY, device=0xA0, data_in=512, ptr=ptr)
    assert len(d) == hdr + 512 and struct.unpack_from("<H", d, 2)[0] & nat.ATA_FLAGS_DATA_IN
    off = struct.unpack_from("<Q" if ptr == 8 else "<I", d, 24 if ptr == 8 else 20)[0]
    assert off == hdr
    r = nat.parse_ata_reply(q, ptr)
    assert r["lba"] == 0x0102030405 and r["status"] == 0x37 and nat.parse_ata_reply(b"x", ptr) is None


def test_identify_ata_et_mot_de_passe():
    i = nat.parse_ata_identify(ata_identify(1000, sec=0x29, sanitize=0x1000 | 0x2000, minutes=(0x8000 | 300, 4)))
    assert i["model"] == "Crucial MX500 500GB" and i["serial"] == "SATA-SN-42" and i["sectors"] == 1000
    assert i["frozen"] and i["enhanced_erase"] and i["security_supported"] and not i["locked"]
    assert i["sanitize_crypto"] and not i["sanitize_block"] and i["erase_minutes"] == 600
    assert i["hpa_supported"] and i["dco_supported"] and i["trim"] and i["rotation"] == 1
    assert nat.parse_ata_identify(b"") == {} and nat.parse_ata_identify(struct.pack("<H", 0x8000) + bytes(510)) == {}
    b = nat.password_block(enhanced=True)
    assert len(b) == 512 and struct.unpack_from("<H", b)[0] == 2 and b[2:8] == b"mosaik" and b[8:34] == bytes(26)


def test_commandes_nvme():
    assert nat.nvme_sanitize_cdw10(4) == 0x14 and nat.nvme_sanitize_cdw10(3, passes=1) == 0x13
    assert nat.nvme_format_cdw10(1, 2) == 0x401 and nat.nvme_format_cdw10(0x12, 1, mset=1, pi=1, pil=1) == 0x1332
    q = nat.build_nvme_admin(nat.NVME_ADMIN_FORMAT, 0xFFFFFFFF, 0x401, timeout=99)
    assert len(q) == 80 + 64
    assert struct.unpack_from("<4I", q, 0) == (1, 84, 3, 0x80000000)
    assert struct.unpack_from("<I", q, 24)[0] == 64 and struct.unpack_from("<I", q, 40)[0] == 99
    assert struct.unpack_from("<I", q, 56)[0] == 1                                    # commande d'administration
    assert struct.unpack_from("<II", q, 80) == (0x80, 0xFFFFFFFF) and struct.unpack_from("<I", q, 120)[0] == 0x401
    rep = bytearray(q)
    struct.pack_into("<II", rep, 16, 0xFF, 7)
    assert nat.parse_protocol_command(bytes(rep)) == (0xFF, 7, 0) and nat.parse_protocol_command(b"") == (None,) * 3
    ns = bytearray(4096)
    ns[26], ns[29] = 0x52, 0x09                       # LBAF 2 + bits hauts 2, MSET ; PI 1, PIL
    assert nat.parse_nvme_identify_ns(bytes(ns)) == {"nsze": 0, "lbaf": 0x22, "mset": 1, "pi": 1, "pil": 1}


def test_trim_disposition_bords():
    assert nat.build_trim() == struct.pack("<7I", 28, 1, 1, 0, 0, 0, 0)
    t = nat.build_trim([(0, 4096), (8192, 512)])
    assert struct.unpack_from("<7I", t) == (28, 1, 0, 0, 0, 32, 32) and struct.unpack_from("<qQ", t, 48) == (8192, 512)
    g = nat.build_create_disk_gpt()
    assert len(g) == 24 and struct.unpack_from("<I", g)[0] == 1 and struct.unpack_from("<I", g, 20)[0] == 128
    mib = 1 << 20
    assert nat.edge_ranges(10 * mib + 100, 512) == [(0, mib), (9 * mib, mib)]
    assert nat.edge_ranges(mib + 512, 512) == [(0, mib), (mib, 512)]
    assert nat.edge_ranges(4096, 512) == [(0, 4096)]
    head = bytearray(1024)
    head[510:512], head[512:520] = b"\x55\xAA", b"EFI PART"
    tail = bytes(512 - 512) + b"EFI PART" + bytes(504)
    assert nat.table_signatures(bytes(head), tail, 512) == {"mbr": True, "gpt": True, "gpt_backup": True}
    assert nat.table_signatures(b"", b"", 512) == {"mbr": False, "gpt": False, "gpt_backup": False}


# ── SSD SATA : ATA Secure Erase, frozen, HPA / DCO ───────────────────────────

def test_ssd_sata_methodes_et_zones_cachees(nfake):
    i = w.inspect(DEV)
    assert i["ata"] and i["ssd"] and not i["frozen"]
    assert i["methods"][:2] == ["win-ata-secure-erase-enhanced", "win-ata-secure-erase"]
    assert i["hidden"]["hpa"] and i["hidden"]["dco_hidden"]
    assert "64 secteurs" in i["hidden_text"]["hpa"] and "32 secteurs" in i["hidden_text"]["dco"]
    assert any("S.M.A.R.T." in n and "remettre à zéro" in n for n in i["notes"])
    ops = [" ".join(c) for c in s.make_plan(DEV)["commands"]]
    assert any("SET MAX ADDRESS EXT" in o for o in ops) and any("DEVICE CONFIGURATION RESTORE" in o for o in ops)
    assert any("TRIM" in o for o in ops) and any("GPT de secours" in o for o in ops)
    assert ops.index(next(o for o in ops if "SET MAX" in o)) < ops.index(next(o for o in ops if "ERASE UNIT" in o))


def test_secure_erase_complet_comme_neuf(nfake, image, tmp_path):
    plan, st = run("win-ata-secure-erase-enhanced", tmp_path)
    assert st["state"] == "termine", st
    r = st["result"]
    assert nfake.enhanced and nfake.pw is None and nfake.cur == nfake.dco_max          # HPA puis DCO retirées
    assert "retirée" in r["hidden_areas"]["hpa"] and "retirée" in r["hidden_areas"]["dco"]
    assert "ATA Security Erase amélioré" in r["executed"]
    with open(image, "rb") as f:
        assert not f.read().strip(b"\0")
    v = r["verification"]
    assert v["ok"] and v["edges_zero"] and v["edges_bytes"] == 2 << 20
    b, a = r["state_before"], r["state_after"]
    assert b["mbr"] and b["gpt"] and b["gpt_backup"] and b["volumes"] == ["E:\\"]
    assert not (a["mbr"] or a["gpt"] or a["gpt_backup"]) and a["partition_style"] == "RAW" and a["edges_zero"]
    etapes = [x["etape"] for x in r["steps"]]
    assert etapes == ["zones cachées HPA / DCO", "effacement", "TRIM", "tables de partitions"]
    assert codes(nfake).index(nat.IOCTL_STORAGE_MANAGE_DATA_SET_ATTRIBUTES) < \
        codes(nfake).index(nat.IOCTL_DISK_DELETE_DRIVE_LAYOUT)
    # certificats TXT, JSON et PDF
    cert = r["certificate"]
    txt = open(cert, encoding="utf-8").read()
    for attendu in ("Exécuté", "ATA Security Erase amélioré", "État avant", "GPT de secours", "État après",
                    "premiers et derniers Mio à zéro", "S.M.A.R.T.", "CONFORME"):
        assert attendu in txt, attendu
    pdf = open(r["certificate_pdf"], "rb").read()
    assert pdf.startswith(b"%PDF") and b"Certificat d'effacement" in pdf
    assert json.load(open(cert[:-4] + ".json", encoding="utf-8"))["executed"] == r["executed"]
    assert nfake.offline_calls == [True, False] and nfake.locked == []


def codes(f):
    return [c for c, _ in f.ioctls]


def test_frozen_detecte_avec_message_clair(nfake):
    nfake.sec = 0x29
    i = w.inspect(DEV)
    assert i["frozen"] and not any("secure-erase" in m for m in i["methods"])
    note = next(n for n in i["notes"] if "frozen" in n)
    for mot in ("veille", "rebranchez", "clé de secours"):
        assert mot in note


def test_gel_entre_plan_et_lancement(nfake, tmp_path):
    plan = s.make_plan(DEV, "win-ata-secure-erase")
    nfake.sec = 0x29                               # gelé après un redémarrage, entre le plan et le lancement
    s.execute(plan["token"], plan["confirm_phrase"]).join(60)
    st = wait_job()
    assert st["state"] == "erreur" and "frozen" in st["message"] and "clé de secours" in st["message"]
    assert nfake.pw is None and nfake.offline_calls == [True, False]


def test_echec_erase_unit_retire_le_mot_de_passe(nfake):
    nfake.erase_fails = True                       # ERASE UNIT refusé par le disque
    plan, st = run("win-ata-secure-erase")
    assert st["state"] == "erreur" and "mot de passe temporaire retiré" in st["message"]
    assert nfake.pw is None


def test_commandes_ata_filtrees(nfake):
    nfake.ata_ok = False                           # adaptateur USB ou contrôleur RAID
    i = w.inspect(DEV)
    assert not i["ata"] and i["methods"] == list(w.OVERWRITE_ORDER)
    assert any("clé de secours" in n for n in i["notes"])


def test_ata_sanitize(nfake, image):
    nfake.sanitize_bits = 0x1000 | 0x8000
    assert w.inspect(DEV)["methods"][0] == "win-ata-sanitize-block"
    plan, st = run("win-ata-sanitize-block")
    assert st["state"] == "termine", st
    assert "block erase" in st["result"]["executed"] and st["result"]["guarantee"] == "totale"


# ── NVMe : Format NVM et sanitize overwrite ──────────────────────────────────

def nvme(f, sanicap=0x4, fna=0x4):
    f.bus, f.sanicap, f.penalty = 17, sanicap, False
    f.nvme_identify = lambda n: nvme_identify(sanicap=sanicap, fna=fna)


def test_nvme_format_accepte(nfake):
    nvme(nfake, sanicap=0)
    i = w.inspect(DEV)
    assert i["methods"][:2] == ["win-nvme-format-crypto", "win-nvme-format-user"]
    assert any("Format NVM" in n for n in i["notes"])
    plan, st = run("win-nvme-format-crypto")
    assert st["state"] == "termine", st
    assert nfake.nvme_cmd == (0x80, 1, 0x401)                 # format LBA 1 conservé, SES = 2
    assert "Secure Erase Settings = 2" in st["result"]["executed"] and "PROTOCOL_COMMAND" in st["result"]["executed"]


def test_nvme_format_refuse_repli_reinitialize_media(nfake):
    nvme(nfake, sanicap=0, fna=0x5)
    nfake.protocol_status = 0xFF                               # stornvme bloque Format NVM
    plan, st = run("win-nvme-format-user")
    assert st["state"] == "termine", st
    assert nfake.nvme_cmd[:2] == (0x80, 0xFFFFFFFF) and nfake.reinit == [None]
    ex = st["result"]["executed"]
    assert "REINITIALIZE_MEDIA" in ex and "non pris en charge par le pilote" in ex


def test_nvme_sanitize_overwrite_refuse(nfake):
    nvme(nfake, sanicap=0x4)
    assert "win-nvme-sanitize-overwrite" in w.inspect(DEV)["methods"]
    nfake.protocol_status = 0xFF
    plan, st = run("win-nvme-sanitize-overwrite")
    assert st["state"] == "erreur" and "refuse le Sanitize" in st["message"]


def test_nvme_sans_identify_namespace(nfake):
    nvme(nfake, sanicap=0)
    nfake.ns_ok = False
    assert not any("format" in m for m in w.inspect(DEV)["methods"])


# ── TRIM, tables, GPT vierge ─────────────────────────────────────────────────

def test_trim_par_plages_puis_ignore(nfake):
    nfake.fail.add(nat.IOCTL_STORAGE_MANAGE_DATA_SET_ATTRIBUTES)
    st = nat.trim_all(nfake, 2, 6 << 20)
    assert st[0] == "ignoré" and "refusé" in st[1]
    calls = []
    nfake.disk_ioctl = lambda n, code, inbuf=None, outsize=0, what="": (
        calls.append(inbuf) if struct.unpack_from("<I", inbuf, 8)[0] == 0 else (_ for _ in ()).throw(OSError(1, "x")))
    st = nat.trim_all(nfake, 2, 5 << 30)
    assert st[0] == "ok" and "5 plages" in st[1] and len(calls) == 1


def test_trim_refuse_n_empeche_pas_la_fin(nfake):
    nfake.fail.add(nat.IOCTL_STORAGE_MANAGE_DATA_SET_ATTRIBUTES)
    plan, st = run("win-overwrite-zero")
    assert st["state"] == "termine"
    assert ("TRIM", "ignoré") in [(x["etape"], x["statut"]) for x in st["result"]["steps"]]


def test_initialisation_gpt_vierge(nfake):
    plan, st = run("win-overwrite-zero", init_gpt=True)
    assert any("IOCTL_DISK_CREATE_DISK" in " ".join(c) for c in plan["commands"])
    assert st["state"] == "termine" and st["result"]["state_after"]["gpt"]
    assert nat.IOCTL_DISK_CREATE_DISK in codes(nfake)


def test_initialisation_gpt_repli_powershell(nfake):
    nfake.fail.add(nat.IOCTL_DISK_CREATE_DISK)
    plan, st = run("win-overwrite-zero", init_gpt=True)
    assert st["state"] == "termine"
    assert any("Initialize-Disk -Number 2 -PartitionStyle GPT" in x for x in nfake.ps)
    assert st["result"]["state_after"]["partition_style"] == "GPT"


def test_tables_repli_clear_disk(nfake, monkeypatch):
    monkeypatch.setattr(nat, "wipe_tables", lambda *a: ("repli", "écriture des tables impossible (simulé)"))
    plan, st = run("win-ata-secure-erase")
    assert any("Clear-Disk -Number 2 -RemoveData -RemoveOEM -Confirm:$false" in x for x in nfake.ps)
    assert st["state"] == "termine" and st["result"]["verification"]["edges_zero"]


# ── disques durs, clés USB : écrasement + relecture ──────────────────────────

def test_disque_dur_ecrasement_et_relecture(nfake, image):
    nfake.bus, nfake.penalty = 15, True
    i = w.inspect(DEV)
    assert i["methods"][0] == "win-overwrite-zero-verify"
    plan, st = run()
    assert st["state"] == "termine", st
    full = st["result"]["verification"]["full_read"]
    assert full["ok"] and full["read"] == os.path.getsize(image)


def test_relecture_detecte_un_bloc_non_efface(nfake, image, monkeypatch):
    nfake.bus, nfake.penalty = 15, True
    real = w.overwrite

    def menteur(write_at, size, sector, passes, *a, **k):     # un bloc du milieu jamais écrit
        return real(lambda off, d: None if off == 2 << 20 else write_at(off, d), size, sector, passes, *a,
                    **dict(k, block=1 << 20))
    monkeypatch.setattr(w, "overwrite", menteur)
    plan, st = run("win-overwrite-zero-verify")
    assert st["state"] == "erreur"
    full = st["result"]["verification"]["full_read"]
    assert full["nonzero_blocks"] == 1 and 2 << 20 <= full["first_nonzero"] < 3 << 20


def test_cle_usb_conseil_de_destruction(nfake):
    nfake.bus, nfake.penalty = 7, None
    i = w.inspect(DEV)
    assert i["methods"][0] == "win-overwrite-zero-verify"
    assert any("détruisez physiquement" in n for n in i["notes"])
    assert i["guarantees"]["win-overwrite-zero"] == "limitée (mémoire flash)"


def test_disque_systeme_jamais_touche(nfake):
    plan = s.make_plan("\\\\.\\PhysicalDrive0", "win-overwrite-zero")
    assert plan["problems"]
    with pytest.raises(s.SanitizeError, match="refusé"):
        s.execute(plan["token"], plan["confirm_phrase"])
    assert not any(c in codes(nfake) for c in (nat.IOCTL_DISK_DELETE_DRIVE_LAYOUT, nat.IOCTL_STORAGE_PROTOCOL_COMMAND))
