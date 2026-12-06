"""Commandes natives d'effacement sous Windows (DeviceIoControl), sans outil externe.

Complète sanitize_win.py pour qu'un disque ressorte « comme neuf » :
  - NVMe : Sanitize « overwrite » et Format NVM avec Secure Erase Settings, envoyés par
    IOCTL_STORAGE_PROTOCOL_COMMAND (le pilote Windows peut les refuser : on le dit, et
    Format NVM retombe alors sur IOCTL_STORAGE_REINITIALIZE_MEDIA sans option) ;
  - SATA : IDENTIFY DEVICE, ATA Security Erase (normal ou amélioré), ATA Sanitize
    (crypto scramble, block erase) et retrait HPA / DCO par IOCTL_ATA_PASS_THROUGH ;
    l'état « frozen » est détecté avant toute commande, avec un message clair ;
  - TRIM du disque entier (IOCTL_STORAGE_MANAGE_DATA_SET_ATTRIBUTES) sur SSD ;
  - tables de partitions : MBR, GPT principale et GPT de secours (fin du disque) mises
    à zéro, puis IOCTL_DISK_DELETE_DRIVE_LAYOUT (repli : Clear-Disk) ; disque laissé
    « non initialisé » ou, sur demande, initialisé en GPT vierge (IOCTL_DISK_CREATE_DISK,
    repli : Initialize-Disk) ;
  - contrôle des premiers et derniers Mio, relecture intégrale facultative, état avant/après.

Toutes les structures sont construites et analysées par des fonctions pures (testées sur
toutes les plateformes) ; le seul accès au matériel passe par be.disk_ioctl, be.open_disk et
be.run_ps, remplacés dans les tests par de faux équivalents.
"""
import hashlib
import struct
import time
import uuid

# ── codes de contrôle (winioctl.h / ntddscsi.h) ──────────────────────────────
IOCTL_ATA_PASS_THROUGH = 0x0004D02C                 # CTL_CODE(4, 0x40B, BUFFERED, READ|WRITE)
IOCTL_STORAGE_PROTOCOL_COMMAND = 0x002DD3C0         # CTL_CODE(0x2D, 0x4F0, BUFFERED, READ|WRITE)
IOCTL_STORAGE_MANAGE_DATA_SET_ATTRIBUTES = 0x002D9404
IOCTL_DISK_DELETE_DRIVE_LAYOUT = 0x0007C100
IOCTL_DISK_CREATE_DISK = 0x0007C058

ATA_FLAGS_DRDY_REQUIRED, ATA_FLAGS_DATA_IN, ATA_FLAGS_DATA_OUT, ATA_FLAGS_48BIT = 0x1, 0x2, 0x4, 0x8
ATA_IDENTIFY, ATA_READ_NATIVE_MAX_EXT, ATA_SET_MAX_EXT = 0xEC, 0x27, 0x37
ATA_DCO, DCO_IDENTIFY, DCO_RESTORE = 0xB1, 0xC2, 0xC0
ATA_SEC_SET_PASSWORD, ATA_SEC_ERASE_PREPARE, ATA_SEC_ERASE_UNIT, ATA_SEC_DISABLE = 0xF1, 0xF3, 0xF4, 0xF6
ATA_SANITIZE = 0xB4
SANITIZE_STATUS, SANITIZE_CRYPTO, SANITIZE_BLOCK = 0x0000, 0x0011, 0x0012
SANITIZE_KEYS = {SANITIZE_CRYPTO: 0x43727970, SANITIZE_BLOCK: 0x426B4572}      # « Cryp », « BkEr »
ATA_PASSWORD = "mosaik"     # mot de passe temporaire documenté (désactivé en cas d'échec)

