"""Effacement sécurisé sous Windows 10 et 11, sans aucun outil externe.

Tout passe par l'API Windows (ctypes + DeviceIoControl) ; PowerShell (module Storage,
fourni avec Windows) sert à lire Get-Disk et à mettre le disque hors ligne puis en ligne.

Méthodes proposées, selon ce que le disque annonce :
  - SSD NVMe dont le contrôleur annonce Sanitize (champ SANICAP de l'identification) :
    IOCTL_STORAGE_REINITIALIZE_MEDIA avec la méthode « crypto erase » ou « block erase ».
    Le pilote Windows (stornvme) envoie la commande NVMe Sanitize ; le contrôleur efface
    toutes les cellules, zones de réserve comprises. Structure d'options : Windows 10 21H1
    (build 19043) ou plus récent. Sanitize « overwrite » et Format NVM avec Secure Erase
    Settings passent par IOCTL_STORAGE_PROTOCOL_COMMAND (sanitize_win_natif.py) ; le pilote
    peut les refuser, ce qui est signalé clairement.
  - SSD et disques SATA : ATA Sanitize et ATA Security Erase (normal ou amélioré) par
    IOCTL_ATA_PASS_THROUGH, état « frozen » détecté avant (message : veille, rebranchement
    à chaud ou clé de secours) ; zones cachées HPA / DCO retirées avant l'effacement.
  - Écrasement complet (tous types de disques) : zéros, ou un passage aléatoire puis des
    zéros, sur tout \\\\.\\PhysicalDriveN, par gros blocs alignés sur la taille de secteur,
    avec relecture intégrale en option (disques durs, clés USB, cartes mémoire).
    Avant d'écrire, chaque volume du disque est verrouillé puis démonté (FSCTL_LOCK_VOLUME
    + FSCTL_DISMOUNT_VOLUME) et le disque est mis hors ligne (Set-Disk -IsOffline), puis
    remis en ligne à la fin. Sur un SSD, les zones de réserve ne sont pas garanties.
  - Après chaque méthode : TRIM du disque entier (SSD), MBR + GPT principale + GPT de secours
    mises à zéro, disque laissé « non initialisé » (ou GPT vierge sur demande), contrôle des
    premiers et derniers Mio, état avant/après dans le certificat.

Garde-fous : disque physique entier uniquement ; refus du disque système, du disque de
démarrage, de celui qui porte Windows, Mosaïk, le dossier de sortie ou un fichier d'échange ;
refus si un volume ne peut pas être verrouillé (programme ouvert, BitLocker en conversion…).
Les fonctions d'analyse des structures Windows sont pures et testées sur toutes les plateformes.
"""
import datetime
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import time

IS_WIN = os.name == "nt"

# ── codes IOCTL (winioctl.h / ntddstor.h) ────────────────────────────────────
IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400          # CTL_CODE(0x2D, 0x500, BUFFERED, ANY)
IOCTL_STORAGE_REINITIALIZE_MEDIA = 0x002D9640      # CTL_CODE(0x2D, 0x590, BUFFERED, WRITE)
IOCTL_DISK_GET_DRIVE_GEOMETRY_EX = 0x000700A0
IOCTL_DISK_GET_LENGTH_INFO = 0x0007405C
IOCTL_DISK_UPDATE_PROPERTIES = 0x00070140
IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS = 0x00560000
FSCTL_LOCK_VOLUME = 0x00090018
FSCTL_UNLOCK_VOLUME = 0x0009001C
FSCTL_DISMOUNT_VOLUME = 0x00090020

# STORAGE_PROPERTY_ID
StorageDeviceProperty = 0
StorageDeviceSeekPenaltyProperty = 7
StorageAdapterProtocolSpecificProperty = 49
StorageDeviceProtocolSpecificProperty = 50
ProtocolTypeNvme = 3
NVMeDataTypeIdentify = 1
NVMeDataTypeLogPage = 2
NVME_IDENTIFY_CNS_CONTROLLER = 1
NVME_LOG_PAGE_SANITIZE_STATUS = 0x81
PROTOCOL_SPECIFIC_DATA_SIZE = 40                    # STORAGE_PROTOCOL_SPECIFIC_DATA

# STORAGE_SANITIZE_METHOD
SANITIZE_METHOD = {"win-nvme-sanitize-crypto": 2, "win-nvme-sanitize-block": 1}
SANITIZE_MIN_BUILD = 19043                          # Windows 10 21H1 : structure STORAGE_REINITIALIZE_MEDIA

# STORAGE_BUS_TYPE (identique à MSFT_Disk.BusType)
BUS_TYPES = {0: "inconnu", 1: "scsi", 2: "atapi", 3: "ata", 4: "1394", 5: "ssa", 6: "fibre", 7: "usb",
             8: "raid", 9: "iscsi", 10: "sas", 11: "sata", 12: "sd", 13: "mmc", 14: "virtual",
             15: "vhd", 16: "spaces", 17: "nvme", 18: "scm", 19: "ufs"}
_BUS_NAMES = {"file backed virtual": "vhd", "storage spaces": "spaces", "fibre channel": "fibre"}

BLOCK = 4 << 20                                     # écriture par blocs de 4 Mio
PASSES = {"win-overwrite-zero": ("zero",), "win-overwrite-random-zero": ("random", "zero"),
          "win-overwrite-zero-verify": ("zero",)}
OVERWRITE_ORDER = ("win-overwrite-zero", "win-overwrite-random-zero", "win-overwrite-zero-verify")
ATA_BUSES = ("ata", "sata", "atapi", "raid")
SMART_NOTE = ("les compteurs S.M.A.R.T. (heures de fonctionnement, données écrites, cycles d'allumage) sont tenus "
              "par le disque lui-même : aucun effacement ne peut les remettre à zéro, ils resteront visibles")
FLASH_NOTE = ("clé USB ou carte mémoire : aucune commande d'effacement fiable ne traverse l'adaptateur ; Mosaïk écrase "
              "tout puis relit tout, mais le contrôleur peut garder des copies dans ses cellules de réserve. Pour une "
              "garantie absolue, détruisez physiquement le support après l'effacement")
PASS_LABELS = {"zero": "zéros", "random": "aléatoire"}


class Stopped(Exception):
    pass


def _err(msg):
    from turbo.sanitize import SanitizeError
    return SanitizeError(msg)


# ── analyse des structures Windows (fonctions pures) ─────────────────────────

def disk_number(device):
    """« \\\\.\\PhysicalDrive3 » → 3 ; tout autre chemin (lettre, partition, image) → None."""
    m = re.match(r"^\\\\[.?]\\PhysicalDrive(\d+)$", str(device or ""), re.I)
    return int(m.group(1)) if m else None


def device_path(n):
    return "\\\\.\\PhysicalDrive%d" % n


def bus_name(value):
    if isinstance(value, int) or (isinstance(value, str) and value.isdigit()):
        return BUS_TYPES.get(int(value), "inconnu")
    v = str(value or "").strip().lower()
    return _BUS_NAMES.get(v, v or "inconnu")


