"""Santé du disque : SMART (smartctl), ou fiabilité Windows (Storage), avec une explication claire.

Résultat de check(dev) :
  {"available": bool, "source": "smartctl" | "windows" | None, "verdict": "bon" | "surveiller" | "critique" | "inconnu",
   "title": phrase courte, "advice": conseil, "items": [{"label", "value", "level", "explain"}], "raw": {...}}
Rien n'est jamais écrit sur le disque (lecture des compteurs uniquement).
"""
import json
import os
import shutil
import subprocess

WINDOWS = os.name == "nt"
LEVELS = ("ok", "info", "warn", "bad")


def _item(label, value, level, explain):
    return {"label": label, "value": value, "level": level, "explain": explain}


def from_smartctl(d):
    """Interprète la sortie JSON de `smartctl -a -j`."""
    if not isinstance(d, dict):
        return None
    attrs = {a.get("id"): a for a in (d.get("ata_smart_attributes") or {}).get("table", [])}
    nv = d.get("nvme_smart_health_information_log") or {}
    if not d.get("smart_status") and not nv and not attrs:
        return None

    def raw(i):
        try:
            return int(((attrs.get(i) or {}).get("raw") or {}).get("value") or 0)
        except (TypeError, ValueError):
            return 0
    items = []
    passed = (d.get("smart_status") or {}).get("passed")
    if passed is False:
        items.append(_item("Auto-diagnostic", "ÉCHEC", "bad",
                           "Le disque annonce lui-même une panne prochaine. Copiez les données en priorité, "
                           "en faisant une image disque plutôt que des lectures répétées."))
    elif passed:
        items.append(_item("Auto-diagnostic", "réussi", "ok", "Le disque ne signale pas de panne imminente."))
    rea, pend, unc = raw(5), raw(197), raw(198)
    if attrs:
        items.append(_item("Secteurs réalloués", rea, "bad" if rea >= 100 else ("warn" if rea else "ok"),
                           "Secteurs défectueux déjà remplacés par des secteurs de réserve. Quelques-uns sont "
                           "tolérables ; un nombre qui augmente annonce la fin du disque."))
        items.append(_item("Secteurs en attente", pend, "bad" if pend else "ok",
                           "Secteurs que le disque n'arrive plus à lire. Chaque lecture de ces zones fatigue le "
                           "disque : faites une image (outil « Image disque ») avant toute récupération."))
        items.append(_item("Secteurs irrécupérables", unc, "bad" if unc else "ok",
                           "Erreurs que le disque n'a pas pu corriger : des données à ces endroits sont perdues."))
        crc = raw(199)
        if crc:
            items.append(_item("Erreurs de câble (CRC)", crc, "warn",
                               "Erreurs de transmission : souvent un câble SATA ou un boîtier USB défaillant, "
                               "pas le disque lui-même. Changez de câble ou d'adaptateur."))
        spin = raw(10)
        if spin:
            items.append(_item("Échecs de démarrage moteur", spin, "bad",
                               "Le moteur peine à démarrer : panne mécanique probable. Limitez les mises sous tension."))
    if nv:
        used = nv.get("percentage_used")
        if used is not None:
            items.append(_item("Usure (SSD NVMe)", "%d %%" % used, "bad" if used >= 100 else ("warn" if used >= 80 else "ok"),
                               "Part de l'endurance d'écriture prévue par le fabricant déjà consommée."))
        spare = nv.get("available_spare")
        if spare is not None:
            thr = nv.get("available_spare_threshold") or 10
            items.append(_item("Réserve disponible", "%d %%" % spare, "bad" if spare <= thr else "ok",
                               "Cellules de réserve restantes pour remplacer les cellules usées."))
        me = int(nv.get("media_errors") or 0)
        items.append(_item("Erreurs de média", me, "bad" if me else "ok",
                           "Erreurs de lecture ou d'écriture non corrigées par le SSD."))
        if nv.get("critical_warning"):
            items.append(_item("Alerte critique NVMe", nv["critical_warning"], "bad",
                               "Le SSD signale un état critique (réserve, température, lecture seule…)."))
    if attrs and (177 in attrs or 231 in attrs or 233 in attrs):
        val = (attrs.get(177) or attrs.get(231) or attrs.get(233) or {}).get("value")
        if val is not None:
            items.append(_item("Durée de vie restante (SSD)", "%s %%" % val, "warn" if val <= 20 else "ok",
                               "Estimation du fabricant (100 = neuf)."))
    temp = (d.get("temperature") or {}).get("current")
    if temp is not None:
        items.append(_item("Température", "%d °C" % temp, "warn" if temp >= 55 else "ok",
                           "Au-delà de 55 °C, un disque abîmé se dégrade plus vite : ventilez-le pendant la copie."))
    hours = (d.get("power_on_time") or {}).get("hours")
    if hours is not None:
        items.append(_item("Heures de fonctionnement", ("%d h (%.1f ans)" % (hours, hours / 8766.0)).replace(".", ","), "info",
                           "Temps total passé sous tension."))
    res = {"available": True, "source": "smartctl", "model": d.get("model_name", ""),
           "serial": d.get("serial_number", ""), "capacity": (d.get("user_capacity") or {}).get("bytes"),
           "items": items, "raw": {"passed": passed, "reallocated": rea, "pending": pend, "uncorrectable": unc}}
    return _verdict(res)


