"""Surveillance CPU, RAM et températures (fonction Pro « surveillance »).

Relevés légers toutes les 2 s, bibliothèque standard uniquement. Aucune fonction ne lève :
une source absente donne None (« non disponible »). Le débit de lecture vient de Basic.
"""
import ctypes
import glob
import json
import os
import threading
import time
import urllib.request

WINDOWS = os.name == "nt"
PROC = "/proc"
SYS = "/sys/class"
LHM_URL = "http://127.0.0.1:8085/data.json"
PERIODE = 2.0
# (avertissement, critique) en °C ; réglables par config.json : {"seuils_temperature": {"hdd": [50, 55]}}
SEUILS = {"hdd": (50, 55), "ssd": (70, 75), "nvme": (70, 75), "cpu": (90, 95)}
HYSTERESIS = 5


def _lire(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return None


# --- Linux -----------------------------------------------------------------

def parse_stat(text):
    """(inactif, total) depuis /proc/stat, ou None."""
    try:
        v = [int(x) for x in text.split("\n", 1)[0].split()[1:9]]
        return v[3] + v[4], sum(v)
    except Exception:
        return None


def parse_meminfo(text):
    """RAM utilisée en %, depuis /proc/meminfo, ou None."""
    try:
        d = {l.split(":")[0]: int(l.split()[1]) for l in text.splitlines() if ":" in l}
        return round(100.0 * (1 - d["MemAvailable"] / float(d["MemTotal"])), 1)
    except Exception:
        return None


def _temps_linux():
    """Température CPU (°C) : hwmon (coretemp, k10temp…), sinon thermal_zone."""
    vals = []
    for d in glob.glob(os.path.join(SYS, "hwmon", "hwmon*")):
        if (_lire(os.path.join(d, "name")) or "").strip() in ("coretemp", "k10temp", "zenpower", "cpu_thermal"):
            vals += [_lire(p) for p in glob.glob(os.path.join(d, "temp*_input"))]
    if not any(vals):
        for d in glob.glob(os.path.join(SYS, "thermal", "thermal_zone*")):
            if (_lire(os.path.join(d, "type")) or "").strip() in ("x86_pkg_temp", "cpu-thermal", "soc_thermal", "acpitz"):
                vals.append(_lire(os.path.join(d, "temp")))
    out = []
    for v in vals:
        try:
            out.append(int(v) / 1000.0)
        except (TypeError, ValueError):
            pass
    return (max(out), "linux") if out else (None, None)


# --- Windows ---------------------------------------------------------------

def _win_cpu():
    """(inactif, total) via GetSystemTimes (le temps noyau inclut l'inactif)."""
    from ctypes import wintypes
    i, k, u = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(i), ctypes.byref(k), ctypes.byref(u)):
        return None
    ft = lambda f: (f.dwHighDateTime << 32) | f.dwLowDateTime  # noqa: E731
    return ft(i), ft(k) + ft(u)


def _win_ram():
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + \
                   [(n, ctypes.c_ulonglong) for n in ("t", "a", "tp", "ap", "tv", "av", "ae")]
    m = MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(m)
    return float(m.dwMemoryLoad) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else None


def parse_lhm(data):
    """Température CPU max dans le data.json de LibreHardwareMonitor, ou None."""
    found = []

    def walk(n, cpu):
        cpu = cpu or "cpu" in str(n.get("ImageURL", "")).lower()
        val = str(n.get("Value", ""))
        if cpu and val.endswith("°C"):
            try:
                found.append(float(val[:-2].strip().replace(",", ".")))
            except ValueError:
                pass
        for c in n.get("Children") or []:
            walk(c, cpu)
    try:
        walk(data, False)
    except Exception:
        return None
    return max(found) if found else None




