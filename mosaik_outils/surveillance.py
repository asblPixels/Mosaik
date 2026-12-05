"""Surveillance CPU, RAM et températures (fonction Pro « surveillance »).

Relevés légers toutes les 2 s, bibliothèque standard uniquement. Aucune fonction ne lève :
une source absente donne None (« non disponible »). Le débit de lecture vient de Basic.
"""
import ctypes
import glob
import json
import os
import sys
import threading
import time
import urllib.request

WINDOWS = os.name == "nt"
PROC = "/proc"
SYS = "/sys/class"
LHM_URL = "http://127.0.0.1:8085/data.json"
# LibreHardwareMonitorLib (MPL-2.0) embarquée dans l'exe : dossier lhm/ (voir release.yml)
LHM_DIR = os.path.join(getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lhm")
LHM_PERIODE = 10.0
SRC_LHM_INTEGREE = "LibreHardwareMonitor (intégré)"
PERIODE = 2.0
# (avertissement, critique) en °C ; réglables par config.json : {"seuils_temperature": {"hdd": [50, 55]}}
SEUILS = {"hdd": (50, 55), "ssd": (70, 75), "nvme": (70, 75), "cpu": (80, 90)}
# Vitesse de lecture par niveau : vert = pleine vitesse, orange = 75 %, rouge = bridée (CPU, RAM et disque soulagés).
VITESSE = {"ok": 1.0, "avertissement": 0.75, "critique": 0.4}
RANG = ("ok", "avertissement", "critique")
PAUSE_MARGE = 5     # au-delà du seuil critique + 5 °C, la tâche se met en pause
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
_WIN = {"at": 0.0, "busy": False, "http": None, "win": (None, None), "disque": (None, None)}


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


# Lecture directe des capteurs par la DLL embarquée, sans fenêtre : un relevé toutes les 10 s.
# Le dossier est passé par l'environnement (jamais interpolé dans le script).
PS_LHM = (
    "$ErrorActionPreference='Stop'; try { $d=$env:MOSAIK_LHM_DIR;"
    " Get-ChildItem -LiteralPath $d -Filter *.dll | % { try { [void][Reflection.Assembly]::LoadFrom($_.FullName) } catch {} };"
    " Add-Type -Path (Join-Path $d 'LibreHardwareMonitorLib.dll');"
    " $c=New-Object LibreHardwareMonitor.Hardware.Computer; $c.IsCpuEnabled=$true; $c.Open(); $o=@();"
    " foreach ($h in $c.Hardware) { $h.Update(); foreach ($s in $h.Sensors) {"
    " if ($s.SensorType -eq 'Temperature' -and $s.Value -ne $null) { $o += @{n=[string]$s.Name; v=[double]$s.Value} } } };"
    " $c.Close(); @{lhm=@($o)} | ConvertTo-Json -Compress -Depth 3 } catch { '{}' }")
_LHM = {"at": 0.0, "busy": False, "cpu": None, "echecs": 0}


def parse_lhm_ps(text):
    """Sortie de PS_LHM -> °C CPU : « CPU Package », sinon max des « CPU Core », sinon max des capteurs valides."""
    try:
        d = json.loads(text or "{}") or {}
        items = d.get("lhm") or []
        if isinstance(items, dict):
            items = [items]
        pkg, cores, autres = [], [], []
        for x in items:
            if not isinstance(x, dict):
                continue
            v, n = x.get("v"), str(x.get("n", "")).strip().lower()
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v < 130:
                continue
            (pkg if n == "cpu package" else cores if n.startswith("cpu core") else autres).append(float(v))
        best = pkg or cores or autres
        return round(max(best), 1) if best else None
    except Exception:
        return None


def choisir_temp_cpu(integre, http, windows):
    """Ordre des sources : DLL intégrée, serveur LibreHardwareMonitor externe, zones thermiques Windows."""
    if integre is not None:
        return integre, SRC_LHM_INTEGREE
    if http is not None:
        return http, "LibreHardwareMonitor"
    return windows if windows and windows[0] is not None else (None, None)


def _lhm_refresh(dossier=None):
    dossier = dossier or LHM_DIR
    val = None
    try:
        import subprocess
        env = dict(os.environ, MOSAIK_LHM_DIR=dossier)
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", PS_LHM],
                           capture_output=True, text=True, timeout=20, env=env,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        val = parse_lhm_ps(r.stdout.strip())
    except Exception:
        val = None
    _LHM.update(cpu=val, at=time.time(), busy=False, echecs=0 if val is not None else _LHM["echecs"] + 1)


def _lhm_integre():
    """Dernier relevé de la DLL embarquée (None si absente ou en échec), rafraîchi en arrière-plan."""
    try:
        if not os.path.isfile(os.path.join(LHM_DIR, "LibreHardwareMonitorLib.dll")):
            return None
        attente = LHM_PERIODE if _LHM["echecs"] < 3 else 120.0   # on espace les essais si ça ne marche pas
        if not _LHM["busy"] and time.time() - _LHM["at"] > attente:
            _LHM["busy"] = True
            threading.Thread(target=_lhm_refresh, daemon=True).start()
        return _LHM["cpu"]
    except Exception:
        return None


def _win_refresh():
    try:
        with urllib.request.urlopen(LHM_URL, timeout=0.5) as r:
            t = parse_lhm(json.loads(r.read().decode("utf-8")))
        lhm = t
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
    _WIN.update(http=lhm, win=cpu, disque=disque, at=time.time(), busy=False)


def _temps_windows():
    """Meilleure source disponible (DLL intégrée, 10 s ; autres sources rafraîchies toutes les 30 s)."""
    if not _WIN["busy"] and time.time() - _WIN["at"] > 30:
        _WIN["busy"] = True
        threading.Thread(target=_win_refresh, daemon=True).start()
    return choisir_temp_cpu(_lhm_integre(), _WIN["http"], _WIN["win"])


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
        """Niveau (avec hystérésis), vitesse de lecture et pause de sécurité."""
        temps = [(r.get("temp_cpu"), "cpu"), (r.get("temp_disque"), r.get("type_disque") or "hdd")]
        brut = max(RANG.index(niveau(t, k, self.seuils)) for t, k in temps)
        # On ne redescend d'un niveau qu'une fois refroidi de HYSTERESIS °C sous le seuil.
        bas = max(RANG.index(niveau(None if t is None else t + HYSTERESIS, k, self.seuils)) for t, k in temps)
        rang = getattr(self, "rang", 0)
        self.rang = rang = brut if brut >= rang else max(brut, min(rang, bas))
        n = RANG[rang]
        vitesse = VITESSE[n]
        if callable(getattr(self.app, "set_speed", None)):
            try:
                self.app.set_speed(vitesse)
            except Exception:
                pass
        hook = all(callable(getattr(self.app, m, None)) for m in ("pause_job", "resume_job"))
        brulant = any(t is not None and t >= self.seuils[k][1] + PAUSE_MARGE for t, k in temps)
        if brulant and not self.en_pause and hook:
            try:
                self.app.pause_job()
                self.en_pause = True
            except Exception:
                pass
        elif self.en_pause and all(t is None or t < self.seuils[k][1] for t, k in temps):
            try:
                self.app.resume_job()
                self.en_pause = False
            except Exception:
                pass
        msg = {"ok": "Pleine vitesse : températures normales.",
               "avertissement": "Chauffe : vitesse réduite à 75 % pour laisser refroidir.",
               "critique": "Surchauffe : vitesse bridée à 40 % (processeur, mémoire et disque soulagés)." if hook
               else "Température critique ! Arrêtez la tâche en cours et laissez refroidir."}[n]
        if self.en_pause:
            msg = "Surchauffe forte : tâche en pause jusqu'au refroidissement."
        r.update(niveau=n, message=msg, en_pause=self.en_pause, pause_auto=hook, vitesse=0 if self.en_pause else vitesse,
                 niv_cpu=niveau(r.get("temp_cpu"), "cpu", self.seuils),
                 niv_disque=niveau(r.get("temp_disque"), r.get("type_disque") or "hdd", self.seuils),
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