NVME_ADMIN_FORMAT, NVME_ADMIN_SANITIZE = 0x80, 0x84
PROTOCOL_COMMAND_HEADER = 80                         # FIELD_OFFSET(STORAGE_PROTOCOL_COMMAND, Command)
PROTOCOL_COMMAND_SIZE = 84                           # sizeof(STORAGE_PROTOCOL_COMMAND)
STORAGE_PROTOCOL_COMMAND_FLAG_ADAPTER_REQUEST = 0x80000000
STORAGE_PROTOCOL_SPECIFIC_NVME_ADMIN_COMMAND = 1
STORAGE_PROTOCOL_STATUS = {0: "en attente", 1: "succès", 2: "erreur", 3: "requête invalide", 4: "aucun périphérique",
                           5: "occupé", 6: "dépassement de données", 7: "ressources insuffisantes",
                           0xFF: "non pris en charge par le pilote"}
DSM_ACTION_TRIM, DSM_FLAG_ENTIRE = 1, 0x1
EDGE = 1 << 20                                       # premiers et derniers Mio : MBR, GPT et GPT de secours


def _err(msg):
    from turbo.sanitize import SanitizeError
    return SanitizeError(msg)


def _ioctl(be, n, code, inbuf=None, outsize=0, what="DeviceIoControl"):
    fn = getattr(be, "disk_ioctl", None)
    if fn is None:
        raise OSError(50, "%s : non pris en charge" % what)
    return fn(n, code, inbuf, outsize, what=what)


def _ps(be, script, timeout=120):
    fn = getattr(be, "run_ps", None)
    return fn(script, timeout) if fn else (-1, "", "PowerShell indisponible")


# ── ATA pass-through (ATA_PASS_THROUGH_EX) ───────────────────────────────────

def ata_header_size(ptr=None):
    return 48 if (ptr or struct.calcsize("P")) == 8 else 40


def build_ata(command, features=0, count=0, lba=0, device=0x40, data=b"", data_in=0, lba48=False,
              timeout=30, ptr=None):
    """ATA_PASS_THROUGH_EX suivi du tampon de données (même tampon en entrée et en sortie)."""
    ptr = ptr or struct.calcsize("P")
    hdr = ata_header_size(ptr)
    flags = ATA_FLAGS_DRDY_REQUIRED | (ATA_FLAGS_DATA_OUT if data else ATA_FLAGS_DATA_IN if data_in else 0) \
        | (ATA_FLAGS_48BIT if lba48 else 0)
    size = len(data) or data_in
    cur = bytes([features & 0xFF, count & 0xFF, lba & 0xFF, (lba >> 8) & 0xFF, (lba >> 16) & 0xFF, device,
                 command, 0])
    prev = bytes([(features >> 8) & 0xFF, (count >> 8) & 0xFF, (lba >> 24) & 0xFF, (lba >> 32) & 0xFF,
                  (lba >> 40) & 0xFF, 0, 0, 0]) if lba48 else bytes(8)
    if ptr == 8:
        head = struct.pack("<HHBBBBIII4xQ8s8s", hdr, flags, 0, 0, 0, 0, size, int(timeout), 0,
                           hdr if size else 0, prev, cur)
    else:
        head = struct.pack("<HHBBBBIIII8s8s", hdr, flags, 0, 0, 0, 0, size, int(timeout), 0,
                           hdr if size else 0, prev, cur)
    return head + (bytes(data) if data else bytes(data_in))


def parse_ata_reply(buf, ptr=None):
    """Registres renvoyés (état, erreur, compteur, LBA sur 48 bits) et données lues."""
    hdr = ata_header_size(ptr)
    if len(buf) < hdr:
        return None
    prev, cur = buf[hdr - 16:hdr - 8], buf[hdr - 8:hdr]
    lba = cur[2] | cur[3] << 8 | cur[4] << 16 | prev[2] << 24 | prev[3] << 32 | prev[4] << 40
    return {"error": cur[0], "count": cur[1] | prev[1] << 8, "lba": lba, "status": cur[6],
            "data": bytes(buf[hdr:])}


def ata(be, n, command, what, timeout=30, **kw):
    """Envoie une commande ATA ; OSError si le pilote la refuse ou si le disque signale une erreur."""
    q = build_ata(command, timeout=timeout, **kw)
    r = parse_ata_reply(_ioctl(be, n, IOCTL_ATA_PASS_THROUGH, q, len(q), what=what))
    if r is None:
        raise OSError(0, "%s : réponse vide" % what)
    if r["status"] & 0x21:                               # ERR ou DF
        raise OSError(0, "%s : refusée par le disque (état 0x%02X, erreur 0x%02X)" % (what, r["status"], r["error"]))
    return r


