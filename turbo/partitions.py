"""Analyse et réparation des tables de partitions (MBR / GPT / APM), à la façon de TestDisk.

Python pur, lecture seule sur la source. Fonctions principales :
  - analyze(reader)        : lit le MBR, les partitions étendues, la GPT (en-tête principal
                             ET de secours, contrôles CRC32) et la table Apple (APM : Mac anciens, iPod),
                             détecte le système de fichiers de chaque partition et liste les anomalies ;
  - scan(reader, deep)     : recherche des partitions perdues par leurs secteurs de démarrage
                             (NTFS, FAT12/16/32, exFAT, ext2/3/4, Btrfs) et leurs copies de secours ;
  - build_mbr / build_gpt  : fabrique une table neuve à partir des partitions choisies ;
  - gpt_from_backup        : reconstruit la GPT principale à partir de la copie de secours ;
  - write_tables(...)      : écrit la table réparée UNIQUEMENT dans un fichier image ou dans
                             des fichiers .bin exportés — jamais sur un disque physique.

`reader` : tout objet qui expose read(offset, n) -> bytes et size (Source de mosaik.py,
FileReader ci-dessous…).
"""
import os
import struct
import uuid
import zlib

SECTOR = 512

MBR_TYPES = {
    0x00: "vide", 0x01: "FAT12", 0x04: "FAT16 (<32 Mo)", 0x05: "étendue", 0x06: "FAT16",
    0x07: "NTFS / exFAT", 0x0B: "FAT32 (CHS)", 0x0C: "FAT32 (LBA)", 0x0E: "FAT16 (LBA)",
    0x0F: "étendue (LBA)", 0x11: "FAT12 cachée", 0x12: "diagnostic constructeur", 0x17: "NTFS cachée",
    0x1B: "FAT32 cachée", 0x1C: "FAT32 cachée (LBA)", 0x27: "récupération Windows", 0x82: "Linux swap",
    0x83: "Linux", 0x85: "Linux étendue", 0x8E: "Linux LVM", 0xA5: "FreeBSD", 0xA8: "macOS UFS",
    0xAF: "macOS HFS+", 0xEE: "GPT (protection)", 0xEF: "EFI (FAT)", 0xFD: "Linux RAID",
}
EXTENDED = (0x05, 0x0F, 0x85)

GPT_TYPES = {
    "c12a7328-f81f-11d2-ba4b-00a0c93ec93b": "Partition système EFI",
    "e3c9e316-0b5c-4db8-817d-f92df00215ae": "Réservée Microsoft (MSR)",
    "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7": "Données de base Microsoft",
    "de94bba4-06d1-4d40-a16a-bfd50179d6ac": "Récupération Windows",
    "5808c8aa-7e8f-42e0-85d2-e1e90434cfb3": "Métadonnées LDM",
    "af9b60a0-1431-4f62-bc68-3311714a69ad": "Données LDM",
    "0fc63daf-8483-4772-8e79-3d69d8477de4": "Données Linux",
    "0657fd6d-a4ab-43c4-84e5-0933c84b4f4f": "Linux swap",
    "e6d6d379-f507-44c2-a23c-238f2a3df928": "Linux LVM",
    "a19d880f-05fc-4d3b-a006-743f0f84911e": "Linux RAID",
    "4f68bce3-e8cd-4db1-96e7-fbcaf984b709": "Racine Linux x86-64",
    "933ac7e1-2eb4-4f13-b844-0e14e2aef915": "/home Linux",
    "bc13c2ff-59e6-4262-a352-b275fd6f7172": "/boot Linux (XBOOTLDR)",
    "48465300-0000-11aa-aa11-00306543ecac": "Apple HFS+",
    "7c3457ef-0000-11aa-aa11-00306543ecac": "Apple APFS",
    "21686148-6449-6e6f-744e-656564454649": "Amorçage BIOS",
}
GPT_BASIC_DATA = "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7"
GPT_LINUX_DATA = "0fc63daf-8483-4772-8e79-3d69d8477de4"
GPT_LINUX_SWAP = "0657fd6d-a4ab-43c4-84e5-0933c84b4f4f"
GPT_ESP = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"


class FileReader:
    """Lecteur minimal en lecture seule pour un fichier image (tests, outils)."""

    def __init__(self, path):
        from turbo.sector_reader import device_size
        self.path = path
        self.fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        self.size = device_size(self.fd, path)

    def read(self, off, n):
        from turbo.sector_reader import aligned_pread     # disques bruts Windows : lectures alignées
        if off < 0 or off >= self.size or n <= 0:
            return b""
        n = min(n, self.size - off)
        return aligned_pread(self.fd, off, n)

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _safe_read(reader, off, n):
    if off < 0 or n <= 0:
        return b""
    try:
        b = reader.read(off, n)
    except OSError:
        return b""
    return b or b""


class _Tracked:
    """Enveloppe d'un lecteur qui note les zones illisibles (OSError) au lieu de les taire."""

    def __init__(self, reader, keep=5):
        self.r, self.size = reader, reader.size
        self.bad, self.first, self.keep = 0, [], keep

    def read(self, off, n):
        try:
            return self.r.read(off, n)
        except OSError:
            self.bad += 1
            if len(self.first) < self.keep:
                self.first.append(off)
            raise


def human(n):
    n = float(n)
    for u in ("o", "Ko", "Mo", "Go", "To"):
        if abs(n) < 1024 or u == "To":
            return ("%.1f %s" % (n, u)).replace(".0 ", " ")
        n /= 1024.0