# Un seul PowerShell toutes les 30 s, dans un fil séparé : températures CPU (zones thermiques
# Windows, puis ACPI) et de tous les disques (compteurs de fiabilité du stockage, sans outil externe).
PS_TEMP = (
    "$c=@(); try { $c += Get-CimInstance Win32_PerfFormattedData_Counters_ThermalZoneInformation -EA Stop |"
    " % { $_.HighPrecisionTemperature / 10 - 273.15 } } catch {};"
    " if (-not $c) { try { $c += (Get-Counter '\\Thermal Zone Information(*)\\Temperature' -EA Stop).CounterSamples |"
    " % { $_.CookedValue - 273.15 } } catch {} };"
    " if (-not $c) { try { $c += Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -EA Stop |"
    " % { $_.CurrentTemperature / 10 - 273.15 } } catch {} };"
    " $d=@(); try { Get-PhysicalDisk | % { $t = ($_ | Get-StorageReliabilityCounter -EA SilentlyContinue).Temperature;"
    " if ($t) { $d += @{t=[double]$t; m=[string]$_.MediaType; b=[string]$_.BusType} } } } catch {};"
    " @{cpu=@($c); disques=@($d)} | ConvertTo-Json -Compress -Depth 3")
_WIN = {"at": 0.0, "busy": False, "cpu": (None, None), "disque": (None, None)}


def parse_ps_temp(text):
    """Sortie de PS_TEMP -> ((°C CPU, source) , (°C disque le plus chaud, type))."""
    d = json.loads(text or "{}") or {}
    cpu = [float(v) for v in d.get("cpu") or [] if isinstance(v, (int, float)) and 0 < v < 130]
    best = (None, None)
    for x in d.get("disques") or []:
        t = x.get("t") if isinstance(x, dict) else None
        if isinstance(t, (int, float)) and 0 < t < 130 and (best[0] is None or t > best[0]):
            kind = "nvme" if "nvme" in str(x.get("b", "")).lower() else ("ssd" if "ssd" in str(x.get("m", "")).lower() else "hdd")
            best = (float(t), kind)
    return ((round(max(cpu), 1), "Windows") if cpu else (None, None)), best


def _win_refresh():
    try:
        with urllib.request.urlopen(LHM_URL, timeout=0.5) as r:
            t = parse_lhm(json.loads(r.read().decode("utf-8")))
        lhm = (t, "LibreHardwareMonitor") if t is not None else None
    except Exception:
        lhm = None
    try:
        import subprocess
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", PS_TEMP],
                           capture_output=True, text=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        cpu, disque = parse_ps_temp(r.stdout.strip())
    except Exception:
        cpu, disque = (None, None), (None, None)
    _WIN.update(cpu=lhm or cpu, disque=disque, at=time.time(), busy=False)


def _temps_windows():
    """Dernier relevé (rafraîchi en arrière-plan toutes les 30 s)."""
    if not _WIN["busy"] and time.time() - _WIN["at"] > 30:
        _WIN["busy"] = True
        threading.Thread(target=_win_refresh, daemon=True).start()
    return _WIN["cpu"]


# --- Disque en cours d'analyse (réutilise turbo.health de Basic) -----------

def temp_disque(dev):
    """(°C, type « hdd »/« ssd »/« nvme ») via turbo.health.check de Basic, ou (None, None)."""
    try:
        from turbo import health
        items = health.check(dev).get("items", [])
        labels = " ".join(i["label"] for i in items)
        kind = "nvme" if "NVMe" in labels else ("ssd" if "SSD" in labels else "hdd")
        for i in items:
            if i["label"] == "Température":
                return float(str(i["value"]).split()[0]), kind
    except Exception:
        pass
    return None, None


# --- Seuils ----------------------------------------------------------------

def niveau(temp, kind, seuils=SEUILS):
    """« ok », « avertissement » ou « critique » (« ok » si inconnu)."""
    if temp is None or kind not in seuils:
        return "ok"
    warn, crit = seuils[kind]
    return "critique" if temp >= crit else ("avertissement" if temp >= warn else "ok")


def _seuils():
    s = dict(SEUILS)
    try:
        from . import licence
        for k, v in (licence.config().get("seuils_temperature") or {}).items():
            if k in s:
                s[k] = (float(v[0]), float(v[1]))
    except Exception:
        pass
    return s