def _ata_text(words, a, b):
    raw = b"".join(struct.pack(">H", w) for w in words[a:b])
    return raw.decode("ascii", "replace").strip(" \0")


def parse_ata_identify(data):
    """IDENTIFY DEVICE (512 octets) → identité, sécurité ATA, sanitize, HPA/DCO, TRIM."""
    if len(data) < 512:
        return {}
    w = struct.unpack("<256H", bytes(data[:512]))
    if w[0] & 0x8000:                                     # périphérique ATAPI : pas d'effacement ATA
        return {}
    lba48 = bool(w[83] & 0x0400)
    sectors = (w[100] | w[101] << 16 | w[102] << 32 | w[103] << 48) if lba48 else (w[60] | w[61] << 16)
    sec = w[128]

    def minutes(v):
        if not v:
            return 0
        return ((v & 0x7FFF) if v & 0x8000 else (v & 0xFF)) * 2

    return {"model": _ata_text(w, 27, 47), "serial": _ata_text(w, 10, 20), "lba48": lba48, "sectors": sectors,
            "security_supported": bool(sec & 0x1) or bool(w[82] & 0x2), "security_enabled": bool(sec & 0x2),
            "locked": bool(sec & 0x4), "frozen": bool(sec & 0x8), "count_expired": bool(sec & 0x10),
            "enhanced_erase": bool(sec & 0x20), "erase_minutes": minutes(w[89]),
            "enhanced_minutes": minutes(w[90]),
            "sanitize": bool(w[59] & 0x1000), "sanitize_crypto": bool(w[59] & 0x1000 and w[59] & 0x2000),
            "sanitize_block": bool(w[59] & 0x1000 and w[59] & 0x8000),
            "hpa_supported": bool(w[82] & 0x0400), "dco_supported": bool(w[83] & 0x0800),
            "trim": bool(w[169] & 0x1), "rotation": w[217]}


def password_block(password=ATA_PASSWORD, enhanced=False, master=False):
    """Bloc de 512 octets des commandes SECURITY SET PASSWORD / ERASE UNIT / DISABLE PASSWORD."""
    ctl = (0x1 if master else 0) | (0x2 if enhanced else 0)
    pw = password.encode("ascii")[:32].ljust(32, b"\0")
    return struct.pack("<H", ctl) + pw + bytes(512 - 2 - 32)


def ata_identify(be, n):
    try:
        return parse_ata_identify(ata(be, n, ATA_IDENTIFY, "IDENTIFY DEVICE", device=0xA0, data_in=512)["data"])
    except OSError:
        return {}


FROZEN_HELP = ("sécurité ATA « gelée » (frozen) par le BIOS au démarrage : le disque refuse l'effacement intégré. "
               "Solutions : mettez l'ordinateur en veille puis réveillez-le ; ou débranchez puis rebranchez à chaud "
               "le câble d'alimentation du disque (jamais le disque système) ; ou démarrez sur la clé de secours "
               "Mosaïk. Relancez ensuite l'analyse")


# ── zones cachées HPA / DCO ──────────────────────────────────────────────────

def hidden_areas(be, n, ident=None):
    """État des zones cachées : {"current", "native", "dco", "hpa", "dco_hidden"} (secteurs) ou {}."""
    ident = ident if ident is not None else ata_identify(be, n)
    if not ident or not ident.get("hpa_supported"):
        return {}
    cur = ident["sectors"]
    try:
        native = ata(be, n, ATA_READ_NATIVE_MAX_EXT, "READ NATIVE MAX ADDRESS EXT", lba48=True)["lba"] + 1
    except OSError:
        return {}
    res = {"current": cur, "native": native, "hpa": native > cur, "dco": native, "dco_hidden": False}
    if ident.get("dco_supported"):
        try:
            d = ata(be, n, ATA_DCO, "DEVICE CONFIGURATION IDENTIFY", features=DCO_IDENTIFY, data_in=512)["data"]
            dmax = struct.unpack_from("<Q", d, 6)[0] + 1 if len(d) >= 14 else 0
            if dmax > native:
                res.update(dco=dmax, dco_hidden=True)
        except OSError:
            pass
    return res