def from_windows(disk, counters):
    """Interprète Get-PhysicalDisk + Get-StorageReliabilityCounter (PowerShell)."""
    if not disk:
        return None
    items = []
    hs = str(disk.get("HealthStatus", "")).lower()
    hs_map = {"0": "healthy", "1": "warning", "2": "unhealthy"}
    hs = hs_map.get(hs, hs)
    level = {"healthy": "ok", "warning": "warn", "unhealthy": "bad"}.get(hs, "info")
    items.append(_item("État signalé par Windows", {"healthy": "sain", "warning": "avertissement",
                                                     "unhealthy": "défaillant"}.get(hs, hs or "inconnu"), level,
                       "Synthèse des diagnostics du disque faite par Windows."))
    c = counters or {}

    def num(k):
        try:
            return int(c.get(k) or 0)
        except (TypeError, ValueError):
            return 0
    if c:
        ru = num("ReadErrorsUncorrected")
        items.append(_item("Erreurs de lecture non corrigées", ru, "bad" if ru else "ok",
                           "Lectures que le disque n'a pas pu corriger : faites une image avant de récupérer."))
        if c.get("Wear") is not None:
            w = num("Wear")
            items.append(_item("Usure (SSD)", "%d %%" % w, "bad" if w >= 100 else ("warn" if w >= 80 else "ok"),
                               "Part de l'endurance d'écriture consommée."))
        if c.get("Temperature"):
            t = num("Temperature")
            items.append(_item("Température", "%d °C" % t, "warn" if t >= 55 else "ok",
                               "Au-delà de 55 °C, ventilez le disque pendant la copie."))
        if c.get("PowerOnHours"):
            h = num("PowerOnHours")
            items.append(_item("Heures de fonctionnement", ("%d h (%.1f ans)" % (h, h / 8766.0)).replace(".", ","), "info",
                               "Temps total passé sous tension."))
    res = {"available": True, "source": "windows", "model": disk.get("FriendlyName", ""),
           "serial": str(disk.get("SerialNumber", "")).strip(), "capacity": disk.get("Size"), "items": items, "raw": {}}
    return _verdict(res)


def _verdict(res):
    levels = [i["level"] for i in res["items"]]
    if "bad" in levels:
        res.update(verdict="critique", title="Disque en mauvaise santé",
                   advice="Ne l'utilisez plus. Créez d'abord une image disque (outil « Image disque ») : elle lit "
                          "les zones saines en premier et ne relit jamais deux fois une zone abîmée. Récupérez "
                          "ensuite vos fichiers depuis l'image.")
    elif "warn" in levels:
        res.update(verdict="surveiller", title="Disque à surveiller",
                   advice="Le disque fonctionne mais montre des signes de fatigue. Sauvegardez vos données "
                          "rapidement ; pour une récupération, cochez « Le disque est abîmé ».")
    else:
        res.update(verdict="bon", title="Disque en bonne santé",
                   advice="Aucun signe de panne. Vous pouvez lancer la récupération directement.")
    return res


def unavailable(reason):
    return {"available": False, "source": None, "verdict": "inconnu", "title": "Santé non disponible",
            "advice": reason, "items": [], "raw": {}}


def _ps_json(cmd):
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            cmd + " | ConvertTo-Json -Compress"], capture_output=True, text=True, timeout=40,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        d = json.loads(r.stdout or "null")
        return d[0] if isinstance(d, list) and d else d
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def check(dev):
    """Santé du disque `dev` (/dev/sdX, \\\\.\\PhysicalDriveN). Ne modifie rien."""
    exe = shutil.which("smartctl")
    if exe:
        try:
            p = subprocess.run([exe, "-a", "-j", dev], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            h = from_smartctl(json.loads(p.stdout or b"{}"))
            if h:
                return h
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    if WINDOWS:
        import re
        m = re.match(r"^\\\\\.\\PhysicalDrive(\d+)$", dev, re.I)
        if m:
            n = m.group(1)
            disk = _ps_json("Get-PhysicalDisk | Where-Object DeviceId -eq '%s' | "
                            "Select-Object FriendlyName,SerialNumber,Size,HealthStatus,MediaType" % n)
            cnt = _ps_json("Get-PhysicalDisk | Where-Object DeviceId -eq '%s' | Get-StorageReliabilityCounter | "
                           "Select-Object ReadErrorsUncorrected,Wear,Temperature,PowerOnHours" % n)
            h = from_windows(disk, cnt)
            if h:
                return h
        return unavailable("Windows ne fournit pas les compteurs de ce disque (adaptateur USB, carte SD…). "
                           "Installez smartmontools (smartctl) pour un diagnostic complet.")
    if not exe:
        return unavailable("Installez smartmontools (paquet « smartmontools ») pour lire la santé du disque.")
    return unavailable("Ce disque ne répond pas aux commandes SMART (souvent : adaptateur USB, carte SD, clé USB).")
