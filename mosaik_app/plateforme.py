# -*- coding: utf-8 -*-
"""Couche plateforme (Linux et Windows) : droits, lectures alignées, taille des disques, PowerShell."""

import json
import os
import subprocess
import threading

from .config import SECTOR, WINDOWS


def is_admin():
    if WINDOWS:
        import ctypes
        from ctypes import wintypes
        elevated = wintypes.DWORD()
        size = wintypes.DWORD()
        # GetCurrentProcessToken() is the Windows pseudo-handle -4.
        if ctypes.windll.advapi32.GetTokenInformation(
                ctypes.c_void_p(-4), 20, ctypes.byref(elevated),
                ctypes.sizeof(elevated), ctypes.byref(size)):  # TokenElevation
            return bool(elevated.value)
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    return os.geteuid() == 0


_PREAD_LOCK = threading.Lock()


def pread(fd, n, off):
    """Lecture à une position donnée. Sous Windows, les disques bruts exigent
    des lectures alignées sur le secteur : on aligne puis on découpe."""
    if not WINDOWS and hasattr(os, "pread"):
        return os.pread(fd, n, off)
    if not WINDOWS:
        with _PREAD_LOCK:
            os.lseek(fd, off, os.SEEK_SET)
            return os.read(fd, n)
    a = off - (off % SECTOR)
    end = off + n
    b = end + (-end % SECTOR)
    with _PREAD_LOCK:
        os.lseek(fd, a, os.SEEK_SET)
        data = os.read(fd, b - a)
    return data[off - a:off - a + n]


def device_size(fd, path):
    """Taille d'un disque, d'une partition ou d'une image."""
    if WINDOWS and path.startswith("\\\\.\\"):
        import ctypes
        import msvcrt
        from ctypes import wintypes
        handle = msvcrt.get_osfhandle(fd)
        length = ctypes.c_longlong(0)
        ret = wintypes.DWORD(0)
        IOCTL_DISK_GET_LENGTH_INFO = 0x7405C
        ok = ctypes.windll.kernel32.DeviceIoControl(
            wintypes.HANDLE(handle), IOCTL_DISK_GET_LENGTH_INFO, None, 0,
            ctypes.byref(length), ctypes.sizeof(length), ctypes.byref(ret), None)
        if ok:
            return length.value
    return os.lseek(fd, 0, os.SEEK_END)


def powershell_json(cmd):
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            cmd + " | ConvertTo-Json -Compress"],
                           capture_output=True, text=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        data = json.loads(r.stdout or "[]")
        return data if isinstance(data, list) else [data]
    except Exception:
        return []


def list_devices_windows():
    devs = []
    disks = powershell_json("Get-CimInstance Win32_DiskDrive | Select-Object Index,Model,Size,InterfaceType,MediaType")
    parts = powershell_json("Get-Partition | Where-Object DriveLetter | Select-Object DiskNumber,DriveLetter,Size")
    vols = {str(v.get("DriveLetter")): v for v in powershell_json(
        "Get-Volume | Where-Object DriveLetter | Select-Object DriveLetter,FileSystemLabel,FileSystem")}
    sysdrive = (os.environ.get("SystemDrive") or "C:")[0].upper()
    for d in sorted(disks, key=lambda x: x.get("Index", 0)):
        idx = d.get("Index")
        iface = (d.get("InterfaceType") or "").lower()
        devs.append({"path": "\\\\.\\PhysicalDrive%s" % idx, "name": "PhysicalDrive%s" % idx, "type": "disk",
                     "size": int(d.get("Size") or 0), "model": (d.get("Model") or "").strip(),
                     "fs": "", "label": "", "mount": "", "parent": "",
                     "removable": "removable" in (d.get("MediaType") or "").lower() or iface == "usb",
                     "tran": iface})
        for p in parts:
            if p.get("DiskNumber") != idx:
                continue
            letter = str(p.get("DriveLetter"))
            v = vols.get(letter, {})
            devs.append({"path": "\\\\.\\%s:" % letter, "name": letter + ":", "type": "part",
                         "size": int(p.get("Size") or 0), "model": "", "fs": (v.get("FileSystem") or "").lower(),
                         "label": (v.get("FileSystemLabel") or "") or (letter + ":"),
                         "mount": letter + ":\\" + (" (système)" if letter.upper() == sysdrive else ""),
                         "removable": False, "tran": "", "parent": "PhysicalDrive%s" % idx})
    return devs


def windows_disk_of(path):
    """Numéro du disque physique qui porte la lettre de lecteur d'un chemin."""
    drive = os.path.splitdrive(os.path.abspath(path))[0].rstrip(":\\")[-1:]
    if not drive:
        return None
    r = powershell_json("Get-Partition -DriveLetter %s | Select-Object DiskNumber" % drive)
    return r[0].get("DiskNumber") if r else None


def chown_tree(path, owner):
    if not owner or not hasattr(os, "chown"):
        return
    uid, gid = owner
    for root, dirs, files in os.walk(path):
        for x in [root] + [os.path.join(root, f) for f in files]:
            try:
                os.chown(x, uid, gid)
            except OSError:
                pass