def hidden_text(h):
    if not h:
        return {"hpa": "non vérifiable (disque non ATA ou commande filtrée par l'adaptateur)",
                "dco": "non vérifiable"}
    return {"hpa": "présente (%d secteurs cachés)" % (h["native"] - h["current"]) if h["hpa"] else "absente",
            "dco": "présente (%d secteurs cachés)" % (h["dco"] - h["native"]) if h["dco_hidden"] else "absente"}


def remove_hidden(be, n, h):
    """Retire HPA puis DCO (DCO RESTORE est refusé tant qu'une HPA existe). Renvoie {"hpa", "dco"}."""
    res = hidden_text(h)
    if not h:
        return res
    if h["hpa"]:
        try:        # la norme ATA exige READ NATIVE MAX ADDRESS EXT juste avant SET MAX ADDRESS EXT
            ata(be, n, ATA_READ_NATIVE_MAX_EXT, "READ NATIVE MAX ADDRESS EXT", lba48=True)
            ata(be, n, ATA_SET_MAX_EXT, "SET MAX ADDRESS EXT", lba=h["native"] - 1, count=0, lba48=True)
            res["hpa"] = "retirée (%d → %d secteurs)" % (h["current"], h["native"])
        except OSError as e:
            res["hpa"] = "échec du retrait : %s" % e
    if h["dco_hidden"]:
        try:
            ata(be, n, ATA_DCO, "DEVICE CONFIGURATION RESTORE", features=DCO_RESTORE)
            res["dco"] = "retirée (%d → %d secteurs)" % (h["native"], h["dco"])
        except OSError as e:
            res["dco"] = "échec du retrait : %s" % e
    return res


# ── ATA Security Erase et ATA Sanitize ───────────────────────────────────────

def ata_secure_erase(be, n, enhanced, timeout_s):
    """SECURITY SET PASSWORD → ERASE PREPARE → ERASE UNIT. Mot de passe retiré si l'effacement échoue."""
    ident = ata_identify(be, n)
    if not ident:
        raise _err("IDENTIFY DEVICE impossible : le pilote ou l'adaptateur bloque les commandes ATA")
    if ident["frozen"]:
        raise _err(FROZEN_HELP)
    if ident["locked"] or ident["count_expired"]:
        raise _err("sécurité ATA verrouillée par un mot de passe inconnu : utilisez la clé de secours Mosaïk")
    if enhanced and not ident["enhanced_erase"]:
        raise _err("ce disque n'annonce pas l'effacement ATA amélioré")
    try:
        ata(be, n, ATA_SEC_SET_PASSWORD, "SECURITY SET PASSWORD", data=password_block())
    except OSError as e:
        raise _err("le pilote Windows ou le disque refuse SECURITY SET PASSWORD (%s) : utilisez la clé de secours "
                   "Mosaïk ou l'outil du fabricant" % e)
    try:
        ata(be, n, ATA_SEC_ERASE_PREPARE, "SECURITY ERASE PREPARE")
        ata(be, n, ATA_SEC_ERASE_UNIT, "SECURITY ERASE UNIT", data=password_block(enhanced=enhanced),
            timeout=timeout_s)
    except OSError as e:
        try:
            ata(be, n, ATA_SEC_DISABLE, "SECURITY DISABLE PASSWORD", data=password_block())
            extra = "mot de passe temporaire retiré"
        except OSError:
            extra = "le disque peut rester verrouillé avec le mot de passe « %s »" % ATA_PASSWORD
        raise _err("ATA Security Erase a échoué (%s) ; %s" % (e, extra))
    after = ata_identify(be, n)
    if after.get("security_enabled"):          # normalement retiré par le disque après l'effacement
        try:
            ata(be, n, ATA_SEC_DISABLE, "SECURITY DISABLE PASSWORD", data=password_block())
        except OSError:
            pass
    return "ATA Security Erase %s (IOCTL_ATA_PASS_THROUGH)" % ("amélioré" if enhanced else "normal")