# ─────────────────────────────────────────────────────────────────────────────
#  Détection du système de fichiers au début d'une partition
# ─────────────────────────────────────────────────────────────────────────────

def probe_fs(reader, off):
    """Identifie le système de fichiers à l'octet `off`. Renvoie (nom, taille_en_octets|None, étiquette).
    Un secteur de démarrage incohérent ou tronqué donne (None, None, "") au lieu d'une exception."""
    try:
        return _probe_fs(reader, off)
    except (struct.error, IndexError, UnicodeDecodeError, ValueError):
        return None, None, ""


def _probe_fs(reader, off):
    b = _safe_read(reader, off, 4096)
    if len(b) < 512:
        return None, None, ""
    if b[3:11] == b"NTFS    ":
        bps = struct.unpack_from("<H", b, 11)[0] or 512
        total = struct.unpack_from("<Q", b, 0x28)[0]
        return "NTFS", (total + 1) * bps, ""
    if b[3:11] == b"EXFAT   ":
        shift = b[108] if 9 <= b[108] <= 12 else 9
        return "exFAT", struct.unpack_from("<Q", b, 72)[0] << shift, ""
    if b[3:11] == b"-FVE-FS-":
        return "BitLocker", None, ""
    if b[510:512] == b"\x55\xaa" and (b[0] in (0xEB, 0xE9)):
        bps = struct.unpack_from("<H", b, 11)[0]
        if bps in (512, 1024, 2048, 4096) and b[13] and not (b[13] & (b[13] - 1)):
            t16, t32 = struct.unpack_from("<H", b, 19)[0], struct.unpack_from("<I", b, 32)[0]
            total = t16 or t32
            if b[82:90] == b"FAT32   ":
                return "FAT32", total * bps, b[71:82].decode("latin-1").strip()
            if b[54:62] in (b"FAT16   ", b"FAT12   ", b"FAT     "):
                kind = "FAT16" if b[54:62] == b"FAT     " else b[54:62].decode().strip()
                return kind, total * bps, b[43:54].decode("latin-1").strip()
    if b[0:6] == b"LUKS\xba\xbe":
        return "LUKS (chiffré)", None, ""
    if len(b) >= 1024 + 1280 and struct.unpack_from("<I", b, 1024)[0] == 0xF2F52010:
        lbs, lbps = struct.unpack_from("<II", b, 1024 + 16)[0], struct.unpack_from("<I", b, 1024 + 20)[0]
        blocks = struct.unpack_from("<Q", b, 1024 + 36)[0]
        if 12 <= lbs <= 16 and lbps == 9 and blocks:
            return "F2FS", blocks << lbs, b[1024 + 124:1024 + 124 + 128].decode("utf-16-le", "replace").split("\0")[0]
    if len(b) >= 1024 + 0x78 and b[1024 + 56:1024 + 58] == b"\x53\xef":
        sb = b[1024:]
        blocks = struct.unpack_from("<I", sb, 4)[0]
        log = struct.unpack_from("<I", sb, 24)[0]
        if log <= 6 and blocks:
            compat, incompat = struct.unpack_from("<I", sb, 92)[0], struct.unpack_from("<I", sb, 96)[0]
            kind = "ext4" if incompat & 0x2C0 else ("ext3" if compat & 0x4 else "ext2")
            label = sb[120:136].split(b"\0")[0].decode("utf-8", "replace")
            return kind, blocks * (1024 << log), label
    if b[0:4] == b"XFSB":
        bs = struct.unpack_from(">I", b, 4)[0]
        return "XFS", struct.unpack_from(">Q", b, 8)[0] * bs, ""
    if b[1024:1026] == b"BD" and len(b) >= 1024 + 162:            # HFS classique (MDB 0x4244)
        nal, abs_, st = (struct.unpack_from(">H", b, 1024 + 18)[0], struct.unpack_from(">I", b, 1024 + 20)[0],
                         struct.unpack_from(">H", b, 1024 + 28)[0])
        if nal and abs_ >= 512 and abs_ % 512 == 0:
            label = b[1024 + 37:1024 + 37 + min(b[1024 + 36], 27)].decode("mac_roman", "replace")
            if b[1024 + 124:1024 + 126] in (b"H+", b"HX"):         # HFS+ dans un conteneur HFS (wrapper)
                return "HFS+", None, label
            return "HFS", st * 512 + nal * abs_ + 1024, label
    if b[1024:1026] == b"\xd2\xd7" and len(b) >= 1024 + 64:        # MFS (disquettes Macintosh de 1984)
        nal, abs_ = struct.unpack_from(">H", b, 1024 + 18)[0], struct.unpack_from(">I", b, 1024 + 20)[0]
        if nal and abs_ >= 512 and abs_ % 512 == 0:
            return "MFS", struct.unpack_from(">H", b, 1024 + 28)[0] * 512 + nal * abs_, \
                b[1024 + 37:1024 + 37 + min(b[1024 + 36], 27)].decode("mac_roman", "replace")
    if b[1024:1026] in (b"H+", b"HX"):
        return "HFS+", None, ""
    if b[32:36] == b"NXSB":
        return "APFS", None, ""
    if b[4086:4096] in (b"SWAPSPACE2", b"SWAP-SPACE"):
        return "Linux swap", None, ""
    b2 = _safe_read(reader, off + 0x10000, 0x100)
    if b2[0x40:0x48] == b"_BHRfS_M" and len(b2) >= 0x78:
        label = _safe_read(reader, off + 0x10000 + 0x12B, 256).split(b"\0")[0].decode("utf-8", "replace")
        return "Btrfs", struct.unpack_from("<Q", b2, 0x70)[0], label
    b3 = _safe_read(reader, off + 0x8000, 8)
    if b3[1:6] == b"CD001":
        return "ISO 9660", None, ""
    return None, None, ""