class Surveillance:
    """Relève, évalue les seuils et met en pause / reprend la tâche de Basic.

    `app.pause_job()` / `app.resume_job()` / `app.current_device()` sont facultatifs.
    """

    def __init__(self, app=None, seuils=None):
        self.app, self.seuils = app, seuils or _seuils()
        self.prev, self.en_pause = None, False
        self.disque = (None, None, 0.0, False)  # temp, type, instant, en cours
        self.etat = {}
        self._lock = threading.Lock()

    # Sources (remplaçables en test)
    def cpu_times(self):
        return _win_cpu() if WINDOWS else parse_stat(_lire(os.path.join(PROC, "stat")) or "")

    def ram(self):
        return _win_ram() if WINDOWS else parse_meminfo(_lire(os.path.join(PROC, "meminfo")) or "")

    def temp_cpu(self):
        return _temps_windows() if WINDOWS else _temps_linux()

    def _disque(self):
        """Relevé SMART toutes les 60 s dans un fil séparé (smartctl est lent)."""
        t, k, at, busy = self.disque
        dev = None
        try:
            dev = self.app.current_device() if hasattr(self.app, "current_device") else None
        except Exception:
            pass
        if not dev:            # aucune tâche : sous Windows, disque le plus chaud du PC
            return _WIN["disque"] if WINDOWS else (None, None)
        if not busy and time.time() - at > 60:
            self.disque = (t, k, at, True)

            def run():
                self.disque = temp_disque(dev) + (time.time(), False)
            threading.Thread(target=run, daemon=True).start()
        return t, k

    def _safe(self, fn, default):
        try:
            return fn()
        except Exception:
            return default

    def releve(self):
        cur = self._safe(self.cpu_times, None)
        cpu = None
        if cur and self.prev and cur[1] > self.prev[1]:
            cpu = round(100.0 * (1 - (cur[0] - self.prev[0]) / float(cur[1] - self.prev[1])), 1)
        self.prev = cur or self.prev
        tc, src = self._safe(self.temp_cpu, (None, None))
        td, kind = self._safe(self._disque, (None, None))
        return {"cpu": cpu, "ram": self._safe(self.ram, None), "temp_cpu": tc, "source_cpu": src,
                "temp_disque": td, "type_disque": kind}

    def evaluer(self, r):
        """Ajoute niveau, message et pilote pause / reprise (hystérésis)."""
        temps = [(r.get("temp_cpu"), "cpu"), (r.get("temp_disque"), r.get("type_disque") or "hdd")]
        niv = [niveau(t, k, self.seuils) for t, k in temps]
        n = "critique" if "critique" in niv else ("avertissement" if "avertissement" in niv else "ok")
        hook = all(callable(getattr(self.app, m, None)) for m in ("pause_job", "resume_job"))
        if n == "critique" and not self.en_pause and hook:
            try:
                self.app.pause_job()
                self.en_pause = True
            except Exception:
                pass
        elif self.en_pause and all(t is None or t < self.seuils[k][0] - HYSTERESIS for t, k in temps):
            try:
                self.app.resume_job()
                self.en_pause = False
            except Exception:
                pass
        msg = {"ok": "Températures normales.",
               "avertissement": "Température élevée : ventilez le PC et le disque.",
               "critique": "Température critique ! " + (
                   "Tâche en pause jusqu'au refroidissement." if self.en_pause
                   else "Arrêtez la tâche en cours et laissez refroidir.")}[n]
        r.update(niveau=n, message=msg, en_pause=self.en_pause, pause_auto=hook,
                 seuils={k: list(v) for k, v in self.seuils.items()})
        return r

    def tick(self):
        with self._lock:
            self.etat = self.evaluer(self.releve())
            return self.etat

    def boucle(self):
        while True:
            self._safe(self.tick, None)
            time.sleep(PERIODE)

    def demarrer(self):
        threading.Thread(target=self.boucle, daemon=True).start()
        return self

    def route(self, body=None):
        """GET /api/pro/surveillance : démarre la boucle au premier appel autorisé."""
        from .features import allowed
        from .textes import T
        if not allowed("surveillance"):
            return 403, {"locked": True, "message": T["err_verrou"]}
        if not getattr(self, "_actif", False):
            self._actif = True
            self.demarrer()
        return 200, (self.etat or self._safe(self.tick, {}))


PANNEAU = os.path.join(os.path.dirname(__file__), "surveillance.html")


def panneau():
    """Fragment HTML+JS du mini-panneau (chaîne vide si absent)."""
    return _lire(PANNEAU) or ""