def parse_sanitize_status(r):
    """SANITIZE STATUS EXT → {"done", "running", "failed", "progress"}."""
    c = r["count"]
    return {"done": bool(c & 0x8000), "running": bool(c & 0x4000), "failed": bool(r["status"] & 0x01),
            "progress": (r["lba"] & 0xFFFF) * 100 // 65536}


def ata_sanitize(be, n, kind, timeout_s, on_progress=None, sleep=time.sleep):
    feat = {"crypto": SANITIZE_CRYPTO, "block": SANITIZE_BLOCK}[kind]
    try:
        ata(be, n, ATA_SANITIZE, "SANITIZE DEVICE", features=feat, lba=SANITIZE_KEYS[feat], lba48=True)
    except OSError as e:
        raise _err("le pilote Windows ou le disque refuse ATA Sanitize (%s)" % e)
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        q = build_ata(ATA_SANITIZE, features=SANITIZE_STATUS, lba48=True)
        try:
            st = parse_sanitize_status(parse_ata_reply(_ioctl(be, n, IOCTL_ATA_PASS_THROUGH, q, len(q),
                                                              what="SANITIZE STATUS EXT")))
        except (OSError, TypeError):
            st = None
        if st and st["failed"]:
            raise _err("le disque signale un échec de l'ATA Sanitize")
        if st and st["done"] and not st["running"]:
            return "ATA Sanitize %s (IOCTL_ATA_PASS_THROUGH)" % ("crypto scramble" if kind == "crypto" else "block erase")
        if on_progress and st:
            on_progress(st["progress"])
        sleep(2)
    raise _err("délai dépassé en attendant la fin de l'ATA Sanitize")


# ── NVMe : IOCTL_STORAGE_PROTOCOL_COMMAND ────────────────────────────────────

def nvme_sanitize_cdw10(action, ause=False, passes=1, ndas=False):
    """SANACT : 2 block erase, 3 overwrite, 4 crypto erase ; OWPASS sur 4 bits (0 = 16 passages)."""
    return (action & 0x7) | (0x8 if ause else 0) | ((passes & 0xF) << 4) | (0x200 if ndas else 0)


def nvme_format_cdw10(lbaf, ses, mset=0, pi=0, pil=0):
    """Format NVM : format LBA conservé (4 bits bas + 2 bits hauts), SES 1 = données, 2 = cryptographique."""
    return ((lbaf & 0xF) | ((mset & 1) << 4) | ((pi & 0x7) << 5) | ((pil & 1) << 8) | ((ses & 0x7) << 9)
            | (((lbaf >> 4) & 0x3) << 12))


def parse_nvme_identify_ns(data):
    """Identify Namespace → format LBA actif (à conserver lors du Format NVM)."""
    if len(data) < 384:
        return {}
    nsze, = struct.unpack_from("<Q", data, 0)
    flbas, dps = data[26], data[29]
    return {"nsze": nsze, "lbaf": (flbas & 0xF) | (((flbas >> 5) & 0x3) << 4), "mset": (flbas >> 4) & 1,
            "pi": dps & 0x7, "pil": (dps >> 3) & 1}


def build_nvme_admin(opcode, nsid=0, cdw10=0, cdw11=0, timeout=3600):
    """STORAGE_PROTOCOL_COMMAND + commande NVMe de 64 octets (sans transfert de données)."""
    head = struct.pack("<20I", 1, PROTOCOL_COMMAND_SIZE, 3, STORAGE_PROTOCOL_COMMAND_FLAG_ADAPTER_REQUEST, 0, 0,
                       64, 0, 0, 0, int(min(timeout, 0xFFFFFFFF)), 0, 0, 0,
                       STORAGE_PROTOCOL_SPECIFIC_NVME_ADMIN_COMMAND, 0, 0, 0, 0, 0)
    cmd = bytearray(64)
    struct.pack_into("<II", cmd, 0, opcode & 0xFF, nsid & 0xFFFFFFFF)
    struct.pack_into("<II", cmd, 40, cdw10 & 0xFFFFFFFF, cdw11 & 0xFFFFFFFF)
    return head + bytes(cmd)


def parse_protocol_command(buf):
    """→ (ReturnStatus, ErrorCode, FixedProtocolReturnData)."""
    if len(buf) < PROTOCOL_COMMAND_HEADER:
        return None, None, None
    st, code = struct.unpack_from("<II", buf, 16)
    fixed, = struct.unpack_from("<I", buf, 64)
    return st, code, fixed


def nvme_admin(be, n, opcode, nsid, cdw10, what, timeout=3600):
    q = build_nvme_admin(opcode, nsid, cdw10, 0, timeout)
    st, code, _ = parse_protocol_command(_ioctl(be, n, IOCTL_STORAGE_PROTOCOL_COMMAND, q, len(q), what=what))
    if st != 1:
        raise OSError(0, "%s : %s (code %s)" % (what, STORAGE_PROTOCOL_STATUS.get(st, "état %s" % st), code))
    return st


def nvme_format(be, n, crypto, cap, ns, timeout_s):
    """Format NVM avec Secure Erase Settings ; repli : IOCTL_STORAGE_REINITIALIZE_MEDIA sans option."""
    nsid = 0xFFFFFFFF if cap.get("fna", 0) & 0x1 else 1
    try:
        nvme_admin(be, n, NVME_ADMIN_FORMAT, nsid,
                   nvme_format_cdw10(ns["lbaf"], 2 if crypto else 1, ns["mset"], ns["pi"], ns["pil"]),
                   "Format NVM", timeout_s)
        return "Format NVM, Secure Erase Settings = %s (IOCTL_STORAGE_PROTOCOL_COMMAND)" % (
            "2 effacement cryptographique" if crypto else "1 effacement des données")
    except OSError as e:
        first = str(e)
    try:
        be.reinit_media(n, None, timeout_s)
    except OSError as e:
        raise _err("Format NVM refusé par le pilote Windows (%s) et IOCTL_STORAGE_REINITIALIZE_MEDIA aussi (%s) : "
                   "utilisez la clé de secours Mosaïk ou l'outil du fabricant" % (first, e))
    return ("IOCTL_STORAGE_REINITIALIZE_MEDIA (effacement confié au contrôleur par le pilote Windows) — "
            "Format NVM direct refusé : %s" % first)


def nvme_sanitize_overwrite(be, n, timeout_s):
    try:
        nvme_admin(be, n, NVME_ADMIN_SANITIZE, 0, nvme_sanitize_cdw10(3, passes=1), "Sanitize overwrite", timeout_s)
    except OSError as e:
        raise _err("le pilote Windows refuse le Sanitize « overwrite » (%s) : choisissez le sanitize cryptographique "
                   "ou par blocs, ou utilisez la clé de secours Mosaïk" % e)
    return "NVMe Sanitize overwrite (IOCTL_STORAGE_PROTOCOL_COMMAND)"


# ── TRIM du disque entier ────────────────────────────────────────────────────

def build_trim(ranges=None):
    """DEVICE_MANAGE_DATA_SET_ATTRIBUTES (28 octets) ; sans plages : tout le disque."""
    if not ranges:
        return struct.pack("<7I", 28, DSM_ACTION_TRIM, DSM_FLAG_ENTIRE, 0, 0, 0, 0)
    body = b"".join(struct.pack("<qQ", a, b) for a, b in ranges)
    return struct.pack("<7I", 28, DSM_ACTION_TRIM, 0, 0, 0, 32, len(body)) + bytes(4) + body


def trim_all(be, n, size, chunk=1 << 30, per_call=256):
    """TRIM de tout le disque. Renvoie (statut, détail) ; jamais d'exception (étape complémentaire)."""
    try:
        _ioctl(be, n, IOCTL_STORAGE_MANAGE_DATA_SET_ATTRIBUTES, build_trim(), 0, what="TRIM du disque entier")
        return "ok", "TRIM du disque entier (IOCTL_STORAGE_MANAGE_DATA_SET_ATTRIBUTES)"
    except OSError as e:
        first = e
    try:
        ranges = [(o, min(chunk, size - o)) for o in range(0, size, chunk)]
        for i in range(0, len(ranges), per_call):
            _ioctl(be, n, IOCTL_STORAGE_MANAGE_DATA_SET_ATTRIBUTES, build_trim(ranges[i:i + per_call]), 0,
                   what="TRIM par plages")
        return "ok", "TRIM de %d plages couvrant tout le disque" % len(ranges)
    except OSError as e:
        return "ignoré", "TRIM refusé par le pilote ou l'adaptateur (%s ; %s)" % (first, e)


# ── tables de partitions, état du disque ─────────────────────────────────────

def edge_ranges(size, sector):
    """(début, longueur) des premiers et derniers Mio, alignés sur le secteur."""
    sector = sector or 512
    usable = size - size % sector
    span = min(EDGE, usable)
    tail = max(0, (usable - span) // sector * sector)
    return [(0, span)] + ([(tail, usable - tail)] if tail >= span else
                          [(span, usable - span)] if usable > span else [])


def table_signatures(head, tail, sector):
    """MBR (55 AA), GPT principale (« EFI PART » au secteur 1) et GPT de secours (dernier secteur)."""
    sector = sector or 512
    return {"mbr": len(head) >= 512 and head[510:512] == b"\x55\xAA",
            "gpt": len(head) >= sector + 8 and head[sector:sector + 8] == b"EFI PART",
            "gpt_backup": len(tail) >= sector and tail[-sector:-sector + 8] == b"EFI PART"}


def _read_range(d, off, length, step=1 << 16):
    out = bytearray()
    while len(out) < length:
        chunk = d.read_at(off + len(out), min(step, length - len(out)))
        if not chunk:
            raise OSError("lecture courte à %d" % (off + len(out)))
        out += chunk
    return bytes(out)


def read_edges(be, n, size, sector):
    """Contenu des premiers et derniers Mio (ou None si illisible)."""
    rr = edge_ranges(size, sector)
    try:
        with be.open_disk(n) as d:
            parts = [_read_range(d, o, ln) for o, ln in rr]
    except OSError:
        return None, None
    return parts[0], (parts[-1] if len(parts) > 1 else parts[0])


def partition_style(v):
    return {"0": "RAW", "1": "MBR", "2": "GPT"}.get(str(v), str(v or "inconnu").upper())


def disk_state(be, n, size, sector):
    """État avant/après : style de partition (Get-Disk), volumes, signatures, premiers/derniers Mio."""
    cache = getattr(be, "_cache", None)
    if isinstance(cache, dict):
        cache.pop("storage", None)
    from turbo import sanitize_win as w
    st = w.normalize_storage(be.storage()) or {}
    d = next((x for x in st.get("disks") or () if w.as_int(x.get("Number"), -1) == n), {})
    head, tail = read_edges(be, n, size, sector)
    sig = table_signatures(head or b"", tail or b"", sector)
    vols = [w._vol_name(v) for v in w.disk_volumes(n, be)]
    return {"partition_style": partition_style(d.get("PartitionStyle")) if d else "inconnu",
            "volumes": vols, "mbr": sig["mbr"], "gpt": sig["gpt"], "gpt_backup": sig["gpt_backup"],
            "edges_zero": None if head is None else not (head.strip(b"\0") or tail.strip(b"\0")),
            "edges_sha256": None if head is None else hashlib.sha256(head + tail).hexdigest()}


def state_text(s):
    if not s:
        return "inconnu"
    tables = [lab for k, lab in (("mbr", "MBR"), ("gpt", "GPT principale"), ("gpt_backup", "GPT de secours"))
              if s.get(k)]
    return "style %s ; tables : %s ; volumes : %s ; premiers/derniers Mio %s" % (
        s.get("partition_style"), ", ".join(tables) or "aucune",
        ", ".join(s.get("volumes") or ()) or "aucun",
        "illisibles" if s.get("edges_zero") is None else "à zéro" if s["edges_zero"] else "non vides")


def wipe_tables(be, n, size, sector):
    """Met à zéro MBR, GPT principale et GPT de secours (premiers et derniers Mio), puis supprime la
    disposition connue de Windows. Renvoie (statut, détail) ; statut « repli » : Clear-Disk à faire."""
    try:
        with be.open_disk(n, write=True) as d:
            for off, ln in edge_ranges(size, sector):
                d.write_at(off, bytes(ln))
            d.flush()
    except OSError as e:
        return "repli", "écriture des tables impossible (%s)" % e
    try:
        _ioctl(be, n, IOCTL_DISK_DELETE_DRIVE_LAYOUT, None, 0, what="IOCTL_DISK_DELETE_DRIVE_LAYOUT")
        extra = " + IOCTL_DISK_DELETE_DRIVE_LAYOUT"
    except OSError:
        extra = ""
    be.update_properties(n)
    return "ok", "MBR, GPT principale et GPT de secours mises à zéro (premiers et derniers %d Kio)%s" % (
        EDGE >> 10, extra)


def clear_disk_ps(be, n):
    rc, out, err = _ps(be, "try { Clear-Disk -Number %d -RemoveData -RemoveOEM -Confirm:$false -ErrorAction Stop; "
                           "exit 0 } catch { Write-Output $_.Exception.Message; exit 1 }" % int(n), 300)
    return ("ok", "Clear-Disk -RemoveData -RemoveOEM (PowerShell)") if rc == 0 else \
        ("échec", "Clear-Disk a échoué : %s" % ((out + err).strip()[-200:] or "?"))


def build_create_disk_gpt(disk_id=None, max_parts=128):
    """CREATE_DISK (style GPT) : PartitionStyle, DiskId (GUID), MaxPartitionCount."""
    gid = (disk_id or uuid.uuid4()).bytes_le
    return struct.pack("<I", 1) + gid + struct.pack("<I", max_parts)


def init_gpt(be, n):
    """Initialise en GPT vierge : IOCTL_DISK_CREATE_DISK, sinon Initialize-Disk (disque en ligne)."""
    try:
        _ioctl(be, n, IOCTL_DISK_CREATE_DISK, build_create_disk_gpt(), 0, what="IOCTL_DISK_CREATE_DISK")
        be.update_properties(n)
        return "ok", "disque initialisé en GPT vierge (IOCTL_DISK_CREATE_DISK)"
    except OSError as e:
        first = e
    rc, out, err = _ps(be, "try { Initialize-Disk -Number %d -PartitionStyle GPT -ErrorAction Stop; exit 0 } "
                           "catch { Write-Output $_.Exception.Message; exit 1 }" % int(n), 120)
    if rc == 0:
        return "ok", "disque initialisé en GPT vierge (Initialize-Disk)"
    return "échec", "initialisation GPT impossible (%s ; %s) : Gestion des disques > Initialiser le disque" % (
        first, (out + err).strip()[-200:] or "?")


# ── vérification complète ────────────────────────────────────────────────────

def full_zero_check(be, n, size, sector, progress=None, should_stop=None, block=4 << 20):
    """Relit tout le disque : {"ok", "read", "nonzero_blocks", "first_nonzero", "unreadable"}."""
    sector = sector or 512
    usable = size - size % sector
    block = max(sector, block // sector * sector)
    res = {"read": 0, "nonzero_blocks": 0, "first_nonzero": None, "unreadable": 0}
    t0 = time.time()
    with be.open_disk(n) as d:
        off = 0
        while off < usable:
            if should_stop and should_stop():
                from turbo.sanitize_win import Stopped
                raise Stopped()
            ln = min(block, usable - off)
            try:
                data = _read_range(d, off, ln, ln)
                if data.strip(b"\0"):
                    res["nonzero_blocks"] += 1
                    if res["first_nonzero"] is None:          # position exacte du premier octet non nul
                        res["first_nonzero"] = off + len(data) - len(data.lstrip(b"\0"))
            except OSError:
                res["unreadable"] += 1
            off += ln
            res["read"] = off
            if progress:
                el = max(1e-6, time.time() - t0)
                progress({"pass": 1, "passes": 1, "pass_label": "relecture", "done": off, "total": usable,
                          "pct": round(off * 100.0 / usable, 1) if usable else 100.0, "speed": int(off / el),
                          "eta": int((usable - off) / (off / el)) if off else None})
    res["ok"] = res["nonzero_blocks"] == 0 and res["unreadable"] == 0
    return res