# ─────────────────────────────────────────────────────────────────────────────
#  Lecture des tables
# ─────────────────────────────────────────────────────────────────────────────

APM_TYPES = {
    "Apple_partition_map": "Table de partitions Apple", "Apple_HFS": "Apple HFS / HFS+", "Apple_HFSX": "Apple HFSX",
    "Apple_MFS": "Apple MFS", "Apple_UNIX_SVR2": "A/UX (Unix Apple)", "Apple_PRODOS": "Apple ProDOS",
    "Apple_Driver": "Pilote Apple", "Apple_Driver43": "Pilote Apple (SCSI)", "Apple_Driver_ATA": "Pilote Apple (ATA)",
    "Apple_Driver_ATAPI": "Pilote Apple (ATAPI)", "Apple_Driver_IOKit": "Pilote Apple (IOKit)",
    "Apple_Driver_iPod": "Pilote iPod", "Apple_FWDriver": "Pilote FireWire", "Apple_MDFW": "Micrologiciel iPod",
    "Apple_Loader": "Chargeur Apple", "Apple_Boot": "Amorçage Apple", "Apple_Patches": "Correctifs Apple",
    "Apple_Scratch": "Zone temporaire Apple", "Apple_Free": "Espace libre", "Apple_Void": "Inutilisée",
    "Apple_Extra": "Réservée Apple", "DOS_FAT_12": "FAT12", "DOS_FAT_16": "FAT16", "DOS_FAT_32": "FAT32",
}
APM_DATA = ("Apple_HFS", "Apple_HFSX", "Apple_MFS", "Apple_UNIX_SVR2", "Apple_PRODOS", "DOS_FAT_12", "DOS_FAT_16",
            "DOS_FAT_32", "Apple_Scratch")
APM_MAX_ENTRIES = 128


def read_apm(reader):
    """Table de partitions Apple (APM : Mac PowerPC, iPod, disquettes et disques anciens).

    Bloc 0 : descripteur « ER » (taille de bloc) ; blocs suivants : entrées « PM ». Renvoie None si le
    support n'en a pas, sinon {block_size, ddm, entries, problems}. Entrée : {index, start, size, name,
    apm_type, type, status} (octets). Jamais d'exception : une entrée illisible est signalée et la lecture s'arrête."""
    s0 = _safe_read(reader, 0, SECTOR)
    if len(s0) < SECTOR:
        return None
    ddm = s0[0:2] == b"ER"
    cands = []
    for bs in ((struct.unpack_from(">H", s0, 2)[0] if ddm else 0), 512, 2048, 4096):
        if bs in (512, 1024, 2048, 4096) and bs not in cands:
            cands.append(bs)
    for bs in cands:
        first = _safe_read(reader, bs, SECTOR)
        if len(first) == SECTOR and first[0:2] == b"PM" and first[2:4] == b"\0\0":
            break
    else:
        return None
    count = struct.unpack_from(">I", first, 4)[0]
    out = {"block_size": bs, "ddm": ddm, "entries": [], "problems": []}
    if not 1 <= count <= APM_MAX_ENTRIES:
        out["problems"].append("Table Apple (APM) : nombre d'entrées aberrant (%d) ; lecture limitée à %d."
                               % (count, APM_MAX_ENTRIES))
        count = min(max(count, 1), APM_MAX_ENTRIES)
    for i in range(count):
        e = first if i == 0 else _safe_read(reader, (1 + i) * bs, SECTOR)
        if len(e) < SECTOR or e[0:2] != b"PM":
            out["problems"].append("Table Apple (APM) : entrée %d illisible ou sans signature « PM »." % (i + 1))
            break
        start, nblk = struct.unpack_from(">II", e, 8)
        typ = e[48:80].split(b"\0")[0].decode("latin-1")
        out["entries"].append({"index": i + 1, "start": start * bs, "size": nblk * bs,
                               "name": e[16:48].split(b"\0")[0].decode("latin-1"), "apm_type": typ,
                               "type": APM_TYPES.get(typ, typ or "type inconnu"),
                               "status": struct.unpack_from(">I", e, 88)[0]})
    return out


def _mbr_entries(sec):
    out = []
    for i in range(4):
        e = sec[446 + 16 * i:446 + 16 * (i + 1)]
        boot, ptype = e[0], e[4]
        lba, n = struct.unpack_from("<II", e, 8)
        out.append({"index": i + 1, "boot": boot, "type": ptype, "lba": lba, "sectors": n})
    return out


def _guid(b):
    return str(uuid.UUID(bytes_le=bytes(b)))


def _guid_bytes(s):
    return uuid.UUID(s).bytes_le


