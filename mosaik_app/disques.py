# -*- coding: utf-8 -*-
"""Disques et périphériques : liste, même disque physique (sécurité), outils externes, santé SMART."""

import json
import os
import re
import shutil
import subprocess

from .config import WINDOWS, WEB
from .plateforme import list_devices_windows, windows_disk_of


# Sécurité : ne jamais écrire sur le disque qu'on analyse

def _sys_disks(sysdir):
    """Ensemble des disques physiques sous un périphérique bloc (LVM, RAID, LUKS inclus)."""
    out = set()
    try:
        real = os.path.realpath(sysdir)
    except OSError:
        return out
    out.add(real)
    slaves = os.path.join(real, "slaves")
    if os.path.isdir(slaves):
        for s in os.listdir(slaves):
            out |= _sys_disks(os.path.join(slaves, s))
    parent = os.path.dirname(real)
    if os.path.exists(os.path.join(parent, "dev")) and os.path.basename(os.path.dirname(parent)) == "block":
        out.add(parent)
    return out


def same_physical_device(source_path, out_dir):
    # Le contrôle doit aussi fonctionner avant de créer une destination imbriquée.
    out_dir = os.path.realpath(out_dir)
    while not os.path.exists(out_dir):
        parent = os.path.dirname(out_dir)
        if parent == out_dir:
            break
        out_dir = parent
    if WINDOWS:
        sp = source_path.upper()
        m = re.match(r"^\\\\\.\\PHYSICALDRIVE(\d+)$", sp)
        if not m and not re.match(r"^\\\\\.\\[A-Z]:$", sp):
            return False                      # image disque : pas de risque
        out_disk = windows_disk_of(out_dir)
        if m:
            return out_disk is not None and int(m.group(1)) == int(out_disk)
        m = re.match(r"^\\\\\.\\([A-Z]):$", sp)
        if m:
            if os.path.splitdrive(os.path.abspath(out_dir))[0].upper().startswith(m.group(1)):
                return True
            src_disk = windows_disk_of(m.group(1) + ":\\")
            return src_disk is not None and src_disk == out_disk
        return False
    try:
        st = os.stat(source_path)
        od = os.stat(out_dir).st_dev
    except OSError:
        return False
    import stat as _st
    if _st.S_ISBLK(st.st_mode):
        a = _sys_disks("/sys/dev/block/%d:%d" % (os.major(st.st_rdev), os.minor(st.st_rdev)))
    else:  # image disque : interdit seulement d'écrire dans la même partition ? non, autorisé
        return False
    b = _sys_disks("/sys/dev/block/%d:%d" % (os.major(od), os.minor(od)))
    for x in a:
        for y in b:
            if x == y or x.startswith(y + "/") or y.startswith(x + "/"):
                return True
    return False


def list_devices():
    if WINDOWS:
        return list_devices_windows()
    devs = []
    try:
        raw = subprocess.run(["lsblk", "-J", "-b", "-o",
                              "NAME,PATH,SIZE,MODEL,TYPE,FSTYPE,LABEL,MOUNTPOINT,RM,TRAN,VENDOR"],
                             capture_output=True, text=True, timeout=10).stdout
        data = json.loads(raw)

        def walk(nodes, parent=None):
            for n in nodes:
                if n.get("type") in ("disk", "part", "crypt", "lvm", "raid1", "raid0", "raid5", "md"):
                    if not (n.get("name", "").startswith(("loop", "zram", "ram", "sr"))
                            and n.get("type") == "disk" and not n.get("size")):
                        devs.append({
                            "path": n.get("path") or "/dev/" + n["name"],
                            "name": n.get("name"), "type": n.get("type"),
                            "size": int(n.get("size") or 0),
                            "model": " ".join(x for x in ((n.get("vendor") or "").strip(), (n.get("model") or "").strip())
                                              if x and not re.match(r"^0x[0-9a-f]+$", x, re.I))
                                     or (parent or {}).get("model") or "",
                            "fs": n.get("fstype") or "", "label": n.get("label") or "",
                            "mount": n.get("mountpoint") or "",
                            "removable": str(n.get("rm")) in ("1", "True", "true"),
                            "tran": n.get("tran") or (parent or {}).get("tran") or "",
                            "parent": (parent or {}).get("name", ""),
                        })
                walk(n.get("children") or [], n)

        walk(data.get("blockdevices", []))
    except Exception:
        for name in sorted(os.listdir("/sys/block")):
            if name.startswith(("loop", "ram", "zram")):
                continue
            try:
                size = int(open("/sys/block/%s/size" % name).read()) * 512
            except Exception:
                size = 0
            devs.append({"path": "/dev/" + name, "name": name, "type": "disk", "size": size,
                         "model": "", "fs": "", "label": "", "mount": "", "removable": False,
                         "tran": "", "parent": ""})
    return [d for d in devs if d["size"] > 0 and not d["name"].startswith(("zram", "ram"))]