def _cstr(buf, off):
    if not off or off >= len(buf):
        return ""
    end = buf.find(b"\0", off)
    return buf[off:end if end >= 0 else len(buf)].decode("ascii", "replace").strip()


def parse_device_descriptor(buf):
    """STORAGE_DEVICE_DESCRIPTOR → bus, amovible, fabricant, modèle, numéro de série."""
    if len(buf) < 36:
        return {}
    removable, = struct.unpack_from("<?", buf, 10)
    vendor, product, _rev, serial, bus = struct.unpack_from("<IIIII", buf, 12)
    return {"bus": bus_name(bus), "bus_type": bus, "removable": bool(removable),
            "vendor": _cstr(buf, vendor), "product": _cstr(buf, product), "serial": _cstr(buf, serial)}


def build_protocol_query(property_id, data_type, request_value, sub_value=0, data_len=4096):
    """STORAGE_PROPERTY_QUERY + STORAGE_PROTOCOL_SPECIFIC_DATA (NVMe), suivis du tampon de données."""
    return (struct.pack("<II", property_id, 0)
            + struct.pack("<10I", ProtocolTypeNvme, data_type, request_value, sub_value,
                          PROTOCOL_SPECIFIC_DATA_SIZE, data_len, 0, 0, 0, 0)
            + bytes(data_len))


def parse_protocol_reply(buf):
    """STORAGE_PROTOCOL_DATA_DESCRIPTOR → données renvoyées par le contrôleur."""
    if len(buf) < 8 + PROTOCOL_SPECIFIC_DATA_SIZE:
        return b""
    off, length = struct.unpack_from("<II", buf, 8 + 16)
    start = 8 + off
    return bytes(buf[start:start + length])


def parse_nvme_identify(data):
    """Identify Controller NVMe (4096 octets) → modèle, série, capacités d'effacement."""
    if len(data) < 528:
        return {}
    oacs, = struct.unpack_from("<H", data, 256)
    sanicap, = struct.unpack_from("<I", data, 328)
    fna = data[524]
    txt = lambda a, b: data[a:b].decode("ascii", "replace").strip(" \0")   # noqa: E731
    return {"serial": txt(4, 24), "model": txt(24, 64), "sanicap": sanicap, "fna": fna, "oacs": oacs,
            "sanitize_crypto": bool(sanicap & 0x1), "sanitize_block": bool(sanicap & 0x2),
            "sanitize_overwrite": bool(sanicap & 0x4), "format": bool(oacs & 0x2),
            "format_crypto": bool(fna & 0x4)}


def parse_sanitize_log(data):
    """Journal « Sanitize Status » (0x81) : progression et état (0 jamais, 1 ok, 2 en cours, 3 échec, 4 ok)."""
    if len(data) < 4:
        return None
    sprog, sstat = struct.unpack_from("<HH", data, 0)
    return {"progress": sprog * 100 // 65536, "status": sstat & 0x7}


def build_reinit_media(method_value, timeout_s):
    """STORAGE_REINITIALIZE_MEDIA : Version, Size, TimeoutInSeconds, SanitizeOption (méthode sur 4 bits)."""
    return struct.pack("<IIII", 16, 16, int(min(timeout_s, 0xFFFFFFFF)), int(method_value) & 0xF)


def parse_disk_extents(buf):
    """VOLUME_DISK_EXTENTS → [(numéro de disque, début, longueur)]."""
    if len(buf) < 8:
        return []
    n, = struct.unpack_from("<I", buf, 0)
    out = []
    for i in range(n):
        o = 8 + 24 * i
        if o + 24 > len(buf):
            break
        disk, = struct.unpack_from("<I", buf, o)
        start, length = struct.unpack_from("<qq", buf, o + 8)
        out.append((disk, start, length))
    return out


def parse_geometry_ex(buf):
    """DISK_GEOMETRY_EX → (taille en octets, octets par secteur). Valeurs aberrantes → 0 (inconnu)."""
    if len(buf) < 32:
        return 0, 0
    bps, = struct.unpack_from("<I", buf, 20)
    size, = struct.unpack_from("<q", buf, 24)
    return max(0, size), sector_size_or_zero(bps)


def sector_size_or_zero(v):
    """Taille de secteur plausible (puissance de deux de 512 à 64 Kio), sinon 0."""
    v = as_int(v)
    return v if 512 <= v <= 65536 and not v & (v - 1) else 0


def as_int(v, default=0):
    """Entier depuis une valeur PowerShell (nombre, texte, null) ; valeur illisible → default."""
    if isinstance(v, bool):
        return int(v)
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):
        try:
            return int(float(v))
        except (TypeError, ValueError, OverflowError):
            return default


def normalize_storage(d):
    """Sortie JSON de STORAGE_PS → {"disks": [dict…], "bitlocker": [dict…]} ou None.
    ConvertTo-Json renvoie un objet seul (et non une liste) quand il n'y a qu'un disque ; les
    éléments qui ne sont pas des objets, ou sans numéro de disque lisible, sont écartés."""
    if not isinstance(d, dict):
        return None
    out = {}
    for k in ("disks", "bitlocker"):
        v = d.get(k)
        v = [] if v is None else (v if isinstance(v, list) else [v])
        out[k] = [x for x in v if isinstance(x, dict)]
    out["disks"] = [x for x in out["disks"] if as_int(x.get("Number"), -1) >= 0]
    return out


def parse_pagefiles(values, system_drive="C:"):
    """Valeurs de registre PagingFiles / ExistingPageFiles → chemins des fichiers d'échange.
    Accepte une liste (REG_MULTI_SZ) ou un texte seul (REG_SZ)."""
    out = []
    if isinstance(values, (str, bytes)):
        values = [values.decode("utf-16-le", "replace") if isinstance(values, bytes) else values]
    for v in values or ():
        v = str(v).strip()
        if not v:
            continue
        v = re.sub(r"^\\\?\?\\", "", v)                      # « \??\C:\pagefile.sys »
        path = re.split(r"\s+\d+\s+\d+\s*$", v)[0].strip()    # « C:\pagefile.sys 0 0 »
        if path.startswith("?:"):                              # taille gérée par le système
            path = system_drive.rstrip("\\") + path[2:]
        if re.match(r"^[A-Za-z]:", path):
            out.append(path)
    return sorted(set(out))


def as_bool(v):
    return v is True or str(v).lower() in ("true", "1")


# ── accès Windows réel (ctypes) ──────────────────────────────────────────────

GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
FILE_SHARE_RW = 0x1 | 0x2
OPEN_EXISTING = 3
FILE_FLAG_WRITE_THROUGH = 0x80000000