def read_gpt_header(reader, lba, ss):
    """En-tête GPT au LBA donné. Renvoie dict (avec 'header_ok', 'entries_ok') ou None."""
    if lba < 0:
        return None
    h = _safe_read(reader, lba * ss, ss)
    if len(h) < 92 or h[:8] != b"EFI PART":
        return None
    hsize = struct.unpack_from("<I", h, 12)[0]
    if not 92 <= hsize <= ss:
        return None
    crc = struct.unpack_from("<I", h, 16)[0]
    zh = bytearray(h[:hsize])
    zh[16:20] = b"\0\0\0\0"
    my_lba, alt_lba, first, last = struct.unpack_from("<QQQQ", h, 24)
    elba, count, esize, ecrc = struct.unpack_from("<QIII", h, 72)
    d = {"lba": my_lba, "alt": alt_lba, "first": first, "last": last, "disk_guid": _guid(h[56:72]),
         "entries_lba": elba, "count": count, "esize": esize, "header_ok": zlib.crc32(bytes(zh)) == crc,
         "raw": bytes(h[:hsize]), "entries": [], "entries_ok": False, "absurd": None}
    if not (0 < count <= 4096 and 128 <= esize <= 4096 and esize % 8 == 0):
        d["absurd"] = "%d entrées de %d octets" % (count, esize)
        return d
    raw = _safe_read(reader, elba * ss, count * esize)
    d["entries_ok"] = len(raw) == count * esize and zlib.crc32(raw) == ecrc
    if len(raw) < count * esize:
        d["short"] = "%d octets lus sur %d" % (len(raw), count * esize)
    d["entries_raw"] = raw
    for i in range(min(count, len(raw) // esize)):
        e = raw[i * esize:(i + 1) * esize]
        if e[:16] == bytes(16):
            continue
        tg = _guid(e[:16])
        f, l_ = struct.unpack_from("<QQ", e, 32)
        name = e[56:128].decode("utf-16-le", "replace").split("\0")[0]
        d["entries"].append({"index": i + 1, "type_guid": tg, "type": GPT_TYPES.get(tg, "Type " + tg),
                             "guid": _guid(e[16:32]), "lba": f, "sectors": l_ - f + 1 if l_ >= f else 0,
                             "attrs": struct.unpack_from("<Q", e, 48)[0], "name": name})
    return d


def _ebr_chain(reader, ext_lba, ss, limit=128, problems=None):
    """Partitions logiques d'une partition étendue (chaîne d'EBR).

    Chaîne en boucle, EBR illisible ou hors du disque, chaîne trop longue : la lecture s'arrête,
    les partitions déjà trouvées sont gardées et la raison est ajoutée à `problems`."""
    out, cur, seen = [], ext_lba, set()
    last = reader.size // ss if reader.size else None
    note = problems.append if problems is not None else (lambda _m: None)
    while cur:
        if cur in seen:
            note("Partitions logiques : la chaîne des EBR boucle sur le secteur %d ; lecture arrêtée après "
                 "%d partition(s)." % (cur, len(out)))
            break
        if len(out) >= limit:
            note("Partitions logiques : plus de %d EBR, chaîne tronquée (structure probablement corrompue)." % limit)
            break
        if last is not None and cur >= last:
            note("Partitions logiques : EBR au secteur %d, au-delà de la fin du disque ; partitions suivantes "
                 "ignorées." % cur)
            break
        seen.add(cur)
        s = _safe_read(reader, cur * ss, ss)
        if len(s) < 512 or s[510:512] != b"\x55\xaa":
            note("Partitions logiques : EBR illisible ou invalide au secteur %d ; partitions suivantes "
                 "ignorées." % cur)
            break
        e = _mbr_entries(s)
        if e[0]["type"]:
            out.append({"lba": cur + e[0]["lba"], "sectors": e[0]["sectors"], "type": e[0]["type"]})
        if e[1]["type"] in EXTENDED and e[1]["lba"]:
            cur = ext_lba + e[1]["lba"]
        else:
            break
    return out


def analyze(reader, probe=True):
    """Analyse complète : type de table, partitions, systèmes de fichiers, anomalies.

    Les zones illisibles, une GPT aberrante ou une chaîne d'EBR en boucle n'interrompent pas
    l'analyse : elles sont listées dans `problems` (que l'interface journalise en WARN)."""
    reader = _Tracked(reader)
    res = _analyze(reader, probe)
    if reader.bad:
        res["problems"].append("%d zone(s) illisible(s) pendant l'analyse (premières : %s)." % (
            reader.bad, ", ".join("octet %d" % o for o in reader.first) + ("…" if reader.bad > len(reader.first) else "")))
        res["ok"] = False
    return res


def _analyze(reader, probe):
    size = reader.size
    res = {"size": size, "scheme": "aucune", "sector_size": SECTOR, "partitions": [], "problems": [],
           "notes": [], "gpt": None, "gpt_backup": None, "mbr_signature": False}
    s0 = _safe_read(reader, 0, SECTOR)
    if len(s0) < 512:
        res["problems"].append("Impossible de lire le premier secteur du support.")
        return res
    res["mbr_signature"] = s0[510:512] == b"\x55\xaa"
    fs0, _sz, _lb = probe_fs(reader, 0) if probe else (None, None, "")
    entries = _mbr_entries(s0) if res["mbr_signature"] else []
    protective = any(e["type"] == 0xEE for e in entries)
    apm = read_apm(reader) if (s0[0:2] == b"ER" or not any(e["type"] for e in entries)) and not protective else None
    # GPT : essai en 512 puis 4096 octets par secteur
    gpt = None
    for ss in (512, 4096):
        gpt = read_gpt_header(reader, 1, ss)
        if gpt:
            res["sector_size"] = ss
            break
    ss = res["sector_size"]
    last_lba = size // ss - 1
    backup = None
    if gpt and gpt.get("alt"):
        backup = read_gpt_header(reader, gpt["alt"], ss)
    if not backup or not backup["header_ok"]:
        b2 = read_gpt_header(reader, last_lba, ss)
        backup = b2 or backup
    if not gpt and protective:
        # en-tête principal détruit : on cherche la copie de secours en fin de disque
        for cand_ss in (512, 4096):
            b2 = read_gpt_header(reader, size // cand_ss - 1, cand_ss)
            if b2:
                backup, res["sector_size"], ss = b2, cand_ss, cand_ss
                last_lba = size // ss - 1
                break
    res["gpt"] = _strip(gpt)
    res["gpt_backup"] = _strip(backup)
    parts = []
    if gpt or (protective and backup):
        res["scheme"] = "GPT"
        good = gpt if gpt and gpt["header_ok"] and gpt["entries_ok"] else (
            backup if backup and backup["header_ok"] and backup["entries_ok"] else gpt or backup)
        if not gpt:
            res["problems"].append("En-tête GPT principal absent ou détruit (LBA 1) : la copie de secours "
                                   "en fin de disque est utilisée. Réparation possible.")
        elif not gpt["header_ok"]:
            res["problems"].append("En-tête GPT principal corrompu (CRC32 invalide).")
        elif not gpt["entries_ok"]:
            res["problems"].append("Table des partitions GPT principale corrompue (CRC32 invalide).")
        if not backup:
            res["problems"].append("Copie de secours de la GPT introuvable en fin de disque "
                                   "(disque cloné vers un support plus grand, ou fin de disque abîmée).")
        elif not (backup["header_ok"] and backup["entries_ok"]):
            res["problems"].append("Copie de secours de la GPT corrompue.")
        elif gpt and gpt["header_ok"] and gpt["entries_ok"] and \
                gpt.get("entries_raw") != backup.get("entries_raw"):
            res["problems"].append("La GPT principale et sa copie de secours ne contiennent pas les mêmes partitions.")
        if gpt and gpt.get("alt") and gpt["alt"] != last_lba:
            res["notes"].append("La GPT de secours n'est pas au dernier secteur (LBA %d au lieu de %d)."
                                % (gpt["alt"], last_lba))
        for which, g in (("principale", gpt), ("de secours", backup)):
            if g and g.get("absurd"):
                res["problems"].append("GPT %s : nombre ou taille des entrées aberrant (%s) ; table ignorée."
                                       % (which, g["absurd"]))
            elif g and g.get("short"):
                res["problems"].append("GPT %s : table des entrées tronquée ou illisible (%s)." % (which, g["short"]))
        if not res["mbr_signature"] or not protective:
            res["problems"].append("MBR de protection absent : certains systèmes ne reconnaîtront pas le disque.")
        for e in (good or {}).get("entries", []):
            parts.append({"index": e["index"], "start": e["lba"] * ss, "size": e["sectors"] * ss,
                          "type": e["type"], "type_code": e["type_guid"], "name": e["name"], "logical": False,
                          "boot": False})
    elif apm and apm["entries"]:
        res["scheme"] = "APM"
        res["notes"].append("Table de partitions Apple (APM) : blocs de %d octets (Mac anciens, iPod)." % apm["block_size"])
        res["problems"] += apm["problems"]
        for e in apm["entries"]:
            if e["apm_type"] == "Apple_Free" or not e["size"]:
                continue
            parts.append({"index": e["index"], "start": e["start"], "size": e["size"], "type": e["type"],
                          "type_code": e["apm_type"], "name": e["name"], "logical": False, "boot": bool(e["status"] & 0x8),
                          "system": e["apm_type"] not in APM_DATA})
    elif res["mbr_signature"] and any(e["type"] for e in entries) and not fs0:
        res["scheme"] = "MBR"
        for e in entries:
            if not e["type"]:
                continue
            if e["type"] in EXTENDED:
                for j, lg in enumerate(_ebr_chain(reader, e["lba"], ss, problems=res["problems"])):
                    parts.append({"index": 5 + j, "start": lg["lba"] * ss, "size": lg["sectors"] * ss,
                                  "type": MBR_TYPES.get(lg["type"], "type 0x%02X" % lg["type"]),
                                  "type_code": "0x%02X" % lg["type"], "name": "", "logical": True, "boot": False})
                continue
            if e["boot"] not in (0x00, 0x80):
                res["problems"].append("Partition %d : indicateur d'amorçage invalide (0x%02X)." % (e["index"], e["boot"]))
            parts.append({"index": e["index"], "start": e["lba"] * ss, "size": e["sectors"] * ss,
                          "type": MBR_TYPES.get(e["type"], "type 0x%02X" % e["type"]),
                          "type_code": "0x%02X" % e["type"], "name": "", "logical": False, "boot": e["boot"] == 0x80})
    elif fs0:
        res["scheme"] = "volume"
        res["notes"].append("Pas de table de partitions : le support contient directement un système de "
                            "fichiers %s (partition seule, clé formatée « sans partition » ou image de volume)." % fs0)
        parts.append({"index": 0, "start": 0, "size": size, "type": fs0, "type_code": "", "name": "",
                      "logical": False, "boot": False})
    else:
        res["problems"].append("Aucune table de partitions valide (MBR/GPT) et aucun système de fichiers "
                               "au début du support. Lancez la recherche de partitions perdues.")
    # contrôles de cohérence
    parts.sort(key=lambda p: p["start"])
    for i, p in enumerate(parts):
        if p["size"] <= 0:
            res["problems"].append("Partition %d : taille nulle." % p["index"])
        if p["start"] + p["size"] > size:
            res["problems"].append("Partition %d : dépasse la fin du disque de %s." % (
                p["index"], human(p["start"] + p["size"] - size)))
        if i and p["start"] < parts[i - 1]["start"] + parts[i - 1]["size"]:
            res["problems"].append("Partitions %d et %d se chevauchent." % (parts[i - 1]["index"], p["index"]))
        if p.get("system"):                                  # pilote, table, micrologiciel : pas un volume
            p["fs"], p["label"] = "", ""
        elif probe and res["scheme"] != "volume":
            fs, fs_size, label = probe_fs(reader, p["start"])
            from turbo import fs_detect
            det = fs_detect.detect(reader, p["start"], p["size"] if p["size"] > 0 else None)
            p["fs_message"] = det["message"]
            if not fs and det["cle"] and det["certitude"] == "sure" and det["cle"] not in ("gpt", "mbr"):
                fs, label = det["nom"], det["details"].get("etiquette", "") or ""     # ReFS, ZFS, UDF, LVM…
            p["fs"], p["label"] = fs or "", label
            if fs_size and p["size"] and fs_size > p["size"] + 1024 * 1024:
                res["problems"].append("Partition %d : le système de fichiers %s (%s) est plus grand que la "
                                       "partition (%s)." % (p["index"], fs, human(fs_size), human(p["size"])))
            if not fs and p["size"] > 0 and "étendue" not in p["type"] and "MSR" not in p["type"]:
                res["notes"].append("Partition %d : système de fichiers non reconnu (vide, chiffré, "
                                    "ou début de partition abîmé)." % p["index"])
        else:
            p.setdefault("fs", p["type"])
            p.setdefault("label", "")
    res["partitions"] = parts
    res["ok"] = not res["problems"]
    return res


def _strip(g):
    if not g:
        return None
    return {k: v for k, v in g.items() if k not in ("raw", "entries_raw")}


# ─────────────────────────────────────────────────────────────────────────────
#  Recherche des partitions perdues
# ─────────────────────────────────────────────────────────────────────────────

_FS_KIND = {"NTFS": "ntfs", "exFAT": "exfat", "FAT32": "fat32", "FAT16": "fat16", "FAT12": "fat12",
            "ext2": "linux", "ext3": "linux", "ext4": "linux", "Btrfs": "linux"}


def _candidate(reader, off, how):
    fs, sz, label = probe_fs(reader, off)
    if fs not in _FS_KIND or not sz or off + sz > reader.size + 1024 * 1024:
        return None
    return {"start": off, "size": sz, "fs": fs, "label": label, "found_by": how}


def scan(reader, deep=False, stop=None, progress=None, chunk=16 * 1024 * 1024):
    """Recherche des systèmes de fichiers sur tout le support.

    Rapide : positions alignées sur 1 Mio, sur 63 secteurs (anciens disques) et copies de secours.
    Profonde : chaque secteur du support (lecture séquentielle ; recherche des marqueurs en C)."""
    size = reader.size
    found = {}

    def add(c):
        if c and c["start"] not in found:
            found[c["start"]] = c

    def check_backup(off):
        # copie de secours NTFS : dernier secteur de la partition
        b = _safe_read(reader, off, 512)
        if b[3:11] == b"NTFS    ":
            total = struct.unpack_from("<Q", b, 0x28)[0]
            bps = struct.unpack_from("<H", b, 11)[0] or 512
            start = off - total * bps
            spc = b[13] if b[13] <= 0x80 else 1 << (256 - b[13])
            mft = off + struct.unpack_from("<Q", b, 0x30)[0] * bps * spc
            if _safe_read(reader, mft, 4) == b"FILE":
                return                       # secteur principal (sa MFT est là), pas une copie
            if start >= 0:
                c = _candidate(reader, start, "copie de secours NTFS")
                if c is None and start + (total + 1) * bps <= size:
                    c = {"start": start, "size": (total + 1) * bps, "fs": "NTFS", "label": "",
                         "found_by": "copie de secours NTFS (secteur de démarrage principal abîmé)",
                         "backup_boot": off}
                add(c)
        if b[82:90] == b"FAT32   " and off >= 6 * 512:      # FAT32 : copie au secteur 6
            add(_candidate(reader, off - 6 * 512, "copie de secours FAT32"))

    if not deep:
        steps = set(range(0, size, 1024 * 1024))
        steps |= set(range(0, min(size, 8 * 1024 ** 3), 63 * 512))
        steps |= {63 * 512, 2048 * 512, 128 * 512}
        for i, off in enumerate(sorted(steps)):
            if stop and stop():
                break
            if off + 512 > size:
                continue
            add(_candidate(reader, off, "position alignée"))
            if progress and i % 256 == 0:
                progress(off, size)
        # copies de secours NTFS : dernier secteur avant chaque frontière de Mio
        for off in sorted(steps):
            if off >= 512:
                check_backup(off - 512)
    else:
        markers = (b"NTFS    ", b"EXFAT   ", b"FAT32   ", b"FAT16   ", b"FAT12   ")
        pos = 0
        while pos < size:
            if stop and stop():
                break
            buf = _safe_read(reader, pos, min(chunk + 2048, size - pos))
            if not buf:
                pos += chunk
                continue
            for m in markers:
                rel = {b"NTFS    ": 3, b"EXFAT   ": 3, b"FAT32   ": 82, b"FAT16   ": 54, b"FAT12   ": 54}[m]
                i = buf.find(m)
                while i != -1 and i < chunk + rel:
                    o = pos + i - rel
                    if o >= 0 and o % 512 == 0:
                        add(_candidate(reader, o, "secteur de démarrage"))
                        check_backup(o)
                    i = buf.find(m, i + 1)
            i = buf.find(b"\x53\xef")
            while i != -1 and i < chunk + 1080:
                o = pos + i - 1080
                if o >= 0 and o % 512 == 0:
                    add(_candidate(reader, o, "superbloc ext"))
                i = buf.find(b"\x53\xef", i + 1)
            pos += chunk
            if progress:
                progress(min(pos, size), size)
    # on écarte les candidats « inclus » dans un autre (ex. superblocs ext de secours)
    out = sorted(found.values(), key=lambda c: c["start"])
    kept = []
    for c in out:
        if kept and c["start"] < kept[-1]["start"] + kept[-1]["size"] and c["fs"].startswith("ext") \
                and kept[-1]["fs"].startswith("ext"):
            continue
        kept.append(c)
    for c in kept:
        c["overlaps"] = any(o is not c and c["start"] < o["start"] + o["size"] and o["start"] < c["start"] + c["size"]
                            for o in kept)
    return kept


# ─────────────────────────────────────────────────────────────────────────────
#  Construction de tables neuves
# ─────────────────────────────────────────────────────────────────────────────

_MBR_CODE = {"ntfs": 0x07, "exfat": 0x07, "fat32": 0x0C, "fat16": 0x0E, "fat12": 0x01, "linux": 0x83}
_GPT_CODE = {"ntfs": GPT_BASIC_DATA, "exfat": GPT_BASIC_DATA, "fat32": GPT_BASIC_DATA, "fat16": GPT_BASIC_DATA,
             "fat12": GPT_BASIC_DATA, "linux": GPT_LINUX_DATA}


def _kind(p):
    return _FS_KIND.get(p.get("fs") or "", "linux")


def build_mbr(parts, disk_size, ss=SECTOR, boot_code=None, disk_sig=None):
    """MBR neuf (max. 4 partitions principales, < 2 Tio). Renvoie 512 octets."""
    if len(parts) > 4:
        raise ValueError("Un MBR ne peut contenir que 4 partitions principales : utilisez une GPT.")
    sec = bytearray(boot_code[:440] if boot_code else bytes(440))
    sec += struct.pack("<I", disk_sig if disk_sig is not None else int.from_bytes(os.urandom(4), "little"))
    sec += b"\0\0"
    for i, p in enumerate(sorted(parts, key=lambda x: x["start"])):
        lba, n = p["start"] // ss, (p["size"] + ss - 1) // ss
        if lba + n > 0xFFFFFFFF:
            raise ValueError("Partition au-delà de 2 Tio : un MBR ne suffit pas, utilisez une GPT.")
        code = p.get("mbr_type") or _MBR_CODE[_kind(p)]
        sec += struct.pack("<B3sB3sII", 0x80 if p.get("boot") else 0x00,
                           b"\xfe\xff\xff", code, b"\xfe\xff\xff", lba, n)
    sec += bytes(16 * (4 - len(parts)))
    sec += b"\x55\xaa"
    assert len(sec) == 512
    return bytes(sec)


def _protective_mbr(disk_size, ss):
    n = min(disk_size // ss - 1, 0xFFFFFFFF)
    sec = bytearray(446)
    sec += struct.pack("<B3sB3sII", 0, b"\x00\x02\x00", 0xEE, b"\xff\xff\xff", 1, n)
    sec += bytes(48) + b"\x55\xaa"
    return bytes(sec)


def _gpt_header(my_lba, alt_lba, first, last, disk_guid, entries_lba, entries, esize=128, count=128):
    h = bytearray(92)
    h[0:8] = b"EFI PART"
    struct.pack_into("<II", h, 8, 0x00010000, 92)
    struct.pack_into("<QQQQ", h, 24, my_lba, alt_lba, first, last)
    h[56:72] = _guid_bytes(disk_guid)
    struct.pack_into("<QIII", h, 72, entries_lba, count, esize, zlib.crc32(entries))
    struct.pack_into("<I", h, 16, zlib.crc32(bytes(h)))
    return bytes(h)


def build_gpt(parts, disk_size, ss=SECTOR, disk_guid=None):
    """GPT neuve. Renvoie dict {offset: octets} : MBR de protection, GPT principale et de secours."""
    count, esize = 128, 128
    elen = count * esize
    esec = (elen + ss - 1) // ss
    last_lba = disk_size // ss - 1
    first, last = 2 + esec, last_lba - esec - 1
    ents = bytearray(elen)
    for i, p in enumerate(sorted(parts, key=lambda x: x["start"])):
        lba, n = p["start"] // ss, (p["size"] + ss - 1) // ss
        if lba < first or lba + n - 1 > last:
            raise ValueError("Partition %d hors de la zone utilisable de la GPT." % (i + 1))
        e = bytearray(esize)
        e[0:16] = _guid_bytes(p.get("type_guid") or _GPT_CODE[_kind(p)])
        e[16:32] = _guid_bytes(p.get("guid") or str(uuid.uuid4()))
        struct.pack_into("<QQQ", e, 32, lba, lba + n - 1, 0)
        name = (p.get("name") or p.get("label") or p.get("fs") or "")[:36]
        e[56:56 + 2 * len(name)] = name.encode("utf-16-le")
        ents[i * esize:(i + 1) * esize] = e
    ents = bytes(ents)
    dg = disk_guid or str(uuid.uuid4())
    prim = _gpt_header(1, last_lba, first, last, dg, 2, ents)
    back = _gpt_header(last_lba, 1, first, last, dg, last_lba - esec, ents)
    pad = lambda b: b + bytes((-len(b)) % ss)
    return {0: _protective_mbr(disk_size, ss), ss: pad(prim), 2 * ss: pad(ents),
            (last_lba - esec) * ss: pad(ents), last_lba * ss: pad(back)}


def gpt_from_backup(reader, analysis):
    """Reconstruit la GPT principale (et le MBR de protection) à partir de la copie de secours."""
    ss = analysis["sector_size"]
    size = reader.size
    last_lba = size // ss - 1
    b = read_gpt_header(reader, last_lba, ss)
    if not b or not (b["header_ok"] and b["entries_ok"]):
        raise ValueError("La copie de secours de la GPT est absente ou elle aussi corrompue : "
                         "utilisez la recherche de partitions perdues.")
    ents = b["entries_raw"]
    prim = _gpt_header(1, last_lba, b["first"], b["last"], b["disk_guid"], 2, ents, b["esize"], b["count"])
    pad = lambda x: x + bytes((-len(x)) % ss)
    out = {ss: pad(prim), 2 * ss: pad(ents)}
    s0 = _safe_read(reader, 0, 512)
    if s0[510:512] != b"\x55\xaa" or not any(e["type"] == 0xEE for e in _mbr_entries(s0)):
        out[0] = _protective_mbr(size, ss)
    return out


def plan_repair(reader, analysis, mode, chosen=None):
    """Prépare une réparation (rien n'est écrit). mode : 'gpt-backup', 'mbr', 'gpt'.
    Renvoie {'writes': {offset: octets}, 'summary': str}."""
    size = reader.size
    if mode == "gpt-backup":
        w = gpt_from_backup(reader, analysis)
        return {"writes": w, "summary": "GPT principale reconstruite depuis la copie de secours "
                                        "(%d partition(s))." % len((analysis.get("gpt_backup") or {}).get("entries", []))}
    parts = list(chosen or [])
    if not parts:
        raise ValueError("Aucune partition choisie.")
    if mode == "mbr":
        s0 = _safe_read(reader, 0, 512)
        code = s0[:440] if s0[510:512] == b"\x55\xaa" else None
        return {"writes": {0: build_mbr(parts, size, boot_code=code)},
                "summary": "Nouveau MBR avec %d partition(s)." % len(parts)}
    if mode == "gpt":
        return {"writes": build_gpt(parts, size), "summary": "Nouvelle GPT avec %d partition(s)." % len(parts)}
    raise ValueError("Mode de réparation inconnu : %s" % mode)


def is_device(path):
    """Vrai pour un disque ou une partition (jamais modifiés par ce module)."""
    p = str(path)
    if p.startswith("\\\\.\\") or p.startswith("/dev/"):
        return True
    try:
        import stat
        return stat.S_ISBLK(os.stat(p).st_mode) or stat.S_ISCHR(os.stat(p).st_mode)
    except OSError:
        return False


def write_tables(writes, image_path=None, export_dir=None, source_label=""):
    """Applique une réparation. Deux cibles possibles, jamais un disque :
      - image_path : un fichier image (copie de travail) modifié sur place ;
      - export_dir : fichiers .bin + mode d'emploi, à appliquer en connaissance de cause."""
    done = []
    if image_path:
        if is_device(image_path):
            raise PermissionError("Mosaïk n'écrit jamais sur un disque : choisissez un fichier image "
                                  "(clone) ou l'export en fichiers.")
        size = os.path.getsize(image_path)
        with open(image_path, "r+b") as f:
            for off, data in sorted(writes.items()):
                if off + len(data) > size:
                    raise ValueError("Écriture hors de l'image (0x%X)." % off)
                f.seek(off)
                f.write(data)
            f.flush()
            os.fsync(f.fileno())
        done.append(image_path)
    if export_dir:
        os.makedirs(export_dir, exist_ok=True)
        lines = ["Table de partitions réparée par Mosaïk — %s" % source_label, "",
                 "Chaque fichier .bin doit être écrit à l'octet indiqué dans son nom.",
                 "Mosaïk ne l'écrit jamais lui-même sur un disque : faites-le seulement après avoir",
                 "cloné le disque, et après avoir vérifié le résultat sur le clone.", ""]
        for off, data in sorted(writes.items()):
            name = "table_0x%X.bin" % off
            with open(os.path.join(export_dir, name), "wb") as f:
                f.write(data)
            lines.append("%s  →  octet %d (secteur %d), %d octets" % (name, off, off // 512, len(data)))
            lines.append("    Linux : dd if=%s of=/dev/sdX bs=512 seek=%d conv=notrunc" % (name, off // 512))
            done.append(os.path.join(export_dir, name))
        with open(os.path.join(export_dir, "LISEZMOI-table.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    return done