def annoter_fs(devs):
    """Ajoute à chaque disque / partition le système de fichiers reconnu par signature (turbo.fs_detect) :
    `fs_reconnu`, `lecture_noms` et `fs_message` (« Reconnu : X — lecture avec noms : oui/non (…) »).
    Lecture seule, quelques ko par volume ; une erreur sur un volume n'empêche pas les autres."""
    from turbo import fs_detect
    for d in devs:
        try:
            r = fs_detect.detect(d["path"])
        except Exception:
            r = None
        if r is None:
            continue
        d["fs_reconnu"], d["lecture_noms"], d["fs_message"] = r["nom"] if r["cle"] else "", r["lecture_noms"], r["message"]
        if not r["cle"] and not r.get("erreur") and d.get("fs"):
            d["fs_reconnu"] = d["fs"]
            d["fs_message"] = ("Reconnu par le système : %s — lecture avec noms : non "
                               "(récupération par signatures disponible)" % d["fs"])
    return devs


# ── Outils externes de référence, utilisés automatiquement s'ils sont installés ──
TOOLS = {"ddrescue": ("ddrescue",), "smartctl": ("smartctl",), "sleuthkit": ("fls", "fls.exe"),
         "7z": ("7z", "7zz", "7za"), "nvme": ("nvme",), "hdparm": ("hdparm",), "blkdiscard": ("blkdiscard",),
         "cryptsetup": ("cryptsetup",), "ewf": ("ewfexport",)}


def tools_inventory():
    """Outils de référence détectés (affichés dans l'interface et le journal)."""
    if WEB:
        return {}
    return {k: any(shutil.which(x) for x in names) for k, names in TOOLS.items()}


def smart_health(dev):
    """Santé du disque via smartctl (-j). None si l'outil ou le disque ne répond pas."""
    if WEB or not shutil.which("smartctl"):
        return None
    try:
        p = subprocess.run(["smartctl", "-H", "-A", "-i", "-j", dev], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=40)
        d = json.loads(p.stdout or b"{}")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return parse_smart(d)


def parse_smart(d):
    """Résumé SMART : défaillance annoncée, secteurs réalloués / en attente / illisibles, usure NVMe."""
    if not d.get("smart_status") and not d.get("nvme_smart_health_information_log") \
            and not d.get("ata_smart_attributes"):
        return None
    attrs = {a.get("id"): a for a in (d.get("ata_smart_attributes") or {}).get("table", [])}

    def raw(i):
        try:
            return int(((attrs.get(i) or {}).get("raw") or {}).get("value") or 0)
        except (TypeError, ValueError):
            return 0
    nv = d.get("nvme_smart_health_information_log") or {}
    h = {"model": d.get("model_name", ""), "passed": (d.get("smart_status") or {}).get("passed"),
         "reallocated": raw(5), "pending": raw(197), "uncorrectable": raw(198),
         "media_errors": int(nv.get("media_errors") or 0), "used_pct": nv.get("percentage_used"),
         "hours": (d.get("power_on_time") or {}).get("hours")}
    w = []
    if h["passed"] is False:
        w.append("le disque annonce lui-même une défaillance")
    if h["pending"] or h["uncorrectable"]:
        w.append("%d secteur(s) instable(s), %d illisible(s)" % (h["pending"], h["uncorrectable"]))
    if h["reallocated"] >= 10:
        w.append("%d secteurs déjà remplacés" % h["reallocated"])
    if h["media_errors"]:
        w.append("%d erreur(s) de média NVMe" % h["media_errors"])
    if h["used_pct"] is not None and h["used_pct"] >= 100:
        w.append("usure NVMe %d %%" % h["used_pct"])
    h["warnings"] = w
    return h