class _Win:
    """Fonctions kernel32 typées (chargées uniquement sous Windows)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as w
        self.ct, self.w = ctypes, w
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k = k
        k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
        k.CreateFileW.restype = w.HANDLE
        k.DeviceIoControl.argtypes = [w.HANDLE, w.DWORD, w.LPVOID, w.DWORD, w.LPVOID, w.DWORD,
                                      ctypes.POINTER(w.DWORD), w.LPVOID]
        k.DeviceIoControl.restype = w.BOOL
        k.CloseHandle.argtypes = [w.HANDLE]
        k.ReadFile.argtypes = [w.HANDLE, w.LPVOID, w.DWORD, ctypes.POINTER(w.DWORD), w.LPVOID]
        k.WriteFile.argtypes = [w.HANDLE, w.LPCVOID, w.DWORD, ctypes.POINTER(w.DWORD), w.LPVOID]
        k.SetFilePointerEx.argtypes = [w.HANDLE, ctypes.c_longlong, ctypes.POINTER(ctypes.c_longlong), w.DWORD]
        k.FlushFileBuffers.argtypes = [w.HANDLE]
        k.FindFirstVolumeW.argtypes = [w.LPWSTR, w.DWORD]
        k.FindFirstVolumeW.restype = w.HANDLE
        k.FindNextVolumeW.argtypes = [w.HANDLE, w.LPWSTR, w.DWORD]
        k.FindVolumeClose.argtypes = [w.HANDLE]
        k.GetVolumePathNameW.argtypes = [w.LPCWSTR, w.LPWSTR, w.DWORD]
        k.GetVolumeNameForVolumeMountPointW.argtypes = [w.LPCWSTR, w.LPWSTR, w.DWORD]
        k.GetVolumePathNamesForVolumeNameW.argtypes = [w.LPCWSTR, w.LPWSTR, w.DWORD, ctypes.POINTER(w.DWORD)]
        self.INVALID = w.HANDLE(-1).value

    def error(self, what):
        code = self.ct.get_last_error()
        return OSError(code, "%s : %s (code %d)" % (what, self.ct.FormatError(code).strip(), code))

    def open(self, path, access, flags=0):
        h = self.k.CreateFileW(path, access, FILE_SHARE_RW, None, OPEN_EXISTING, flags, None)
        if h is None or h == self.INVALID:
            raise self.error("ouverture de %s" % path)
        return h

    def close(self, h):
        if h:
            self.k.CloseHandle(h)

    def ioctl(self, h, code, inbuf=None, outsize=0, what="DeviceIoControl"):
        ct = self.ct
        inb = ct.create_string_buffer(bytes(inbuf), len(inbuf)) if inbuf else None
        out = ct.create_string_buffer(outsize) if outsize else None
        ret = self.w.DWORD(0)
        if not self.k.DeviceIoControl(h, code, inb, len(inbuf) if inbuf else 0, out, outsize, ct.byref(ret), None):
            raise self.error(what)
        return out.raw[:ret.value] if out is not None else b""


_WIN = None


def _win():
    global _WIN
    if _WIN is None:
        _WIN = _Win()
    return _WIN


class DiskHandle:
    """\\\\.\\PhysicalDriveN ouvert en lecture (et en écriture pour l'écrasement)."""

    def __init__(self, n, write=False):
        self.W = _win()
        self.path = device_path(n)
        self.h = self.W.open(self.path, GENERIC_READ | (GENERIC_WRITE if write else 0),
                             FILE_FLAG_WRITE_THROUGH if write else 0)

    def _seek(self, off):
        if not self.W.k.SetFilePointerEx(self.h, off, None, 0):
            raise self.W.error("positionnement à %d" % off)

    def read_at(self, off, n):
        ct = self.W.ct
        self._seek(off)
        buf, got = ct.create_string_buffer(n), self.W.w.DWORD(0)
        if not self.W.k.ReadFile(self.h, buf, n, ct.byref(got), None):
            raise self.W.error("lecture à %d" % off)
        return buf.raw[:got.value]

    def write_at(self, off, data):
        ct = self.W.ct
        self._seek(off)
        done = self.W.w.DWORD(0)
        if not self.W.k.WriteFile(self.h, data, len(data), ct.byref(done), None):
            raise self.W.error("écriture à %d" % off)
        if done.value != len(data):
            raise OSError("écriture incomplète à %d (%d/%d octets)" % (off, done.value, len(data)))

    def flush(self):
        self.W.k.FlushFileBuffers(self.h)

    def ioctl(self, code, inbuf=None, outsize=0, what="DeviceIoControl"):
        return self.W.ioctl(self.h, code, inbuf, outsize, what)

    def close(self):
        self.W.close(self.h)
        self.h = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def _run_ps(script, timeout=60):
    """PowerShell sans fenêtre, sortie UTF-8. Renvoie (code, sortie standard, erreurs)."""
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                           timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return p.returncode, (p.stdout or b"").decode("utf-8", "replace"), (p.stderr or b"").decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, "", str(e)


STORAGE_PS = (
    "$d = @(Get-Disk | Select-Object Number,FriendlyName,SerialNumber,Size,BusType,IsSystem,IsBoot,IsOffline,"
    "IsReadOnly,LogicalSectorSize,PartitionStyle); "
    "$b = @(); try { $b = @(Get-CimInstance -Namespace root/cimv2/Security/MicrosoftVolumeEncryption "
    "-ClassName Win32_EncryptableVolume -ErrorAction Stop | Select-Object DeviceID,DriveLetter,ProtectionStatus,"
    "ConversionStatus) } catch { }; "
    "ConvertTo-Json -Compress -Depth 4 -InputObject @{ disks = $d; bitlocker = $b }")


class WinBackend:
    """Accès réel au système Windows. Les tests utilisent un faux équivalent."""

    def __init__(self):
        self._cache = {}

    def _cached(self, key, fn, ttl=3.0):
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        val = fn()
        self._cache[key] = (time.time(), val)
        return val

    def is_admin(self):
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    def windows_build(self):
        try:
            return sys.getwindowsversion().build
        except AttributeError:
            return 0

    def storage(self):
        """Get-Disk (+ BitLocker). None si PowerShell / module Storage indisponible."""
        def load():
            rc, out, _ = _run_ps(STORAGE_PS, 90)
            try:
                d = json.loads(out[out.index("{"):]) if rc == 0 and "{" in out else None
            except ValueError:
                d = None
            return normalize_storage(d) if d else None
        return self._cached("storage", load)

    def device_descriptor(self, n):
        try:
            h = _win().open(device_path(n), 0)
        except OSError:
            return {}
        try:
            return parse_device_descriptor(_win().ioctl(h, IOCTL_STORAGE_QUERY_PROPERTY,
                                                        struct.pack("<II", StorageDeviceProperty, 0) + bytes(4), 1024))
        except OSError:
            return {}
        finally:
            _win().close(h)

    def seek_penalty(self, n):
        """True = disque dur (mécanique), False = SSD, None = inconnu."""
        try:
            h = _win().open(device_path(n), 0)
        except OSError:
            return None
        try:
            out = _win().ioctl(h, IOCTL_STORAGE_QUERY_PROPERTY,
                               struct.pack("<II", StorageDeviceSeekPenaltyProperty, 0) + bytes(4), 12)
            return bool(out[8]) if len(out) >= 9 else None
        except OSError:
            return None
        finally:
            _win().close(h)

    def geometry(self, n):
        try:
            with DiskHandle(n) as d:
                size, bps = parse_geometry_ex(d.ioctl(IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, None, 256))
                try:
                    size = struct.unpack("<q", d.ioctl(IOCTL_DISK_GET_LENGTH_INFO, None, 8))[0]
                except OSError:
                    pass
                return size, bps or 512
        except OSError:
            return 0, 0

    def _nvme_query(self, n, data_type, value, sub=0, length=4096):
        last = None
        for prop in ((StorageAdapterProtocolSpecificProperty, StorageDeviceProtocolSpecificProperty)
                     if data_type == NVMeDataTypeIdentify else
                     (StorageDeviceProtocolSpecificProperty, StorageAdapterProtocolSpecificProperty)):
            q = build_protocol_query(prop, data_type, value, sub, length)
            try:
                with DiskHandle(n) as d:
                    data = parse_protocol_reply(d.ioctl(IOCTL_STORAGE_QUERY_PROPERTY, q, len(q)))
                if data:
                    return data
            except OSError as e:
                last = e
        if last:
            raise last
        return b""

    def nvme_identify(self, n):
        try:
            return self._nvme_query(n, NVMeDataTypeIdentify, NVME_IDENTIFY_CNS_CONTROLLER)
        except OSError:
            return b""

    def nvme_identify_ns(self, n, nsid=1):
        try:
            return self._nvme_query(n, NVMeDataTypeIdentify, 0, nsid)
        except OSError:
            return b""

    def disk_ioctl(self, n, code, inbuf=None, outsize=0, what="DeviceIoControl"):
        """DeviceIoControl sur \\\\.\\PhysicalDriveN ouvert en lecture-écriture (commandes ATA, NVMe, TRIM)."""
        with DiskHandle(n, write=True) as d:
            return d.ioctl(code, inbuf, outsize, what)

    def run_ps(self, script, timeout=120):
        self._cache.pop("storage", None)
        return _run_ps(script, timeout)

    def nvme_sanitize_log(self, n):
        try:
            return self._nvme_query(n, NVMeDataTypeLogPage, NVME_LOG_PAGE_SANITIZE_STATUS, 0, 512)
        except OSError:
            return b""

    def volumes(self):
        """Volumes du système : identifiant, disques porteurs, points de montage."""
        W = _win()
        ct = W.ct
        res = []
        buf = ct.create_unicode_buffer(300)
        h = W.k.FindFirstVolumeW(buf, 300)
        if h is None or h == W.INVALID:
            return res
        try:
            while True:
                guid = buf.value
                res.append({"guid": guid, "disks": self._volume_disks(guid), "mounts": self._mounts(guid)})
                if not W.k.FindNextVolumeW(h, buf, 300):
                    break
        finally:
            W.k.FindVolumeClose(h)
        return res

    def _volume_disks(self, guid):
        W = _win()
        try:
            h = W.open(guid.rstrip("\\"), 0)
        except OSError:
            return []
        try:
            return sorted({d for d, _, _ in parse_disk_extents(W.ioctl(h, IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS,
                                                                        None, 4096))})
        except OSError:
            return []
        finally:
            W.close(h)

    def _mounts(self, guid):
        W = _win()
        buf, need = W.ct.create_unicode_buffer(1024), W.w.DWORD(0)
        if not W.k.GetVolumePathNamesForVolumeNameW(guid, buf, 1024, W.ct.byref(need)):
            return []
        raw = W.ct.wstring_at(W.ct.addressof(buf), 1024)
        return [m for m in raw.split("\0") if m][:8]

    def disks_of_path(self, path):
        """Numéros des disques physiques qui portent le volume d'un chemin (vide : réseau, inconnu)."""
        if not path:
            return set()
        W = _win()
        p = os.path.abspath(path)
        while not os.path.exists(p) and os.path.dirname(p) != p:
            p = os.path.dirname(p)
        buf = W.ct.create_unicode_buffer(1024)
        if not W.k.GetVolumePathNameW(p, buf, 1024):
            return set()
        vbuf = W.ct.create_unicode_buffer(128)
        if not W.k.GetVolumeNameForVolumeMountPointW(buf.value, vbuf, 128):
            return set()
        return set(self._volume_disks(vbuf.value))

    def pagefiles(self):
        vals = []
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                               r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management")
            for name in ("ExistingPageFiles", "PagingFiles"):
                try:
                    v = winreg.QueryValueEx(k, name)[0]
                    vals.extend(v if isinstance(v, list) else [v])
                except OSError:
                    pass
        except OSError:
            pass
        return parse_pagefiles(vals, os.environ.get("SystemDrive") or "C:")

    def lock_volume(self, guid, dismount=True, tries=20):
        """Verrouille (et démonte) un volume ; renvoie la poignée à garder ouverte. OSError si impossible."""
        W = _win()
        h = W.open(guid.rstrip("\\"), GENERIC_READ | GENERIC_WRITE)
        try:
            for i in range(tries):
                try:
                    W.ioctl(h, FSCTL_LOCK_VOLUME, what="FSCTL_LOCK_VOLUME")
                    break
                except OSError:
                    if i == tries - 1:
                        raise
                    time.sleep(0.5)
            if dismount:
                W.ioctl(h, FSCTL_DISMOUNT_VOLUME, what="FSCTL_DISMOUNT_VOLUME")
            return h
        except OSError:
            W.close(h)
            raise

    def unlock_volume(self, h, unlock=True):
        W = _win()
        if unlock:
            try:
                W.ioctl(h, FSCTL_UNLOCK_VOLUME, what="FSCTL_UNLOCK_VOLUME")
            except OSError:
                pass
        W.close(h)

    def set_offline(self, n, offline):
        rc, out, err = _run_ps("try { Set-Disk -Number %d -IsOffline $%s -ErrorAction Stop; exit 0 } "
                          "catch { Write-Output $_.Exception.Message; exit 1 }" % (int(n), "true" if offline else "false"),
                          120)
        self._cache.pop("storage", None)
        return rc == 0, (out + err).strip()

    def open_disk(self, n, write=False):
        return DiskHandle(n, write)

    def reinit_media(self, n, method_value, timeout_s):
        """method_value None : sans structure d'options (le pilote choisit l'effacement du contrôleur)."""
        with DiskHandle(n, write=True) as d:
            d.ioctl(IOCTL_STORAGE_REINITIALIZE_MEDIA,
                    None if method_value is None else build_reinit_media(method_value, timeout_s), 0,
                    what="IOCTL_STORAGE_REINITIALIZE_MEDIA")

    def update_properties(self, n):
        try:
            with DiskHandle(n) as d:
                d.ioctl(IOCTL_DISK_UPDATE_PROPERTIES, what="IOCTL_DISK_UPDATE_PROPERTIES")
        except OSError:
            pass


BACKEND = None


def backend():
    global BACKEND
    if BACKEND is None:
        BACKEND = WinBackend()
    return BACKEND


# ── garde-fous ───────────────────────────────────────────────────────────────

def _program_paths():
    """Emplacements de Mosaïk lui-même : l'exécutable, le dossier des sources ou de l'exe extrait."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return [p for p in (sys.executable, getattr(sys, "_MEIPASS", None), here) if p]


def _bitlocker_of(vol, storage):
    """État BitLocker d'un volume chiffré, en cours de conversion ou verrouillé (sinon None).
    Win32_EncryptableVolume liste aussi les volumes non chiffrés : ils sont ignorés."""
    for b in (storage or {}).get("bitlocker") or ():
        if str(b.get("ProtectionStatus")) not in ("1", "2") and str(b.get("ConversionStatus") or "0") == "0":
            continue
        dev = str(b.get("DeviceID") or "").rstrip("\\").lower()
        letter = str(b.get("DriveLetter") or "").upper()
        if (dev and dev == vol["guid"].rstrip("\\").lower()) or \
                (letter and any(m.upper().startswith(letter) for m in vol.get("mounts") or ())):
            return b
    return None


def _vol_name(v):
    return (v.get("mounts") or [""])[0] or v["guid"]


def disk_volumes(n, be=None):
    be = be or backend()
    return [v for v in be.volumes() if n in v.get("disks", ())]


def safety_problems(device, protected_paths=(), deep=False, be=None):
    """Raisons qui interdisent l'effacement (vide = autorisé). deep : essaie aussi de verrouiller les volumes."""
    be = be or backend()
    n = disk_number(device)
    if n is None:
        return ["seul un disque physique entier (\\\\.\\PhysicalDriveN) peut être effacé, pas %s" % (device or "?")]
    probs = []
    if not be.is_admin():
        probs.append("droits administrateur nécessaires")
    st = normalize_storage(be.storage())
    disks = {}
    for d in (st or {}).get("disks") or ():
        disks[as_int(d.get("Number"))] = d
    if not disks:
        probs.append("impossible de vérifier les disques système et de démarrage (Get-Disk indisponible)")
    else:
        d = disks.get(n)
        if d is None:
            return sorted(set(probs + ["disque introuvable : %s" % device_path(n)]))
        if as_bool(d.get("IsSystem")):
            probs.append("disque système (partition système EFI ou de démarrage)")
        if as_bool(d.get("IsBoot")):
            probs.append("disque de démarrage (contient Windows)")
        if as_bool(d.get("IsReadOnly")):
            probs.append("disque en lecture seule (attribut Windows ou protection matérielle)")
        if as_int(d.get("Size")) <= 0:
            probs.append("aucun support dans ce lecteur")
    sysdrive = (os.environ.get("SystemDrive") or "C:").rstrip("\\") + "\\"
    checks = [(sysdrive, "disque système (contient %s)" % sysdrive),
              (os.environ.get("SystemRoot") or os.environ.get("windir"), "disque qui contient Windows")]
    checks += [(p, "disque qui contient Mosaïk (%s)" % p) for p in _program_paths()]
    checks += [(p, "fichier d'échange actif sur ce disque (%s)" % p) for p in be.pagefiles()]
    checks += [(p, "le dossier %s est sur ce disque" % os.path.normpath(p)) for p in protected_paths or () if p]
    for path, why in checks:
        if path and n in be.disks_of_path(path):
            probs.append(why)
    vols = disk_volumes(n, be)
    for v in vols:
        if len(v.get("disks") or ()) > 1:
            probs.append("le volume %s s'étend sur plusieurs disques (volume fractionné ou miroir)" % _vol_name(v))
        bl = _bitlocker_of(v, st)
        if bl and str(bl.get("ConversionStatus")) in ("2", "3", "4", "5"):
            probs.append("chiffrement ou déchiffrement BitLocker en cours sur %s : attendez la fin" % _vol_name(v))
    if deep and not probs:
        for v in vols:
            try:
                be.unlock_volume(be.lock_volume(v["guid"], dismount=False, tries=6))
            except OSError as e:
                bl = " (volume BitLocker)" if _bitlocker_of(v, st) else ""
                probs.append("le volume %s%s ne peut pas être verrouillé : un programme l'utilise (explorateur, "
                             "antivirus, indexation…) — fermez-le puis réessayez [%s]" % (_vol_name(v), bl, e))
    return sorted(set(probs))


# ── inspection et plan ───────────────────────────────────────────────────────

def inspect(device, be=None):
    """Identité du disque et méthodes possibles, de la plus sûre à la moins sûre."""
    be = be or backend()
    n = disk_number(device)
    if n is None:
        raise _err("seul un disque physique entier (\\\\.\\PhysicalDriveN) peut être effacé")
    st = normalize_storage(be.storage()) or {}
    d = next((x for x in st.get("disks") or () if as_int(x.get("Number"), -1) == n), {})
    size, sector = be.geometry(n)
    size = max(0, as_int(size)) or max(0, as_int(d.get("Size")))
    sector = sector_size_or_zero(sector) or sector_size_or_zero(d.get("LogicalSectorSize")) or 512
    desc = be.device_descriptor(n)
    bus = desc.get("bus") or bus_name(d.get("BusType"))
    penalty = be.seek_penalty(n)
    ssd = bus == "nvme" or penalty is False
    build = be.windows_build()
    info = {"device": device_path(n), "disk": n, "name": "PhysicalDrive%d" % n, "size": size, "sector_size": sector,
            "model": (desc.get("product") or d.get("FriendlyName") or "").strip(),
            "serial": (desc.get("serial") or str(d.get("SerialNumber") or "")).strip(),
            "rotational": penalty is True, "ssd": ssd, "transport": bus, "windows_build": build,
            "methods": [], "notes": [], "guarantees": {}, "nvme_sanitize": False, "ata": False, "frozen": False,
            "hidden": {}, "hidden_text": {},
            "volumes": [{"name": _vol_name(v), "guid": v["guid"], "bitlocker": bool(_bitlocker_of(v, st))}
                        for v in disk_volumes(n, be)]}
    from turbo import sanitize_win_natif as natif
    ctrl = []                                   # méthodes intégrées au contrôleur, de la plus sûre à la moins sûre
    if bus == "nvme":
        cap = parse_nvme_identify(be.nvme_identify(n))
        info["model"] = cap.get("model") or info["model"]
        info["serial"] = cap.get("serial") or info["serial"]
        ns = parse_nvme_ns(be, n) if cap else {}
        if not cap:
            info["notes"].append("identification NVMe impossible (pilote du fabricant au lieu du pilote Windows ?) : "
                                 "commandes du contrôleur non proposées ; la clé de secours Mosaïk ou l'outil du "
                                 "fabricant peut les envoyer")
        elif not (cap["sanitize_crypto"] or cap["sanitize_block"]):
            info["notes"].append("ce SSD NVMe n'annonce pas la commande Sanitize"
                                 + (" : Format NVM avec effacement sécurisé proposé à la place" if cap["format"] and ns
                                    else ""))
        elif build < SANITIZE_MIN_BUILD:
            info["notes"].append("le sanitize NVMe par Windows demande Windows 10 21H1 (build %d) ou plus récent : "
                                 "mettez Windows à jour" % SANITIZE_MIN_BUILD)
        else:
            ctrl += [m for m, k in (("win-nvme-sanitize-crypto", "sanitize_crypto"),
                                    ("win-nvme-sanitize-block", "sanitize_block")) if cap[k]]
        if cap.get("sanitize_overwrite"):
            ctrl.append("win-nvme-sanitize-overwrite")
        if cap.get("format") and ns:
            ctrl += (["win-nvme-format-crypto"] if cap["format_crypto"] else []) + ["win-nvme-format-user"]
        info["nvme_sanitize"] = any("sanitize" in m for m in ctrl)
    elif bus in ATA_BUSES:
        ident = natif.ata_identify(be, n)
        if ident:
            info["ata"] = True
            info["model"] = info["model"] or ident["model"]
            info["serial"] = info["serial"] or ident["serial"]
            info["erase_minutes"] = max(ident["erase_minutes"], ident["enhanced_minutes"])
            if ident["rotation"] == 1 and penalty is None:
                ssd = info["ssd"] = True
            if ident["sanitize_crypto"]:
                ctrl.append("win-ata-sanitize-crypto")
            if ident["sanitize_block"]:
                ctrl.append("win-ata-sanitize-block")
            if ident["security_supported"]:
                if ident["frozen"]:
                    info["frozen"] = True
                    info["notes"].append(natif.FROZEN_HELP)
                elif ident["locked"] or ident["count_expired"]:
                    info["notes"].append("sécurité ATA verrouillée par un mot de passe inconnu : ATA Security Erase "
                                         "impossible ici")
                else:
                    ctrl += (["win-ata-secure-erase-enhanced"] if ident["enhanced_erase"] else []) \
                        + ["win-ata-secure-erase"]
            hidden = natif.hidden_areas(be, n, ident)
            info["hidden"] = hidden
            info["hidden_text"] = natif.hidden_text(hidden)
            if hidden and (hidden["hpa"] or hidden["dco_hidden"]):
                info["notes"].append("zone cachée détectée (HPA : %s ; DCO : %s) : elle sera retirée avant "
                                     "l'effacement" % (info["hidden_text"]["hpa"], info["hidden_text"]["dco"]))
        elif ssd:
            info["notes"].append("SSD SATA : les commandes ATA ne passent pas (contrôleur RAID, pilote du "
                                 "fabricant ?) ; démarrez sur la clé de secours Mosaïk pour ATA Secure Erase")
    flash = bus in ("usb", "sd", "mmc")
    if flash:
        info["notes"].append(FLASH_NOTE)
    overwrite_first = info["rotational"] or flash or (penalty is None and not ssd)
    order = (("win-overwrite-zero-verify",) + OVERWRITE_ORDER[:2]) if overwrite_first else OVERWRITE_ORDER
    info["methods"] = list(order) + ctrl if overwrite_first else ctrl + list(order)
    for m in OVERWRITE_ORDER:
        info["guarantees"][m] = "élevée" if info["rotational"] else "limitée sur SSD" if ssd else \
            "limitée (mémoire flash)" if flash else "élevée sur disque dur, limitée sur SSD"
    if ssd or penalty is None:
        info["notes"].append(("SSD" if ssd else "type de disque inconnu") + " : l'écrasement n'atteint pas les zones "
                             "de réserve du contrôleur (cellules remappées) ; son effacement n'est pas garanti"
                             + (" — préférez l'effacement du contrôleur proposé en premier" if ctrl and ssd else ""))
    if any(v["bitlocker"] for v in info["volumes"]):
        info["notes"].append("volume BitLocker présent : il sera détruit avec tout le disque")
    info["notes"].append(SMART_NOTE)
    info["serial"] = info["serial"] or info["name"]
    return info


def parse_nvme_ns(be, n):
    fn = getattr(be, "nvme_identify_ns", None)
    from turbo import sanitize_win_natif as natif
    return natif.parse_nvme_identify_ns(fn(n)) if fn else {}


CONTROLLER_OPS = {
    "win-nvme-sanitize-overwrite": "IOCTL_STORAGE_PROTOCOL_COMMAND NVMe Sanitize SANACT=3 (overwrite)",
    "win-nvme-format-crypto": "IOCTL_STORAGE_PROTOCOL_COMMAND NVMe Format NVM SES=2 (cryptographique), "
                              "repli IOCTL_STORAGE_REINITIALIZE_MEDIA",
    "win-nvme-format-user": "IOCTL_STORAGE_PROTOCOL_COMMAND NVMe Format NVM SES=1 (données), "
                            "repli IOCTL_STORAGE_REINITIALIZE_MEDIA",
    "win-ata-sanitize-crypto": "IOCTL_ATA_PASS_THROUGH SANITIZE DEVICE (CRYPTO SCRAMBLE EXT)",
    "win-ata-sanitize-block": "IOCTL_ATA_PASS_THROUGH SANITIZE DEVICE (BLOCK ERASE EXT)",
    "win-ata-secure-erase-enhanced": "IOCTL_ATA_PASS_THROUGH SECURITY SET PASSWORD + ERASE PREPARE + ERASE UNIT "
                                     "(amélioré, mot de passe temporaire « mosaik »)",
    "win-ata-secure-erase": "IOCTL_ATA_PASS_THROUGH SECURITY SET PASSWORD + ERASE PREPARE + ERASE UNIT "
                            "(normal, mot de passe temporaire « mosaik »)",
}


def commands(info, method):
    """Opérations exactes, affichées avant l'exécution."""
    n, dev = info["disk"], info["device"]
    ops = [["FSCTL_LOCK_VOLUME", "+", "FSCTL_DISMOUNT_VOLUME", v["name"]] for v in info.get("volumes") or ()]
    ops.append(["powershell", "Set-Disk", "-Number", str(n), "-IsOffline", "$true"])
    h = info.get("hidden") or {}
    if h.get("hpa"):
        ops.append(["DeviceIoControl", dev, "IOCTL_ATA_PASS_THROUGH", "SET MAX ADDRESS EXT", "(retrait HPA)"])
    if h.get("dco_hidden"):
        ops.append(["DeviceIoControl", dev, "IOCTL_ATA_PASS_THROUGH", "DEVICE CONFIGURATION RESTORE", "(retrait DCO)"])
    if method in SANITIZE_METHOD:
        ops.append(["DeviceIoControl", dev, "IOCTL_STORAGE_REINITIALIZE_MEDIA",
                    "SanitizeMethod=" + ("StorageSanitizeMethodCryptoErase" if method.endswith("crypto")
                                         else "StorageSanitizeMethodBlockErase")])
    elif method in CONTROLLER_OPS:
        ops.append(["DeviceIoControl", dev, CONTROLLER_OPS[method]])
    elif method in PASSES:
        k = len(PASSES[method])
        for i, kind in enumerate(PASSES[method]):
            ops.append(["WriteFile", dev, "passage %d/%d : %s" % (i + 1, k, PASS_LABELS[kind]),
                        "octets 0 à %d" % info["size"], "blocs de %d Mio alignés sur %d o" % (BLOCK >> 20,
                                                                                            info["sector_size"])])
    else:
        raise _err("méthode inconnue : %s" % method)
    if info.get("ssd"):
        ops.append(["DeviceIoControl", dev, "IOCTL_STORAGE_MANAGE_DATA_SET_ATTRIBUTES", "TRIM du disque entier"])
    ops.append(["WriteFile", dev, "zéros sur le premier et le dernier Mio", "(MBR, GPT principale, GPT de secours)"])
    ops.append(["DeviceIoControl", dev, "IOCTL_DISK_DELETE_DRIVE_LAYOUT", "(repli : Clear-Disk -RemoveData)"])
    ops.append(["DeviceIoControl", dev, "IOCTL_DISK_UPDATE_PROPERTIES"])
    if method.endswith("-verify"):
        ops.append(["ReadFile", dev, "relecture intégrale : chaque octet doit valoir zéro"])
    ops.append(["ReadFile", dev, "vérification : échantillons répartis + premiers et derniers Mio"])
    ops.append(["powershell", "Set-Disk", "-Number", str(n), "-IsOffline", "$false"])
    if info.get("init_gpt"):
        ops.append(["DeviceIoControl", dev, "IOCTL_DISK_CREATE_DISK", "GPT vierge", "(repli : Initialize-Disk)"])
    return ops


def candidates(be=None):
    """Disques physiques proposés (les garde-fous sont réévalués à chaque plan)."""
    be = be or backend()
    st = normalize_storage(be.storage()) or {}
    res = []
    for d in sorted(st.get("disks") or (), key=lambda x: as_int(x.get("Number"))):
        n = as_int(d.get("Number"))
        pen = be.seek_penalty(n)
        bus = bus_name(d.get("BusType"))
        res.append({"path": device_path(n), "size": max(0, as_int(d.get("Size"))),
                    "model": str(d.get("FriendlyName") or "").strip(), "serial": str(d.get("SerialNumber") or "").strip(),
                    "tran": bus, "ssd": bus == "nvme" or pen is False,
                    "problems": safety_problems(device_path(n), be=be)})
    return res


# ── échantillons, écrasement, exécution ──────────────────────────────────────

def read_samples(be, n, offsets, size=4096):
    out = []
    with be.open_disk(n) as d:
        for off in offsets:
            try:
                data = d.read_at(off, size)
                if len(data) != size:
                    raise OSError("lecture courte")
                out.append(hashlib.sha256(data).hexdigest() + (":z" if not data.strip(b"\x00") else ""))
            except OSError:
                out.append("illisible")
    return out


def overwrite(write_at, size, sector, passes, progress=None, should_stop=None, block=BLOCK):
    """Écrit tout le disque, passage par passage, par blocs alignés. Renvoie le nombre d'octets écrits."""
    sector = sector_size_or_zero(sector) or 512
    block = max(sector, block // sector * sector)
    size = max(0, as_int(size))
    usable = size - size % sector
    zero = bytes(block)
    total, done, t0 = usable * len(passes), 0, time.time()
    for i, kind in enumerate(passes):
        off = 0
        while off < usable:
            if should_stop and should_stop():
                raise Stopped()
            n = min(block, usable - off)
            write_at(off, (zero if n == block else bytes(n)) if kind == "zero" else os.urandom(n))
            off += n
            done += n
            if progress:
                el = max(1e-6, time.time() - t0)
                speed = done / el
                progress({"pass": i + 1, "passes": len(passes), "pass_label": PASS_LABELS[kind], "done": done,
                          "total": total, "pct": round(done * 100.0 / total, 1) if total else 100.0,
                          "speed": int(speed), "eta": int((total - done) / speed) if speed else None})
    return done


def lock_disk_volumes(be, n, logger=None):
    """Verrouille et démonte tous les volumes du disque. Renvoie les poignées à garder ouvertes."""
    held = []
    try:
        for v in disk_volumes(n, be):
            try:
                held.append(be.lock_volume(v["guid"], dismount=True))
            except OSError as e:
                raise _err("le volume %s ne peut pas être verrouillé : un programme l'utilise (explorateur, antivirus, "
                           "BitLocker…) — fermez-le puis réessayez [%s]" % (_vol_name(v), e))
            if logger:
                logger.info("SANITIZE", "volume verrouillé et démonté", volume=_vol_name(v))
    except Exception:
        for h in held:
            be.unlock_volume(h)
        raise
    return held


def _wait_sanitize(be, n, job, logger, timeout):
    """Après IOCTL_STORAGE_REINITIALIZE_MEDIA : suit le journal Sanitize Status s'il est lisible."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = parse_sanitize_log(be.nvme_sanitize_log(n))
        if not st:
            return "journal sanitize illisible : fin déduite du retour de l'IOCTL"
        if st["status"] == 3:
            raise _err("le contrôleur NVMe signale un échec du sanitize")
        if st["status"] != 2:
            return "journal sanitize : terminé (état %d)" % st["status"]
        with job.lock:
            job.progress = {"pass": 1, "passes": 1, "pass_label": "sanitize", "pct": st["progress"],
                            "done": None, "total": None, "speed": None, "eta": None}
        if logger:
            logger.info("SANITIZE", "effacement en cours", progression="%d %%" % st["progress"])
        time.sleep(2)
    raise _err("délai dépassé en attendant la fin du sanitize")


def _run_method(be, n, plan, job, logger, timeout, size):
    """Exécute la méthode choisie. Renvoie (méthode réellement exécutée, remarques)."""
    from turbo import sanitize_win_natif as natif
    method = plan["method"]

    def progress(p):
        with job.lock:
            job.progress = p

    def pct(label):
        return lambda v: progress({"pass": 1, "passes": 1, "pass_label": label, "pct": v, "done": None,
                                   "total": None, "speed": None, "eta": None})

    if method in SANITIZE_METHOD:
        be.reinit_media(n, SANITIZE_METHOD[method], timeout)
        return ("NVMe Sanitize %s (IOCTL_STORAGE_REINITIALIZE_MEDIA)" % (
            "crypto erase" if method.endswith("crypto") else "block erase"), [_wait_sanitize(be, n, job, logger, timeout)])
    if method == "win-nvme-sanitize-overwrite":
        done = natif.nvme_sanitize_overwrite(be, n, timeout)
        return done, [_wait_sanitize(be, n, job, logger, timeout)]
    if method in ("win-nvme-format-crypto", "win-nvme-format-user"):
        cap = parse_nvme_identify(be.nvme_identify(n))
        ns = parse_nvme_ns(be, n)
        if not cap or not ns:
            raise _err("identification NVMe impossible au lancement : Format NVM annulé")
        return natif.nvme_format(be, n, method.endswith("crypto"), cap, ns, timeout), []
    if method.startswith("win-ata-secure-erase"):
        return natif.ata_secure_erase(be, n, method.endswith("enhanced"), timeout), []
    if method.startswith("win-ata-sanitize"):
        return natif.ata_sanitize(be, n, "crypto" if method.endswith("crypto") else "block", timeout,
                                  pct("sanitize")), []
    with be.open_disk(n, write=True) as disk:
        overwrite(disk.write_at, size, plan["sector_size"], PASSES[method], progress, lambda: job.stop_requested)
        disk.flush()
    return "%s (WriteFile sur %s, %d octets)" % (plan["label"], plan["device"], size - size % plan["sector_size"]), []


def _edges_zero(be, n, size, sector):
    from turbo import sanitize_win_natif as natif
    head, tail = natif.read_edges(be, n, size, sector)
    return head is not None and not (head.strip(b"\0") or tail.strip(b"\0")), (len(head) + len(tail) if head else 0)


def worker(plan, logger, report_dir, be=None):
    from turbo import sanitize as s
    from turbo import sanitize_win_natif as natif
    be = be or backend()
    job = s.JOB
    n, dev, method = plan["disk"], plan["device"], plan["method"]
    size, sector = plan["size"], plan["sector_size"]
    held, offline, result, error, notes, steps = [], False, None, None, [], []
    tables, state_before, hidden = None, None, None

    def step(name, status, detail):
        steps.append({"etape": name, "statut": status, "detail": detail})
        if logger:
            (logger.info if status == "ok" else logger.warn)("SANITIZE", name, statut=status, detail=detail)

    try:
        offsets = s.sample_offsets(plan["size"], seed=plan["token"])
        before = read_samples(be, n, offsets)
        state_before = natif.disk_state(be, n, size, sector)
        if logger:
            logger.warn("SANITIZE", "effacement définitif lancé", disque=dev, modele=plan["model"],
                        serie=plan["serial"], methode=method)
        held = lock_disk_volumes(be, n, logger)
        offline, msg = be.set_offline(n, True)
        if not offline:
            notes.append("mise hors ligne refusée par Windows (%s) : volumes verrouillés, écriture tentée quand même"
                         % (msg[-200:] or "?"))
        if logger:
            logger.info("SANITIZE", "disque hors ligne" if offline else "mise hors ligne impossible", disque=dev)
        timeout = int(max(3600, int(plan.get("erase_minutes") or 0) * 120 + 600, size / 25e6 + 3600))
        if plan.get("hidden"):
            hidden = natif.remove_hidden(be, n, plan["hidden"])
            changed = "retirée" in hidden["hpa"] + hidden["dco"]
            step("zones cachées HPA / DCO", "ok" if "échec" not in hidden["hpa"] + hidden["dco"] else "échec",
                 "HPA : %s ; DCO : %s" % (hidden["hpa"], hidden["dco"]))
            if changed:
                be.update_properties(n)
                size = max(size, as_int(be.geometry(n)[0]))
        executed, extra = _run_method(be, n, plan, job, logger, timeout, size)
        notes += extra
        step("effacement", "ok", executed)
        if plan.get("ssd"):
            step("TRIM", *natif.trim_all(be, n, size))
        tables, detail = natif.wipe_tables(be, n, size, sector)
        step("tables de partitions", tables, detail)
        be.update_properties(n)
        with job.lock:
            job.state, job.progress = "verification", None
        after = read_samples(be, n, offsets)
        check = s.verify(before, after)
        if method in PASSES:                    # dernier passage = zéros : tous les échantillons doivent être nuls
            check["ok"] = bool(check["ok"] and check["zeros_after"] == check["samples"])
        check["edges_zero"], check["edges_bytes"] = _edges_zero(be, n, size, sector)
        if method.endswith("-verify"):
            def progress(p):
                with job.lock:
                    job.progress = p
            full = natif.full_zero_check(be, n, size, sector, progress, lambda: job.stop_requested)
            check["full_read"] = full
            step("relecture intégrale", "ok" if full["ok"] else "échec",
                 "%d octets relus, %d blocs non nuls, %d illisibles" % (full["read"], full["nonzero_blocks"],
                                                                      full["unreadable"]))
            check["ok"] = bool(check["ok"] and full["ok"])
        check["ok"] = bool(check["ok"] and (check["edges_zero"] or tables == "repli"))
        result = {"device": dev, "model": plan["model"], "serial": plan["serial"], "size": plan["size"],
                  "size_after": size, "method": method, "label": plan["label"], "executed": executed,
                  "guarantee": plan["guarantee"], "transport": plan.get("transport"), "ssd": plan.get("ssd"),
                  "platform": "Windows (build %s)" % plan.get("windows_build", "?"),
                  "operations": [" ".join(c) for c in plan["commands"]], "notes": [x for x in notes if x],
                  "hidden_areas": hidden or natif.hidden_text(plan.get("hidden")), "steps": steps,
                  "smart_note": SMART_NOTE, "state_before": state_before,
                  "started": datetime.datetime.fromtimestamp(job.started).isoformat(timespec="seconds"),
                  "finished": None, "duration_s": None, "verification": check}
    except Stopped:
        error = ("arrêté à votre demande : le disque n'est effacé qu'en partie et ses données restantes restent "
                 "lisibles. Relancez un effacement complet.")
    except Exception as e:  # noqa: BLE001
        error = str(e)
    finally:
        for h in held:
            be.unlock_volume(h, unlock=False)
        if offline:
            ok, msg = be.set_offline(n, False)
            if not ok:
                if result:
                    result["notes"].append("remise en ligne impossible : Gestion des disques > clic droit > En ligne")
                if logger:
                    logger.err("SANITIZE", "remise en ligne impossible", disque=dev, erreur=msg[-200:])
    if result:
        _finish(be, n, plan, result, size, sector, tables, step)
    if result:
        try:
            result["certificate"] = s.write_certificate(result, report_dir) if report_dir else None
        except OSError as e:
            result["certificate"] = None
            error = "certificat non écrit : %s" % e
        ok = result["verification"]["ok"] and not error
        with job.lock:
            job.result = result
            job.state = "termine" if ok else "erreur"
            job.message = error or ("" if ok else "vérification incomplète : des échantillons, le début ou la fin "
                                    "du disque ne sont pas effacés")
        if logger:
            v = result["verification"]
            (logger.ok if ok else logger.err)("SANITIZE", "effacement terminé" if ok else "vérification en échec",
                                              disque=dev, echantillons_modifies="%d/%d" % (v["changed"], v["comparable"]),
                                              duree_s=result["duration_s"])
    else:
        with job.lock:
            job.state, job.message = "erreur", error or "erreur inconnue"
        if logger:
            logger.err("SANITIZE", "effacement interrompu", disque=dev, erreur=error)


def _finish(be, n, plan, result, size, sector, tables, step):
    """Disque remis en ligne : repli Clear-Disk si besoin, GPT vierge sur demande, état après."""
    from turbo import sanitize as s
    from turbo import sanitize_win_natif as natif
    check = result["verification"]
    if tables == "repli":
        st, detail = natif.clear_disk_ps(be, n)
        step("tables de partitions (repli)", st, detail)
        check["edges_zero"], check["edges_bytes"] = _edges_zero(be, n, size, sector)
        check["ok"] = bool(check["ok"] and check["edges_zero"])
    if plan.get("init_gpt"):
        step("initialisation", *natif.init_gpt(be, n))
    try:
        result["state_after"] = natif.disk_state(be, n, size, sector)
    except Exception as e:  # noqa: BLE001
        result["state_after"] = {"erreur": str(e)}
    result["finished"] = datetime.datetime.now().isoformat(timespec="seconds")
    result["duration_s"] = round(time.time() - s.JOB.started, 1)
